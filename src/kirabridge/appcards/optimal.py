"""The five-step path of `appcard.run`: find app and action, resolve the target, run, confirm.

The rules live in App Atlas (`appatlas.pathway`) and are used as installed, like the runner and
the translator. Without it `appcard.run` behaves as before: full parameters, `reply_only`.
"""

import re

from kirabridge.bridge_core.models import BridgeError

from . import runtime, search

# Atlas names the steps; these are the codes a caller sees for steps 1 and 2.
STOPPED = {"mehrdeutig": "ambiguous_action"}


def fitting(cards: list, given) -> list:
    """The cards with only the actions that take every given parameter, so "Notiz anlegen"
    with a folder means the action that takes one. All of them when none does."""
    narrowed = []
    for item in cards:
        actions = [a for a in item["card"]["actions"] if set(given) <= set(a["params"])]
        if actions:
            narrowed.append({**item, "card": {**item["card"], "actions": actions}})
    return narrowed or cards


def find_app(pathway, items: list, app: str) -> list:
    """The app's cards, also for "Apple Notes", "Notes.app" or "Notizen-App"."""
    try:
        return pathway.find_app(items, app)
    except pathway.Stop:
        plain = re.sub(r"^apple\s+|\.app$|[\s-]app$", "", app.strip(), flags=re.IGNORECASE)
        if plain == app or not plain:
            raise
        return pathway.find_app(items, plain)


# Names a caller is likely to use instead of a card's own parameter names.
SPELLINGS = {
    "content": "text",
    "body": "text",
    "new_text": "text",
    "search": "query",
    "new_title": "title",
    "new_name": "title",
}


PASSAGE = (("old_text", "find", "search", "from"), ("new_text", "replace", "replacement", "to"))


def spelled(app: str, params: dict) -> dict:
    """``params`` with other names for text, query and title replaced, for the actions that
    take names. A title beside a text is the text's first line: a new note has no own title."""
    offers = offered(app)
    if not offers:
        return params
    known = {name for names in offers.values() for name in names}
    result = dict(params)
    if "old" in known and not {"old", "new"} & set(result):  # one passage for another
        pairs = ((o, n) for o in PASSAGE[0] for n in PASSAGE[1])
        if pair := next((p for p in pairs if set(p) <= set(result)), None):
            result["old"], result["new"] = result.pop(pair[0]), result.pop(pair[1])
    if "note" in result and "name" in result and "title" in known and "title" not in result:
        result["title"] = result.pop("name")
    for other, name in SPELLINGS.items():
        if other in result and other not in known and name not in result:
            result[name] = result.pop(other)
    if {"title", "text"} <= set(result) and "note" not in result:
        title = result.pop("title")
        result["text"] = f"{title}\n{result['text']}"
    return result


def placed(action: dict, params: dict) -> dict:
    """Once the action is known: "title" or "name" names its note, "text" its search."""
    result = dict(params)
    for wanted, others in (("note", ("title", "name", "id")), ("query", ("text", "title"))):
        if wanted not in action["params"] or wanted in result:
            continue
        for other in others:
            if other in result and other not in action["params"]:
                result[wanted] = result.pop(other)
                break
    return result


def offered(app: str) -> dict:
    """{action: parameter names} of the app's actions that take names, for a rejected call."""
    pathway = runtime.atlas_pathway()
    if pathway is None:
        return {}
    items = [item for item, _ in search.index(runtime.store())]
    try:
        cards = find_app(pathway, items, app)
    except pathway.Stop:
        return {}
    return {
        action["id"]: sorted(action["params"])
        for item in cards
        for action in item["card"]["actions"]
        if action["routes"][0].get("adapter") in runtime.SCRIPTED
    }


# Words around what is wanted: "zeig mir bitte die Notiz", "add to my list".
AROUND = frozenset(
    "mir bitte mal noch die der das den dem eine einen einer meine meiner aus auf in im zu zur zum "
    "von liste please to the a an my me from on list".split()
)


def otherwise(pathway, every: list, cards: list, intent: str, given) -> tuple[dict, dict]:
    """(card, action) for an intent that no action fitting the parameters is named by.
    Never another action than the named one only because its parameters fit."""
    core = " ".join(w for w in intent.split() if w.casefold().strip(",.!?") not in AROUND)
    exact = [
        (item, action)
        for item in every
        for action in item["card"]["actions"]
        if action["routes"][0].get("adapter") in runtime.SCRIPTED
        and set(action["params"]) - {"formatting"} == set(given) - {"formatting"}
    ]
    tries = [(every, intent), (cards, core), (None, None), (every, core)]
    stopped = None
    for among, words in tries:
        if among is None:
            # The intent says nothing known: parameters only one action takes are clear.
            if given and len(exact) == 1:
                return exact[0]
            continue
        if not words:
            continue
        try:
            return pathway.find_action(among, words)
        except pathway.Stop as stop:
            if stop.choices:
                raise
            stopped = stopped or stop
    if found := best_match(cards, intent):
        for item in cards:
            for action in item["card"]["actions"]:
                if (item["card"]["id"], action["id"]) == found:
                    return item, action
    raise stopped


def identify(app: str, intent: str, given=()) -> tuple[str, str]:
    """(card id, action id) from an app name, what the caller wants done and the names of
    the parameters it brings."""
    pathway = runtime.atlas_pathway()
    if pathway is None:
        raise BridgeError("runner_unavailable", "Finding by app and intent needs App Atlas")
    items = [item for item, _ in search.index(runtime.store())]
    try:
        every = find_app(pathway, items, app)
        cards = fitting(every, given)
        try:
            item, action = pathway.find_action(cards, intent)
        except pathway.Stop as stop:
            if stop.choices:
                raise
            item, action = otherwise(pathway, every, cards, intent, given)
    except pathway.Stop as stop:
        choices = f": {', '.join(stop.choices[:8])}" if stop.choices else ""
        raise BridgeError(
            STOPPED.get(stop.blocker, "not_found"), f"{stop.blocker}{choices}"
        ) from None
    return item["card"]["id"], action["id"]


def best_match(cards: list, intent: str) -> tuple[str, str] | None:
    """Atlas knows the card's own words; the catalog search also knows synonyms. Only a match
    of every word that stands alone at the top counts."""
    rows = []
    for item in cards:
        found = search.exact_find(runtime.store(), intent, app=item["card"]["id"])
        if not found.get("partial_match"):
            allowed = {a["id"] for a in item["card"]["actions"]}
            rows += [r for r in found["results"] if r["action_id"] in allowed]
    rows.sort(key=lambda r: -r["score"])
    if not rows or (len(rows) > 1 and rows[0]["score"] == rows[1]["score"]):
        return None
    return rows[0]["card_id"], rows[0]["action_id"]


def may_omit(pathway, action: dict, route: dict) -> list:
    """App objects the caller may leave out; the app's default or only object is taken."""
    if pathway is None:
        return []
    return [name for name in action["params"] if pathway.may_omit(action, name, route)]


def one(plan: dict, operation: str, params: dict):
    """One adapter operation with exactly its own permission."""
    shared, adapter = plan["shared"], plan["adapter"]
    wanted = adapter.operations.get(operation)
    if wanted is None:
        return None
    return shared.invoke(
        adapter,
        operation,
        params,
        timeout=plan["timeout"],
        grants={shared.permission(adapter, wanted)},
    )


def plain(value):
    return value["id"] if isinstance(value, dict) and set(value) == {"id"} else value


def resolve_targets(plan: dict) -> dict | None:
    """Fill in ids for names and defaults, then translate. None, or why nothing was run."""
    pathway, action, values = plan["pathway"], plan["action"], dict(plan["values"])
    names = [
        name
        for name, spec in action["params"].items()
        if spec["type"] == "app_object" and not str(values.get(name, "")).startswith("kbref:")
    ]
    if not names:
        return None

    def refused(error: str, choices=()) -> dict:
        more = {"choices": [str(c) for c in choices][:20]} if choices else {}
        return {"success": False, "error": error, "outcome": "rejected", "step": 3, **more}

    def call(operation: str, params: dict) -> dict:
        reply = one(plan, operation, params)
        if reply is not None and reply.error == "target_not_unique":
            raise pathway.Stop(3, "mehrdeutig")
        if reply is None or reply.status != "ok":
            return {"ok": False, "value": None}
        data = reply.data or {}
        found = data.get("refs") if operation == "list" else None
        return {"ok": True, "value": found or plain(data.get("value"))}

    started = one(plan, "launch", {})
    if started is None or started.status != "ok":
        return refused("app_not_ready")
    for name in names:
        given = values.get(name)
        try:
            values[name] = pathway.resolve(
                plan["card"]["app"]["id"],
                plan["route"],
                name,
                given,
                call,
                plan["adapter"].dictionary,
            )
        except pathway.Stop as stop:
            if stop.blocker == "mehrdeutig":
                return refused("ambiguous_target", stop.choices)
            if given is None:
                return refused("target_required")
            # Not found under this id or name: the app gives its own answer to the value.
    plan["check"](values)
    plan["values"] = values
    plan["steps"] = [plan["translate"](plan["route"], values)]
    return None


def confirm(plan: dict, result: dict) -> dict:
    """Look at what a change left behind, with one separate read. Never repeats the change."""
    pathway, action = plan["pathway"], plan["action"]
    if action.get("effect") not in ("write", "destructive"):
        return {}

    def execute(reader: dict, route: dict, values: dict) -> dict:
        operation, params = plan["translate"](route, values)
        reply = one(plan, operation, params)
        if reply is None or reply.status != "ok" or (reply.data or {}).get("truncated"):
            return {"accepted": False, "value": None}
        return {"accepted": True, "value": plain((reply.data or {}).get("value"))}

    reply = {"value": result.get("ref") or plain(result.get("value"))}
    values = plan["values"]
    route = plan["route"]
    # Calendar creates in "container", but the existence check takes "calendar"
    # and a bare event UID. Do not feed the full kbref into the UID field.
    if (
        plan["card"]["app"]["id"] == "com.apple.iCal"
        and route.get("command") == "make"
        and route.get("class") == "event"
    ):
        values = {**values, "calendar": values.get("container")}
        reply = {"value": plain(result.get("value"))}
    try:
        if (
            plan["card"]["app"]["id"] == "com.apple.Notes"
            and action["id"] == "script.make.note"
            and route.get("command") == "make"
            and route.get("class") == "note"
        ):
            if _created_note_matches(plan, result, execute):
                return {"verification": "readback"}
            raise ValueError("Creation not verified")
        # Calendar uses its name as the lookup key. Reading the old name
        # after a rename cannot confirm the write. Check both keys.
        if (
            plan["card"]["app"]["id"] == "com.apple.iCal"
            and action["id"] == "set.calendar.name"
            and values["object"] != values["value"]
        ):
            exists = next(
                item for item in plan["card"]["actions"] if item["id"] == "script.exists.calendar"
            )
            old = execute(exists, exists["routes"][0], {"object": values["object"]})
            if not old["accepted"] or old["value"] is not False:
                raise ValueError("old calendar name did not disappear")
            values = {**values, "object": values["value"]}
        method, matches = pathway.verify(
            plan["card"],
            action,
            route,
            values,
            reply,
            execute,
            plan.get("before"),
        )
    except Exception:  # The change has happened: a failed look must not turn it into a failure.
        method, matches = "unreadable", False
    if method == "none":
        return {}
    if matches:
        return {"verification": method}
    return {
        "verification": "not_confirmed",
        **({"partial_verification": method} if method == "container_only" else {}),
        "blocker": "Die App hat den Aufruf angenommen; die Prüfung bestätigt ihn nicht. "
        "Nicht wiederholen, erst nachsehen.",
    }


def _notes_id(value, kind):
    import json

    value = plain(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing Notes ID")
    if value.startswith("kbref:"):
        chain = json.loads(value[6:])
        if not isinstance(chain, list) or not chain:
            raise ValueError("Invalid reference")
        for item in chain:
            if (
                set(item) != {"class", "id"}
                or not isinstance(item["id"], str)
                or not item["id"].strip()
                or item["class"] not in {"account", "folder", "note"}
            ):
                raise ValueError("Expected stable Notes reference")
        if chain[-1]["class"] != kind or any(x["class"] == "note" for x in chain[:-1]):
            raise ValueError("Wrong Notes object")
        return chain[-1]["id"]
    return value


def _note_body_matches(expected, actual):
    """Only allow exact text and known lossless Notes serializations."""
    import html

    if not isinstance(actual, str) or not isinstance(expected, str) or not expected.strip():
        return False
    forms = {expected}
    if "<" not in expected and ">" not in expected and "\n" not in expected:
        forms.add("<div>" + html.escape(expected, quote=False) + "</div>")
    title = re.fullmatch(r"<div><h1>([^<>\r\n]+)</h1></div>", expected)
    if title:
        formatted = f'<div><b><span style="font-size: 24px">{title[1]}</span></b></div>'
        forms.update((formatted, formatted.replace("&amp; ", "&amp ")))
    return actual in forms or any(s.endswith("</div>") and actual == s + "\n" for s in forms)


def _created_note_matches(plan, result, execute):
    note = _notes_id(result.get("ref") or result.get("value"), "note")
    if result.get("value") is not None and _notes_id(result["value"], "note") != note:
        return False
    folder = _notes_id(plan["values"]["container"], "folder")

    def read(prop):
        ((reader, route),) = [
            (a, r)
            for a in plan["card"]["actions"]
            if a["id"] == "get.note." + prop and a["effect"] == "read"
            for r in a["routes"]
            if r.get("kind") == "apple_event"
            and r.get("command") == "get"
            and r.get("class") == "note"
            and r.get("property") == prop
        ]
        seen = execute(reader, route, {"object": note})
        if not seen["accepted"]:
            raise ValueError("Unreadable note")
        return seen["value"]

    return (
        read("id") == note
        and read("container") == folder
        and _note_body_matches(plan["values"]["body"], read("body"))
    )
