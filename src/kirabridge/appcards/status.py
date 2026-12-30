"""Status is computed from receipts and host facts. A package cannot declare it."""

from . import schema

MIN_REPEATS = 5
PROVEN = ("tested_once", "reported", "native_verified", "approved")
MIN_VARIANTS = 3
REQUIRED = ("positive", "negative", "control_unchanged")
GUI_REQUIRED = ("wrong_window", "restart", "layout_change")
# Routes that act on a window. CLI and Apple events address files and objects directly.
GUI_KINDS = ("hotkey", "menu", "accessibility", "visual")
ORDER = (
    "blocked",
    "incompatible",
    "recheck",
    "unverified",
    "carried",
    "tested_once",
    "reported",
    "native_verified",
    "approved",
)


def compatibility(card, host):
    """host: platform, arch, locale, app_id, version, build."""
    if card["platform"] != host["platform"] or card["app"]["id"] != host["app_id"]:
        return "incompatible"
    if host["arch"] not in card["compat"]["archs"]:
        return "incompatible"
    if host["locale"] not in card["compat"]["locales"]:
        return "incompatible"
    exact = {"version": host["version"], "build": host["build"]} in card["compat"]["builds"]
    return "ok" if exact else "recheck"


def code_matches(receipt, card, route, host, carried):
    """Was this run made with the code here? With carried=True, an App Atlas maintainer may
    instead have recorded, with a reason, that the run also counts for the code here.
    """
    second = card.get("format") == schema.FORMAT_2
    moved = receipt.get("carried") if carried else None
    moved = moved if isinstance(moved, dict) and moved.get("reason") else {}
    if route["kind"] == "apple_event":
        used = receipt.get("adapter") or {}
        proven = [used.get("sha256"), used.get("files"), moved.get("adapter"), moved.get("files")]
        current = host.get("adapter")
        names = current if isinstance(current, tuple) else (current,)
        if not any(name is not None and name in proven for name in names):
            return False
        # Format 2 binds the app-specific translation AND the adapter.
        # A match for the shared library alone proves nothing about the translator.
        if not second:
            return True
    if route["kind"] == "adapter":
        # Other library adapters: the receipt must name the code installed now.
        used = receipt.get("adapter") or {}
        proven = [used.get("sha256"), used.get("files"), moved.get("adapter"), moved.get("files")]
        current = host.get("adapters", {}).get(route.get("adapter"))
        if current is None or current not in proven:
            return False
    if second:
        proven = [receipt.get("path"), moved.get("path")]
        current = host.get("path", {}).get(route["kind"])
        # App Atlas binds system tools and library adapters one by one.
        if isinstance(current, dict):
            current = current.get(route.get("tool") or route.get("adapter"))
        names = current if isinstance(current, tuple) else (current,)
        return any(name is not None and name in proven for name in names)
    return True


def passes(receipt, card, action, route, host, mode, carried=False, *, once=False):
    try:
        required = REQUIRED + (GUI_REQUIRED if route["kind"] in GUI_KINDS else ())
        return (
            receipt["format"] == "kb-receipt/1"
            and receipt["mode"] == mode
            and receipt["digest"] == schema.action_digest(card, action, route)
            and receipt["host"]["build"] == host["build"]
            and receipt["host"]["arch"] == host["arch"]
            and receipt["host"]["locale"] == host["locale"]
            # Executing code: the same as tested, or visibly carried over. Else unverified.
            and code_matches(receipt, card, route, host, carried)
            and all(receipt["cases"].get(name) == "pass" for name in required)
            # Version 2 asks for differing situations.
            and (
                card.get("format") != schema.FORMAT_2
                or receipt["variants"] >= (1 if once else MIN_VARIANTS)
            )
            and receipt["runs"] >= (1 if once else MIN_REPEATS)
            and receipt["passed"] == receipt["runs"]
        )
    except (KeyError, TypeError, AttributeError):
        return False


def route_status(card, action, route, receipts, host, revoked=False, trusted=False):
    """trusted: the package digest is listed in a signature-checked catalog."""
    if revoked:
        return "blocked"
    state = compatibility(card, host)
    if state != "ok":
        return state
    if not any(passes(r, card, action, route, host, "native") for r in receipts):
        if any(passes(r, card, action, route, host, "native", once=True) for r in receipts):
            return "tested_once"
        moved = any(
            passes(r, card, action, route, host, "native", True, once=True) for r in receipts
        )
        # Never more than "carried", signed or not: nothing was run with this code.
        return "carried" if moved else "unverified"
    # Receipts are claims of whoever built the package until a reviewer signs it.
    if not trusted:
        return "reported"
    if not any(passes(r, card, action, route, host, "kirabridge") for r in receipts):
        return "native_verified"
    return "approved"


def missing_evidence(card, receipts):
    """Actions without a passing native receipt for any declared build, arch and language."""
    hosts = [
        {**build, "arch": arch, "locale": lang}
        for build in card["compat"]["builds"]
        for arch in card["compat"]["archs"]
        for lang in card["compat"]["locales"]
    ]

    def proven(action):
        for receipt in receipts:
            used = receipt.get("adapter") if isinstance(receipt, dict) else None
            code = used.get("sha256") if isinstance(used, dict) else None
            if any(
                passes(
                    receipt,
                    card,
                    action,
                    route,
                    {
                        **host,
                        "adapter": code,
                        "adapters": {route.get("adapter"): code},
                        "path": {route["kind"]: receipt.get("path")},
                    },
                    "native",
                    once=True,
                )
                for route in action["routes"]
                for host in hosts
            ):
                return True
        return False

    return [a["id"] for a in card["actions"] if not proven(a)]


def rank(card, action, receipts, host, **trust):
    """Best usable routes first: status, then reliability, p95, CPU, memory."""
    rows = []
    for route in action["routes"]:
        state = route_status(card, action, route, receipts, host, **trust)
        fresh = [r for r in receipts if passes(r, card, action, route, host, "native")]
        best = (
            fresh
            or [r for r in receipts if passes(r, card, action, route, host, "native", once=True)]
            or [
                r
                for r in receipts
                if passes(r, card, action, route, host, "native", True, once=True)
            ]
        )
        metrics = best[-1].get("metrics") if best else None
        metrics = metrics if isinstance(metrics, dict) else {}
        numbers = {
            k: metrics[k]
            for k in ("p50_ms", "p95_ms", "cpu_ms", "max_rss_kb")
            if type(metrics.get(k)) in (int, float)
        }
        rows.append(
            {
                "route": route["id"],
                "kind": route["kind"],
                "status": state,
                "runs": best[-1]["runs"] if best else 0,
                "ack_reliable": bool(best and best[-1].get("ack_reliable") is True),
                **numbers,
            }
        )
    big = float("inf")
    # Beyond the required repeats, more runs say nothing about which route is better.
    rows.sort(
        key=lambda r: (
            -ORDER.index(r["status"]),
            r.get("p95_ms", big),
            r.get("cpu_ms", big),
            r.get("max_rss_kb", big),
        )
    )
    return rows
