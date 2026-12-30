"""Small permission-scoped projection for ChatGPT tool discovery."""

from kirabridge.appcards.search import tokens
from kirabridge.appcards.words import FILLERS
from kirabridge.bridge_core.models import BridgeError
from kirabridge.browser.finding import controls_request, find, selection
from kirabridge.browser.site_selection import function_result
from kirabridge.mcp_gateway.search_intent import card_app, desktop_operation, focused

ALIASES = {
    "tool_search": "werkzeug werkzeuge suchen finden tools search",
    "session.input": "terminal agent prompt senden send message eingabe auftrag cli "
    "codex claude gemini qwen grok copilot opencode kiros übergeben eingeben exact",
    "session.catalog": "terminal agent sitzung finden liste list target ziel fenster tab pane "
    "active aktiv aktive auswählen select find",
    "session.open": "terminal öffnen neu neues neue sitzung fenster tab tabs "
    "tab_of cmd+t argv starten open new window",
    "session.read": "terminal sitzung entwurf draft lesen read antwort agent agenten screen "
    "bildschirm erhalten last response reply letzte",
    "terminal.visible": "terminal shell befehl kommando command run execute ausführen starten",
    "terminal.output": "terminal ausgabe lesen read output stdout stderr",
    "task.observe": "auftrag rückmeldung status fortschritt progress ergebnis result "
    "events warten wait feedback annahme bestätigung anzeigen show lesen read",
    "task_diagnose": "auftrag fehler ursache diagnose blockiert blockade failure cause "
    "error blocked failed fehlgeschlagen",
    "task_get": "quittung receipt nachweis evidence angenommen accepted",
    "task_list": "aufträge liste tasks",
    "task_events": "ereignisse verlauf history",
    "session_enter": "enter return eingabetaste entwurf absenden",
    "file.read": "datei lesen",
    "file.list": "ordner dateien auflisten",
    "apps.list": "programme apps auflisten",
    "windows.list": "fenster auflisten",
    "appcard.find": "app aktion suchen find",
}
DIRECT = {
    "session.input": "session_prompt",
    "session.catalog": "session_catalog",
    "session.open": "session_open",
    "session.read": "session_read",
}


def matches(
    query, rows, security, principal, server, native_host, limit, *, dynamic=False, language="de"
):
    raw = set(tokens(query))
    wanted = (
        raw - FILLERS - {"und", "and", "wurde", "was", "warum", "why", "bitte", "please"} or raw
    )
    found = []
    options = {**rows, "tool_search": {"effect": "read", "route": {"tool": "tool_search"}}}

    def allowed(capability):
        try:
            security.principal(principal, capability)
            return True
        except BridgeError:
            return False

    can_read = allowed("task.read")
    if card_app(query):
        return [], False
    target = (
        desktop_operation(wanted) if native_host and query.strip().lower() not in rows else None
    )
    if target:
        if target not in rows:
            return [], True
        options = {target: rows[target]}
    else:
        specific = focused(query, rows, allowed, server, dynamic=dynamic, language=language)
        if specific is not None:
            return specific[:limit], True
    if can_read and not target:
        for tool in ("task_get", "task_events", "task_list", "task_diagnose"):
            options[tool] = {"effect": "read", "route": {"tool": tool}}
        for name in ("task.observe", "terminal.output"):
            if name == "terminal.output" and not allowed("process.inspect"):
                continue
            options[name] = {
                "effect": "read",
                "route": {"tool": "read_query", "arguments": {"query": {"operation": name}}},
            }
    prompt = options.get("session.input")
    native_prompt = (
        prompt
        and native_host
        and can_read
        and prompt["availability"].get("provider_eligible_for_submission") is not False
    )
    if native_prompt:
        options["session_enter"] = {**prompt, "route": {"tool": "session_enter"}}
    for name, row in options.items():
        route = row["route"]
        aliases = ALIASES.get(name, "")
        if name == "session.input":
            if native_prompt:
                route = {"tool": "session_prompt"}
            else:
                aliases = ""
        elif name == "session.open":
            if not can_read:
                continue
            route = {"tool": "session_open"}
        elif name in DIRECT and row["permission_decision"]["automatic"]:
            route = {"tool": DIRECT[name]}
        if name == "task_get" and wanted & {"angenommen", "accepted", "quittung", "receipt"}:
            aliases += " prompt auftrag task"
        tool = route["tool"]
        generic = tool in {"action_request", "read_query"}
        if tool in {"action_request", "terminal_control"} and not can_read:
            continue
        names = set(tokens(name))
        if not generic:
            names.update(tokens(tool))
        hits = wanted & (names | set(tokens(aliases)))
        if name == target:
            hits = wanted
        exact = (
            name == target
            or query.strip().lower() == name
            or (not generic and query.strip().lower() == tool)
        )
        if (
            native_host
            and not exact
            and name.startswith(
                ("windows.app.", "windows.console.", "windows.keyboard.", "windows.window.")
            )
        ):
            continue
        if not hits or (not exact and len(hits) * 2 < len(wanted)):
            continue
        if row.get("effect") != "read" and not exact and hits != wanted:
            continue
        entry = {**row, "route": route, "matched_terms": len(hits)}
        if name in rows or name in ("task.observe", "terminal.output"):
            entry["operation"] = name
        elif name == "session_enter":
            entry["operation"] = "session.input"
        if name in ("task.observe", "terminal.output"):
            entry["required_in_query"] = ["task_id"]
            if name == "task.observe":
                entry["help"] = (
                    "Set return_on_event=true and events_after=next_after "
                    "to get new progress before completion. Wait up to 18s on this task_id."
                )
                entry["optional_in_query"] = ["events_after", "wait_seconds", "return_on_event"]
        elif not generic:
            spec = server._tool_manager.get_tool(tool)
            entry["required"] = spec.parameters.get("required", [])
            entry["help"] = spec.description
        else:
            entry["schema_request"] = {
                "tool": "operation_catalog",
                "arguments": {"operations": [name], "compact": True},
            }
        found.append(((exact, len(hits), len(hits & names)), entry))
    found.sort(key=lambda pair: pair[0], reverse=True)
    # A named website has cards of its own; no other tool may be tried on it first.
    sites, _ = selection(query)
    controls = controls_request(query)
    if sites or controls:
        if not can_read or "browser.card" not in rows:
            return [], True
        entry = {
            **rows["browser.card"],
            "operation": "browser.card",
            "arguments": {"card": "karten", "params": {"suche": query}},
            "help": "Submit exactly these arguments. The answer names the function, its cards in "
            "order and what each takes. Read-only; asks nothing of the website.",
        }
        # Only catalog metadata is projected here. Keep the read-only route, even for
        # intents that ultimately require confirmation or multiple website steps.
        automatic = rows["browser.card"].get("permission_decision", {}).get("automatic")
        if controls and automatic:
            entry["suggested_card"] = "browser.sehen"
        elif len(sites) == 1 and automatic:
            functions = [
                {
                    "website": f["website"],
                    "id": f["id"],
                    "title": f["titel"][language],
                    "effect": selected["wirkung"],
                    "card_state": selected["card_state"],
                    "masks": [
                        {"id": mask["karte"], "state": mask["zustand"], "version": mask["version"]}
                        for mask in selected.get("masken", [])
                    ],
                }
                for f in find(query, most=min(limit, 5))
                if f["website"] == sites[0]
                for selected in [function_result(f, request=query)]
            ]
            if functions:
                entry["functions"] = functions
        return [entry], True
    # Do not suggest sending another prompt for an acknowledgement query.
    # Prefer exact tool names, then complete matches, before considering partials.
    if found and found[0][0][0]:
        return [entry for key, entry in found[:limit] if key[0]], True
    if target:
        return [], True
    complete = [entry for key, entry in found if key[1] == len(wanted)]
    if complete:
        return complete[:limit], True
    return [entry for _, entry in found[:limit]], False
