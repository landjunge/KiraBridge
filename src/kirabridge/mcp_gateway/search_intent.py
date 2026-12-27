"""Specific read routes for named products. Search never invokes a target tool."""

import re

from kirabridge.appcards.search import tokens


def desktop_operation(words):
    """Resolve short, complete desktop requests without inferring any action arguments."""
    for verbs, name in (
        ({"oeffne", "oeffnen", "starten", "open", "launch"}, "apps.launch"),
        ({"beenden", "beende", "schliessen", "schliesse", "close", "quit"}, "apps.quit"),
    ):
        if len(words & verbs) == 1:
            subject = words - verbs
            if subject == {"agent", "authority"} or (
                len(subject) == 1
                and subject
                & {
                    "app",
                    "application",
                    "programm",
                    "kiros",
                    "kirabridge",
                    "threaddesk",
                    "tollgate",
                }
            ):
                return name
            if name == "apps.quit" and subject in ({"terminal"}, {"terminal", "tab"}, {"tab"}):
                return "session.close"
    for name, phrases in (
        ("capture.display", ("bildschirmfoto", "screenshot", "bildschirm aufnehmen")),
        ("mouse.move", ("maus bewegen", "move mouse")),
        ("keyboard.control", ("tastatur druecken", "taste druecken", "press key")),
        ("keyboard.inspect", ("tastatur", "keyboard")),
        ("windows.focus", ("fenster fokussieren", "focus window")),
        ("clipboard.read", ("zwischenablage lesen", "read clipboard")),
        ("clipboard.info", ("zwischenablage", "clipboard")),
    ):
        if any(words == set(phrase.split()) for phrase in phrases):
            return name
    return None


def midi_ports_query(query):
    return " ".join(tokens(query)) in {
        "midi ports",
        "midi anschluesse",
        "midi anschluesse anzeigen",
    }


def card_app(query):
    words = set(tokens(query))
    if "4allpass" in words and words & {"karte", "karten", "card", "cards", "appkarte", "appcard"}:
        return "4AllPass"
    return None


def focused(query, rows, allowed, server, *, dynamic, language):
    """None leaves ordinary ranking in charge. [] prevents a cross-product fallback."""
    words = set(tokens(query))
    if query.strip().lower() in rows:
        return None
    de = language == "de"

    def operation(name, arguments=None, required=()):
        row = rows.get(name)
        if not row or (row["route"]["tool"] == "action_request" and not allowed("task.read")):
            return []
        return [
            {**row, "operation": name, "arguments": arguments or {}, "required": list(required)}
        ]

    def direct(tool, arguments, help_text, *, source=None, required=()):
        if not server._tool_manager.get_tool(tool):
            return []
        return [
            {
                **(rows[source] if source else {}),
                **({"operation": source} if source else {}),
                "effect": "read",
                "route": {"tool": tool, "arguments": arguments},
                "required": list(required),
                "help": help_text,
            }
        ]

    def automatic(name):
        return rows.get(name, {}).get("permission_decision", {}).get("automatic") is True

    phrase = " ".join(tokens(query))
    if midi_ports_query(query):
        return (
            direct("midi_ports", {}, "MIDI-Ports" if de else "MIDI ports")
            if allowed("midi.ports")
            else []
        )
    if phrase in {"logic status", "logic pro status"}:
        if not all(
            automatic(name) for name in ("apps.list", "accessibility.inspect", "windows.list")
        ):
            return []
        return direct("logic_status", {}, "Logic Pro · Status")
    if phrase in {"etc status", "bridge epoch", "queue catalog"}:
        if not allowed("task.read" if phrase == "queue catalog" else "bridge.health"):
            return []
        return direct(phrase.replace(" ", "_"), {}, phrase.title())

    if "threaddesk" in words:
        if "threaddesk.read" not in rows:
            return []
        ids = re.findall(r"(?i)\b[a-f0-9]{12}\b", query)
        args = {}
        if words & {
            "suche",
            "finde",
            "suchen",
            "durchsuchen",
            "finden",
            "find",
            "search",
            "arbeitsauftrag",
            "auftrag",
        }:
            name, required = "search_all", ["query"]
            help_text = "Suchbegriff in query angeben." if de else "Supply a search term in query."
        elif ids or words & {"thread", "lesen", "read"}:
            name, required = "get_thread", ["id"]
            help_text = "Thread-ID in id angeben." if de else "Supply the thread ID in id."
            if len(ids) == 1:
                args, required = {"id": ids[0]}, []
                help_text = "Thread lesen." if de else "Read thread."
        elif words & {"steht", "an", "status", "threads", "liste", "list", "offen", "aufgaben"}:
            name, required = "list_threads", []
            help_text = "Threads und Status auflisten." if de else "List threads and status."
        else:
            return None
        if name == "search_all" and "arbeitsauftrag" in words:
            args, required = {"query": "Arbeitsauftrag"}, []
            help_text = "Arbeitsauftrag suchen." if de else "Search for Arbeitsauftrag."
        if dynamic and automatic("threaddesk.read"):
            return direct(
                "threaddesk_dynamic_call",
                {"name": name, "arguments": args},
                help_text,
                source="threaddesk.read",
                required=["arguments." + k for k in required],
            )
        return operation(
            "threaddesk.read",
            {"tool": name, "arguments": args},
            ["arguments." + k for k in required],
        )

    if "tollgate" in words:
        if words & {"budget", "budgets", "budgetstatus", "guthaben"}:
            return operation("tollgate.budget.status")
        if words & {
            "modelle",
            "modell",
            "models",
            "model",
            "preise",
            "preis",
            "prices",
            "pricing",
            "kosten",
            "costs",
            "katalog",
            "catalog",
        }:
            if not allowed("agent.inspect"):
                return []
            providers = [p for p in ("openrouter", "groq") if p in words]
            help_text = (
                "TollGate-Modelle und Preise. Weiter mit catalog_offset=next_offset."
                if de
                else "Read TollGate models and prices. Page via catalog_offset=next_offset."
            )
            return [
                hit
                for provider in providers or ("openrouter", "groq")
                for hit in direct("agent_inventory", {"catalog_provider": provider}, help_text)
            ]
        return []

    if "4allpass" in words:
        if words & {"oeffne", "oeffnen", "open", "zeigen", "zeige", "show"} and not words & {
            "status",
            "nicht",
            "not",
            "karte",
            "tresor",
            "vault",
            "passwort",
        }:
            return operation("fourallpass.show")
        if words & {"gesperrt", "locked", "sperrstatus", "status"} and automatic(
            "accessibility.inspect_metadata"
        ):
            return direct(
                "fourallpass_vault_status",
                {},
                "4AllPass · Sperrstatus" if de else "4AllPass · lock status",
                required=["pid", "expected_started_at"],
            )
        return []

    if (
        words & {"agenten", "agents", "agent", "worker", "workers", "einzelworker"}
        and words
        & {
            "arbeiten",
            "arbeitet",
            "working",
            "aktiv",
            "aktiven",
            "aktive",
            "active",
            "laufen",
            "laeuft",
            "running",
            "status",
            "busy",
            "taetig",
            "anzeigen",
        }
        and not words & {"senden", "send", "prompt", "eingeben"}
    ):
        if not allowed("agent.inspect") or "agent.status" not in rows:
            return []
        if automatic("agent.status"):
            return direct(
                "agent_status",
                {},
                "Aufträge und Terminals prüfen. Sitzung allein belegt keine Arbeit."
                if de
                else "Inspect tasks and terminals. A session alone does not prove work.",
                source="agent.status",
            )
        return operation("agent.status")
    return None
