"""One MCP exchange, with ordinary authorized tasks as the only dispatch path."""

import asyncio
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr

from kirabridge.bridge_core.models import BridgeError, Input, TaskRequest
from kirabridge.task_observation import MAX_WAIT_SECONDS


def uncertain(receipt):
    return receipt.get("submitted") is not False and (
        receipt.get("state") not in {"completed", "failed", "cancelled", "blocked", "created"}
        or receipt.get("observation_failed")
        or (
            isinstance(receipt.get("result"), dict)
            and (
                receipt["result"].get("verification") == "not_confirmed"
                or receipt["result"].get("result_state") in ("unclear", "partial")
            )
        )
    )


class Binding(Input):
    task_id: str = Field(min_length=1, max_length=128)
    field: Literal["value", "ref"] = "value"
    path: list[str] = Field(default_factory=list, max_length=8)


class CardStep(Input):
    task_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    idempotency_key: str = Field(min_length=1, max_length=128)
    action_id: str = Field(min_length=1, max_length=128)
    params: dict[str, StrictBool | StrictInt | StrictStr] = Field(
        default_factory=dict, max_length=16
    )
    bind: dict[str, Binding] = Field(default_factory=dict, max_length=16)
    after: list[str] = Field(default_factory=list)
    independent: bool = False


class CardOrder(Input):
    card_id: str = Field(min_length=1, max_length=128)
    package_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    steps: list[CardStep] = Field(min_length=1)


def invalid(message):
    raise BridgeError("invalid_arguments", message)


def lookup(bridge, actor, query, card_id, action_id, language, limit, offset):
    from kirabridge.appcards import runtime, schema, search

    if action_id and not card_id:
        invalid("Specify card_id for action details")
    if bool(query.strip()) == bool(card_id):
        invalid("Give a targeted query or a card_id")
    root = runtime.store()

    def authorize(operation):
        bridge.security.principal(actor, operation)
        if not bridge.security.authorize(actor, operation)["automatic"]:
            raise BridgeError("approval_required", "Use the normal task approval route")

    matches = []
    try:
        if not card_id:
            authorize("appcard.find")
            sequence = search.workflow(root, query, language=language, limit=limit, offset=offset)
            if sequence is not None:
                return sequence
            answer = search.find(
                root,
                query,
                catalog_only=True,
                compact=True,
                language=language,
                limit=limit,
                offset=offset,
            )
            ids = {row["card_id"] for row in answer["results"]}
            # Never pick one candidate on ambiguous or truncated matches.
            if (
                len(ids) != 1
                or answer.get("partial_match")
                or answer.get("ambiguous")
                or answer.get("next_offset") is not None
            ):
                return answer
            card_id = next(iter(ids))
            matches = answer["results"]
        authorize("appcard.describe")
        if action_id:
            return search.describe(root, card_id, action_id, language=language)
        details = search.card_details(root, card_id, language=language, limit=limit, offset=offset)
        if matches:
            if any(row["package_sha256"] != details["package_sha256"] for row in matches):
                raise BridgeError("card_changed", "Refresh card selection")
            return {**details, "matches": matches}
        return details
    except schema.CardError:
        raise BridgeError("not_found", "Card or action unavailable") from None


def resolve(step, results):
    params = dict(step.params)
    for name, binding in step.bind.items():
        value = results[binding.task_id]["result"].get(binding.field)
        for key in binding.path:
            if not isinstance(value, dict) or key not in value:
                invalid("Missing result binding")
            value = value[key]
        if type(value) not in (str, bool, int):
            invalid("Result binding must select a scalar")
        params[name] = value
    return params


def request(order, step, params):
    return TaskRequest(
        task_id=step.task_id,
        idempotency_key=step.idempotency_key,
        operation="appcard.run",
        arguments={
            "card_id": order.card_id,
            "action_id": step.action_id,
            "expected_package_sha256": order.package_sha256,
            "params": params,
        },
    )


def explicit_target(order, value):
    if not isinstance(value, str) or not value.strip():
        invalid("Specify the target explicitly")
    if order.card_id == "macos.com.apple.finder" and not value.startswith("/"):
        invalid("Finder needs an absolute path")


def plan(order, scope):
    from kirabridge.appcards import execute, optimal, runtime, schema

    try:
        item = runtime.find(order.card_id)
    except schema.CardError:
        raise BridgeError("not_found", "Card unavailable") from None
    if item["sha256"] != order.package_sha256:
        raise BridgeError("card_changed", "Refresh appcard_select before submitting")
    actions = {a["id"]: a for a in item["card"]["actions"]}
    known, keys = set(), set()
    optional_by_action = {}
    for step in order.steps:
        if step.task_id in known or step.idempotency_key in keys:
            invalid("Task IDs and idempotency keys must be distinct")
        sources = set(step.after) | {b.task_id for b in step.bind.values()}
        if not sources <= known or (sources and step.independent):
            invalid("Dependencies must name earlier steps and cannot be independent")
        action = actions.get(step.action_id)
        if not action:
            invalid("Unknown action")
        names = set(step.params) | set(step.bind)
        if step.params.keys() & step.bind.keys() or not names <= action["params"].keys():
            invalid("Unknown or duplicate parameter")
        optional = ()
        if (
            set(action["params"]) - names
            and not step.independent
            and item["card"]["app"]["id"] not in execute.PATH_APPS
        ):
            if step.action_id not in optional_by_action:
                _, routes = runtime.ranked({**item, "card": {**item["card"], "actions": [action]}})
                _, route = runtime.run_route(action, routes)
                optional_by_action[step.action_id] = tuple(
                    optimal.may_omit(runtime.atlas_pathway(), action, route)
                )
            optional = optional_by_action[step.action_id]
        # Bound names satisfy the presence check, never the type or root check.
        # Prior steps may create directories used by dependent steps.
        if sources:
            execute.check_param_values(action, step.params, optional + tuple(step.bind))
        else:
            execute.check_params(item["card"], action, step.params, scope, optional)
        for key, spec in action["params"].items():
            if spec["type"] == "app_object" and key in step.params:
                explicit_target(order, step.params[key])
        if step.independent and not (
            action["effect"] == "read"
            and action["routes"]
            and all(
                r["kind"] == "apple_event" and r["command"] in {"get", "exists"}
                for r in action["routes"]
            )
            and any(s["type"] == "app_object" for s in action["params"].values())
        ):
            invalid("Only independent explicit Apple event getters may overlap")
        known.add(step.task_id)
        keys.add(step.idempotency_key)
    return actions


def success(receipt, action):
    result = receipt.get("result")
    return (
        receipt.get("state") == "completed"
        and not receipt.get("error")
        and isinstance(result, dict)
        and result.get("success") is True
        and result.get("result_state")
        in ({"checked", "returned"} if action["effect"] == "read" else {"checked"})
        and result.get("result_confirmed") is not False
        and result.get("verification") != "not_confirmed"
        and (
            action["effect"] == "read"
            or result.get("verification")
            in {"readback", "page_readback", "absent", "name_changed", "reread"}
        )
    )


async def run(bridge, identify, order, submit, *, disconnected=None):
    actor = identify()
    loop = asyncio.get_running_loop()

    def check():
        if identify() != actor:
            raise BridgeError("forbidden", "Caller changed")
        bridge.security.principal(actor, "task.read")
        return bridge.security.authorize(actor, "appcard.run")["automatic"]

    def unused(step):
        if bridge.store.db.execute(
            "SELECT 1 FROM tasks WHERE id=? AND principal=? UNION ALL "
            "SELECT 1 FROM tasks WHERE principal=? AND idem=? LIMIT 1",
            (step.task_id, actor, actor, step.idempotency_key),
        ).fetchone():
            raise BridgeError("already_submitted", "Inspect existing tasks. Never replay a group")

    check()
    from kirabridge.filesystem_manager import PathScope
    from kirabridge.permissions import state_exclusions

    policy = bridge.security.principal(actor, "appcard.run")
    scope = PathScope(policy.roots, excluded=state_exclusions(bridge.config, policy))
    actions = await asyncio.to_thread(plan, order, scope)
    check()
    for step in order.steps:
        unused(step)
        bridge.validate(request(order, step, step.params))
    results = {}
    stopped = None

    async def one(step):
        try:
            auto = check()
            if step.independent and not auto:
                raise BridgeError("approval_required", "Use sequential steps for manual approval")
            unused(step)
            params = resolve(step, results)
            if step.bind:
                from kirabridge.appcards import execute

                action = actions[step.action_id]
                for key in step.bind:
                    if action["params"][key]["type"] == "app_object":
                        explicit_target(order, params[key])
                execute.check_param_values(
                    action, params, tuple(action["params"].keys() - params.keys())
                )
        except BridgeError as exc:
            return {"error": {"code": exc.code, "message": str(exc)}, "submitted": False}
        try:
            return await submit(request(order, step, params), loop.time() + MAX_WAIT_SECONDS)
        except Exception:
            return {"error": {"code": "outcome_unknown"}, "automatic_retry": False}

    while len(results) < len(order.steps):
        if disconnected and await disconnected():
            stopped = "disconnected"
            break
        pos = len(results)
        group = [order.steps[pos]]
        if group[0].independent:
            for candidate in order.steps[pos + 1 : pos + 3]:
                if not candidate.independent:
                    break
                group.append(candidate)
        receipts = await asyncio.gather(*(one(step) for step in group))
        for step, receipt in zip(group, receipts, strict=True):
            results[step.task_id] = receipt
            if not success(receipt, actions[step.action_id]):
                stopped = stopped or step.task_id
        if stopped:
            break
    if identify() != actor:
        raise BridgeError("forbidden", "Caller changed")
    bridge.security.principal(actor, "task.read")
    return {
        "results": results,
        "stopped": stopped,
        "uncertain": [key for key, receipt in results.items() if uncertain(receipt)],
        "automatic_retry": False,
        "unsubmitted": [
            step.task_id
            for step in order.steps
            if step.task_id not in results or results[step.task_id].get("submitted") is False
        ],
    }
