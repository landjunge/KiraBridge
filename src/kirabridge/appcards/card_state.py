"""Compact evidence for discovery. A package claim never attests to the current host."""

import re
from copy import deepcopy

from . import advice, schema, status

_LEVEL = {
    "unverified": "described",
    "tested_once": "tested_once",
    "reported": "reported",
    "native_verified": "verified",
    "approved": "verified",
    "carried": "recheck",
    "recheck": "recheck",
    "incompatible": "recheck",
}


def _contract(projected):
    detail = projected.get("advice", {})
    binding = detail.get("binding")
    contract = detail.get("contract")
    if not (
        detail.get("format") == "kb-action-contract/1"
        and isinstance(binding, str)
        and re.fullmatch("[a-f0-9]{64}", binding)
        and isinstance(contract, dict)
    ):
        return {"binding": None, "gaps": ["contract.unavailable"]}
    gaps = [
        gap
        for gap in contract.get("gaps", ())
        if isinstance(gap, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", gap)
    ]
    hints = detail.get("navigation_hints")
    return {
        "binding": binding,
        **({"gaps": gaps[:8]} if gaps else {}),
        **({"navigation_hints": deepcopy(hints)} if hints else {}),
    }


def _recorded(card, action, route, receipts):
    """Assess *recorded* builds with their original code, never the active installation.

    Only declared versions and native receipts bound to this action and route count.
    Do not merge repeat counts, versions or contradictory claims into a stronger result.
    """
    if not receipts:
        return []
    compat = card["compat"]
    digest = schema.action_digest(card, action, route)
    records = {}
    for r in receipts:
        if not isinstance(r, dict) or r.get("digest") != digest or r.get("mode") != "native":
            continue
        source = r.get("host")
        if not isinstance(source, dict) or (
            r.get("action", action["id"]) != action["id"]
            or r.get("route", route["id"]) != route["id"]
            or source.get("platform", card["platform"]) != card["platform"]
            or source.get("arch") not in compat["archs"]
            or source.get("locale") not in compat["locales"]
        ):
            continue
        builds = [
            b
            for b in compat["builds"]
            if b["build"] == source.get("build")
            and b["version"] == source.get("version", b["version"])
        ]
        if len(builds) != 1:
            continue
        adapter = r.get("adapter")
        code = adapter.get("sha256") if isinstance(adapter, dict) else None
        host = {
            **source,
            "adapter": code,
            "adapters": {route.get("adapter"): code},
            "path": {route["kind"]: r.get("path")},
        }
        runs = r.get("runs")
        valid = (
            type(runs) is int
            and type(r.get("passed")) is int
            and isinstance(r.get("cases"), dict)
            and all(value == "pass" for value in r["cases"].values())
            and (
                route["kind"] not in ("apple_event", "adapter")
                or isinstance(code, str)
                and bool(code)
            )
            and (
                card.get("format") != schema.FORMAT_2
                or isinstance(r.get("path"), str)
                and bool(r["path"])
                and type(r.get("variants")) is int
                and r["variants"] <= runs
            )
            and status.passes(r, card, action, route, host, "native", once=True)
        )
        state = "recheck"
        if valid:
            if r.get("carried"):
                state = "carried"
            elif status.passes(r, card, action, route, host, "native"):
                state = "reported"
            else:
                state = "tested_once"
        key = (builds[0]["version"], builds[0]["build"], source["arch"], source["locale"], state)
        records[key] = max(records.get(key, 0), runs if valid else 0)
    return [
        dict(version=v, build=b, arch=a, locale=lang, status=s, runs=n)
        for (v, b, a, lang, s), n in sorted(records.items())
    ]


def package_state(item, doc, projected=None):
    """Immutable for one indexed package and companion. Compute only on a returned hit."""
    if projected is None:
        projected = advice.project({}, item=item, doc=doc)
    card, action = item["card"], doc["action"]
    routes = []
    for route in action["routes"]:
        evidence = _recorded(card, action, route, item.get("receipts", ()))
        row = {"id": route.get("id"), "kind": route["kind"]}
        if evidence:
            row["package"] = evidence[:8]
            if len(evidence) > 8:
                row["omitted"] = len(evidence) - 8
        routes.append(row)
    return {**_contract(projected), "card_version": card.get("version"), "routes": routes}


def desktop(snapshot, details, installed, ranked):
    """Always use the selected runner for the device grade, even if a better one exists."""
    state = deepcopy(snapshot)
    statuses = {r["route"]: r for r in ranked}
    catalog_only = details["status"] == "not_probed"
    for route in state["routes"]:
        row = statuses.get(route["id"], {})
        route["status"] = row.get("status", "not_probed" if catalog_only else "unknown")
        if type(row.get("runs")) is int:
            route["runs"] = row["runs"]
    level = _LEVEL.get(details["status"], "unknown")
    if catalog_only:
        # A multi-route result has no selected route. Never pick the best historical claim.
        levels = {
            _LEVEL[record["status"]]
            for route in state["routes"]
            for record in route.get("package", ())
        }
        level = "described"
        if len(state["routes"]) == 1 and levels:
            level = next(iter(levels)) if len(levels) == 1 else "recheck"
            if state["routes"][0].get("omitted"):
                level = "unknown"
    elif details["selected_route"] is None:
        level = "missing"
    if installed:
        state["app_version"] = installed.get("version")
        state["build"] = installed.get("build")
    return {
        **state,
        "level": level,
        "scope": "package" if catalog_only else "device",
        "selected_route": details["selected_route"],
        "available": details["available"],
        "permission_status": details["permission_status"],
        "experience": None,
    }


def website(result, registry):
    """Exported checks concern the whole function, never the current page or user."""
    stage = result.get("geprueft")
    if not result["ablauf"] or any(s not in registry for s in result["ablauf"]):
        level = "missing"
    elif stage == "entwurf":
        level = "described"
    elif stage in ("uebungsseite", "live", "chatgpt"):
        level = "reported"
    else:
        level = "unknown"
    return {
        **_contract(result),
        "level": level,
        "scope": "function_export",
        "evidence": stage if stage in ("entwurf", "uebungsseite", "live", "chatgpt") else "unknown",
        "available": None,
        "permission_status": "not_checked",
        "experience": None,
    }
