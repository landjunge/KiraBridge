"""One completion hook at the authorized card boundary. Never dispatch or retry from feedback."""

import asyncio
import platform
import secrets
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kirabridge import __version__
from kirabridge.bridge_core.models import BridgeError

from . import advice, runtime, schema
from . import experience_store as store
from .schema import digest

Key = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["annotate", "inspect", "export"] = "annotate"
    attempt: Key | None = None
    issue: (
        Literal[
            "ok",
            "mask_miss",
            "wrong_hit",
            "miss",
            "mismatch",
            "wrong_target",
            "slow",
            "ambiguous",
            "uncertain",
            "unavailable",
            "partial",
        ]
        | None
    ) = None
    steps: list[Key] = Field(default_factory=list, max_length=16)
    alternative: Key | None = None
    completed: bool | None = None
    elapsed_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    after: int = Field(default=0, ge=0, lt=2**63)
    limit: int = Field(default=25, ge=1, le=200)

    @model_validator(mode="after")
    def fields_for_mode(self):
        given = self.model_fields_set - {"mode"}
        if self.mode == "export":
            valid = given <= {"after", "limit"}
        elif self.mode == "inspect":
            valid = given == {"attempt"} and self.attempt
        else:
            valid = self.attempt and self.issue and not given.intersection({"after", "limit"})
        if not valid:
            raise ValueError(
                "Use attempt and issue to annotate, attempt to inspect, after and limit to export"
            )
        return self


def location(config, principal):
    return config.state_path / "appcard-experience", digest(["card-owner/1", principal])


def feedback(config, principal, args):
    root, owner = location(config, principal)
    try:
        if args.mode == "export":
            return store.export(root, owner, args.after, args.limit)
        if args.mode == "inspect":
            return {"record": store.lookup(root, owner, [args.attempt])[0]}
        note = args.model_dump(exclude={"mode", "attempt", "after", "limit"})
        return {"record": store.annotate(root, owner, args.attempt, note)}
    except (ValueError, LookupError):
        raise BridgeError(
            "invalid_arguments", "Unknown attempt, invalid path or conflicting feedback"
        ) from None
    except Exception:
        raise BridgeError("experience_unavailable", "Cannot access local card experience") from None


def _summaries(config, principal, result):
    # Only enrich catalog responses. Never interpret keys inside an app result or page body.
    hits = [result]
    for key in ("results", "funktionen"):
        hits.extend(result.get(key, []))
    selections = [
        (h["card_state"], h.get("ablauf"))
        for h in hits
        if isinstance(h, dict) and isinstance(h.get("card_state"), dict)
    ]
    states = [s for s, _ in selections]
    bindings = [s["binding"] for s in states if s.get("binding")]
    if bindings:
        try:
            stats = store.counts(
                *location(config, principal), bindings, by_step="funktionen" in result
            )
        except Exception:
            stats = dict.fromkeys(bindings, {"status": "unavailable"})
        for state, steps in selections:
            if key := state.get("binding"):
                stats_for_card = stats.get(key, {"states": {}, "issues": {}})
                if "steps" in stats_for_card and steps:
                    selected = {
                        step: report
                        for step in steps
                        if (report := stats_for_card["steps"].get(digest([key, step])))
                    }
                    stats_for_card = (
                        next(iter(selected.values()))
                        if len(steps) == len(selected) == 1
                        else {"steps": selected}
                    )
                state["experience"] = stats_for_card
    return result


async def summaries(config, principal, result):
    return await asyncio.to_thread(_summaries, config, principal, result)


def desktop(plan):
    from . import search

    subject = digest(
        [plan["package_sha256"], schema.action_digest(plan["card"], plan["action"], plan["route"])]
    )
    api = advice.implementation()
    if api is not None:
        item, doc = search.feedback_document(runtime.store(), plan["card_id"], plan["action_id"])
        if item["sha256"] == plan["package_sha256"]:
            row = api.desktop(item, doc)
            if digest([item["sha256"], row["source"]["routes"][plan["route_id"]]]) == subject:
                return row["binding"], subject
    return None, subject


def web(args):
    from kirabridge.browser import cards, finding, site_selection

    spec = cards.CARDS.get(args.card)
    if not spec:
        return None, None
    fallback = digest(["browser.card", args.card, spec.get("wirkung"), __version__])
    api = advice.implementation()
    if api is None:
        return None, fallback
    entries = finding.for_step(args.card)
    if len(entries) != 1 and not args.function_binding:
        return None, fallback
    for entry in entries:
        row = api.website(site_selection.sanitized(entry))
        if args.function_binding is None or row["binding"] == args.function_binding:
            return row["binding"], digest([row["binding"], args.card])
    return None, fallback


def outcome(result, *, browser):
    if result.get("session_handle_pending") is True:
        return "pending", "uncertain"
    if browser:
        # A click can have taken effect even if the following read or the transport fails.
        replies = [result]
        if result.get("freigabe") and isinstance(result.get("ergebnis"), dict):
            replies.append(result["ergebnis"])
        if any(
            "wartet_auf" in reply
            or reply.get("fehler")
            in ("unbestaetigt", "unklar", "chrome_antwortet_nicht", "dienst_weg")
            for reply in replies
        ):
            return "unclear", "uncertain"
        if result.get("freigabe") and result.get("zustand") in ("wartet", "laeuft"):
            return "pending", "uncertain"
        if result.get("fehler") in ("anderes_element", "seite_geaendert"):
            return "blocked", "wrong_target"
        if result.get("ok") is False:
            return "failed", "failed"
        if result.get("ok") is not True:
            return "unclear", "uncertain"
        if result.get("partial") or result.get("teilweise"):
            return "partial", "uncertain"
        return "returned", "none"
    state = result.get("result_state")
    if result.get("verification") == "not_confirmed":
        return "unclear", "mismatch"
    if state == "blocked":
        return state, "unavailable"
    if state in ("checked", "returned") and result.get("success") is True:
        return state, "none"
    if state == "partial":
        return state, "uncertain"
    return "unclear", "uncertain"


class Attempt:
    def __init__(self, config, task, args):
        self.started = time.monotonic_ns()
        self.root, self.owner = location(config, task["principal"])
        self.attempt = secrets.token_hex(32)
        self.task = digest(["card-task/1", self.owner, task["id"]])
        self.browser = task["operation"] == "browser.card"
        self.platform = "web" if self.browser else runtime.host_platform()
        self.environment = [
            self.owner,
            str(self.root),
            runtime.host_platform(),
            platform.machine(),
            platform.release(),
            __version__,
            args.browser if self.browser else "",
        ]
        self.binding = self.subject = None
        self.dispatched = False

    def bind(self, selection):
        try:
            if self.browser:
                self.binding, self.subject = web(selection)
            else:
                self.environment.append(selection.get("app_revision"))
                self.binding, self.subject = desktop(selection)
        except Exception:
            # Missing optional Atlas or stale metadata must not change an authorized action.
            self.binding = None

    def save(self, state, category):
        elapsed = (time.monotonic_ns() - self.started) // 1_000_000
        subject = self.subject or digest(["unknown", self.attempt])
        record = dict(
            format="kb-card-attempt/1",
            task=self.task,
            attempt=self.attempt,
            environment=digest(self.environment),
            platform=self.platform,
            subject=subject,
            binding=self.binding or digest(["unbound", subject]),
            state=state,
            category=category if self.binding else "unbound",
            elapsed_ms=min(elapsed, 86_400_000),
        )
        try:
            store.save(self.root, self.owner, record)
        except Exception:
            return {"stored": False, "attempt": self.attempt, "automatic_retry": False}
        return {"stored": True, "operation": "appcard.feedback", **record}


async def run(config, task, args, scope, running, progress):
    principal = task["principal"]
    if task["operation"] == "browser.card":
        from kirabridge.browser import cards, service
        from kirabridge.browser.operation import execute_browser_card

        if args.card in {"karten", "dienst.beenden"}:
            answer = await execute_browser_card(args, scope, running, principal=principal)
            return await summaries(config, principal, answer) if args.card == "karten" else answer

    attempt = Attempt(config, task, args)

    async def beginning(evidence):
        await running({**evidence, "card_attempt": attempt.attempt})
        attempt.dispatched = True

    async def report(handle):
        if attempt.dispatched:
            try:
                await progress({"card_feedback": handle, "automatic_retry": False})
            except Exception:
                pass  # Preserve the original cancellation/error, including loss of task ownership.

    async def finish(state, category):
        write = asyncio.create_task(asyncio.to_thread(attempt.save, state, category))
        try:
            return await asyncio.shield(write)
        except asyncio.CancelledError:
            await report(await write)
            raise

    try:
        if attempt.browser:
            where = (
                ""
                if cards.without_browser(args.card)
                else service.destination(service.folder(), args.browser)
            )
            args = args.model_copy(update={"browser": where})
            attempt.environment[-1] = where
            await asyncio.to_thread(attempt.bind, args)
            result = await execute_browser_card(args, scope, beginning, principal=principal)
        else:
            from .execute import execute_appcard

            result = await execute_appcard(args, scope, beginning, on_plan=attempt.bind)
    except BaseException as exc:
        if isinstance(exc, asyncio.CancelledError):
            failure = ("unclear" if attempt.dispatched else "aborted"), "interrupted"
        else:
            failure = ("unclear", "uncertain") if attempt.dispatched else ("blocked", "unavailable")
        await report(await finish(*failure))
        raise
    if "atlas_alert" in result and not attempt.browser:
        result["atlas_alert"]["attempt"] = attempt.attempt
    state, category = outcome(result, browser=attempt.browser)
    handle = await finish(state, category)
    return {**result, "card_feedback": handle}
