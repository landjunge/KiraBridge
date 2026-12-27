"""Specific read routes for named products. Search never invokes a target tool."""

import re

from kirabridge.appcards.search import tokens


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

    if "threaddesk" in words:
        if "threaddesk.read" not in rows:
            return []
        ids = re.findall(r"(?i)\b[a-f0-9]{12}\b", query)
        args = {}
        if words & {
            "suche",
            "finde",
            "suchen",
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
