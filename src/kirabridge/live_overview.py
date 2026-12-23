"""The one mutable Live-Projektübersicht document and its publish guard.

The overview is a single ThreadDesk thread whose notes are rewritten in place,
so ChatGPT needs exactly one fetch and an event that changes nothing writes
nothing. Per-project detail stays in the existing "… Arbeiten" boards.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time

from kirabridge.bridge_core.models import BridgeError

OVERVIEW_MARKER = "kirabridge-live-overview:v1"
OVERVIEW_SCHEMA = "kirabridge.live-overview/v1"
NOTES_LIMIT = 100_000
HAUSMEISTER_ORDER_LIMIT = 500
# Timestamps describe when we looked, not how the project stands. They must stay out
# of the write guard or every idle refresh would count as a change and publish again.
_TIME_FIELDS = ("observed_at", "generated_at", "seen_at", "last_seen", "last_seen_age_seconds")


def signature(body: dict) -> str:
    def strip(value):
        if isinstance(value, dict):
            return {
                key: strip(item) for key, item in sorted(value.items()) if key not in _TIME_FIELDS
            }
        if isinstance(value, list):
            return [strip(item) for item in value]
        return value

    return json.dumps(strip(body), ensure_ascii=False, sort_keys=True, default=str)


# ThreadDesk refuses notes containing credentials. A git remote URL can legally
# carry one, so the rendered text is scrubbed before it can fail a whole publish.
_SECRET_LIKE = re.compile(
    r"(?i)(?:[?&](?:access_token|auth|key|token)=|://[^/\s:@]{1,64}:[^/\s:@]{1,64}@)"
)
_TOKEN_RUN = re.compile(r"[A-Za-z0-9_\-]{24,}")
_STANDS = ("widerspruch", "agent arbeitet", "auftrag wartet", "veraltet", "unfertig", "ruhend")


def scrub(value: str) -> str:
    if not _SECRET_LIKE.search(value):
        return value
    hidden = _SECRET_LIKE.sub("[geschützt]", value)
    return _TOKEN_RUN.sub("[gekürzt]", hidden)


def _shorten(value: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _stamp(seconds: float | None) -> str:
    if not isinstance(seconds, (int, float)):
        return "–"
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(seconds)) + "Z"


def _iso(value: str | None) -> str:
    return (value or "")[:16].replace("T", " ") or "–"


def project_stand(row: dict, conflicts: list[str]) -> str:
    """One label per project, most urgent first; a contradiction outruns a live agent."""
    if conflicts:
        return "widerspruch"
    if row.get("agent_running"):
        return "agent arbeitet"
    if row.get("waiting_orders"):
        return "auftrag wartet"
    if row.get("stale"):
        return "veraltet"
    if (row.get("git", {}).get("uncommitted") or {}).get("total"):
        return "unfertig"
    return "ruhend"


def conflicts_of(row: dict, resume: dict | None) -> list[str]:
    """Deterministic contradictions between what a project claims and what it shows."""
    notes = []
    git = row.get("git") or {}
    uncommitted = (git.get("uncommitted") or {}).get("total") or 0
    if resume and resume.get("claim") == "abgeschlossen" and uncommitted:
        notes.append(f"Board meldiert abgeschlossen, {uncommitted} Dateien noch ungesichert")
    ahead = git.get("ahead")
    if isinstance(ahead, int) and ahead > 0:
        notes.append(f"{ahead} {commits_word(ahead)} nicht auf dem Server")
    if git.get("upstream") is None and git.get("available"):
        notes.append("Branch ohne Upstream — letzter Push nicht belegbar")
    # A remote-tracking ref moved by a plain fetch is normal traffic, not a
    # contradiction; last_push.push_confirmed already states that in the table.
    if row.get("agent_running") and row.get("stale"):
        notes.append("Agent läuft, Projekt gilt dennoch als veraltet")
    if not row.get("agents") and resume and resume.get("agent"):
        notes.append(f"Letzter Agent {resume['agent']} ohne fortlebenden Prozess")
    return notes


def commits_word(count: int) -> str:
    return "lokaler Commit" if count == 1 else "lokale Commits"


def _row_json(row: dict, stand: str, conflicts: list[str], resume: dict | None) -> dict:
    git = row.get("git") or {}
    return {
        "name": row["project"],
        "stand": stand,
        "branch": git.get("branch"),
        "last_local_commit": git.get("local_commit"),
        "last_push": git.get("last_push"),
        "ahead": git.get("ahead"),
        "behind": git.get("behind"),
        "uncommitted": git.get("uncommitted"),
        "agents": row.get("agents") or [],
        "agent_running": bool(row.get("agent_running")),
        "waiting_orders": row.get("waiting_orders") or [],
        "taking_over": row.get("taking_over") or [],
        "next_step": (resume or {}).get("next_step"),
        "last_step": (resume or {}).get("last_step"),
        "interrupted": (resume or {}).get("interrupted"),
        "conflicts": conflicts,
        "stale": bool(row.get("stale")),
        "observed_at": row.get("observed_at"),
        "board_title": row.get("board_title"),
    }


def render(
    snapshot: dict,
    *,
    resumes: dict[str, dict] | None = None,
    limits: dict | None = None,
) -> dict:
    """Render the whole overview document plus its hash; nothing is written here."""
    limits = limits or {}
    max_projects = int(limits.get("max_projects", 24))
    resumes = resumes or {}
    moment = snapshot.get("collected_at") or time.time()
    rows = list(snapshot.get("projects") or [])
    shown, hidden = rows[:max_projects], len(rows) - max_projects
    payload = []
    for row in shown:
        resume = resumes.get(row["project"])
        conflicts = conflicts_of(row, resume)
        payload.append(_row_json(row, project_stand(row, conflicts), conflicts, resume))
    lines = [
        "# Live-Projektübersicht",
        f"Aktualisiert: {_stamp(moment)} · {len(payload)} Projekte · Schema: {OVERVIEW_SCHEMA}",
        "Ein Ereignis ohne Änderung schreibt nichts. Details je Projekt im eigenen Arbeiten-Board.",
        "",
        "| Projekt | Stand | Letzter Commit | Letzter Push | Uncommitted | Agent | Nächster Schritt | Zeitstempel |",  # noqa: E501
        "|---|---|---|---|---|---|---|---|",
    ]
    for item in payload:
        commit = item["last_local_commit"] or {}
        push = item["last_push"] or {}
        uncommitted = item["uncommitted"] or {}
        agents = ", ".join(item["agents"]) or "–"
        if item["agent_running"]:
            agents += " (live)"
        lines.append(
            "| "
            + " | ".join(
                (
                    _shorten(item["name"], 40),
                    item["stand"],
                    _shorten(f"{commit.get('short', '–')} ({_iso(commit.get('date'))})", 46),
                    _shorten(
                        f"{(push.get('sha') or '')[:8] or '–'} ({_iso(push.get('when'))}"
                        + (", Push" if push.get("push_confirmed") else ", nur fetch")
                        + ")"
                        if push
                        else "–",
                        46,
                    ),
                    f"{uncommitted.get('tracked', 0)}+{uncommitted.get('untracked', 0)}",
                    _shorten(agents, 30),
                    _shorten(item["next_step"] or "–", 60),
                    _iso(commit.get("date")),
                )
            )
            + " |"
        )
    flagged = [item for item in payload if item["conflicts"] or item["stale"]]
    lines += ["", "## Prüfung (Aktualität und Widersprüche)"]
    if flagged:
        for item in flagged:
            if item["stale"]:
                lines.append(f"- {item['name']}: keine Aktivität innerhalb des Zeitlimits")
            for note in item["conflicts"]:
                lines.append(f"- {item['name']}: {note}")
    else:
        lines.append("- keine Auffälligkeit")
    stalled = [item for item in payload if item["waiting_orders"]]
    if stalled:
        lines += ["", "## Liegen gebliebene Aufträge"]
        for item in stalled:
            for order in item["waiting_orders"][:3]:
                owners = ", ".join(order.get("may_take_over") or []) or "niemand angemeldet"
                lines.append(
                    f"- {item['name']} · {_shorten(order.get('title'), 70)} · "
                    f"{order.get('state')} · seit {order.get('age_hours')} h · übernehmen: {owners}"
                )
    if hidden > 0:
        lines += ["", f"{hidden} weitere Projekte nicht angezeigt (max_projects={max_projects})."]
    body = {"schema": OVERVIEW_SCHEMA, "generated_at": moment, "projects": payload}
    lines += [
        "",
        "```json",
        json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str),
        "```",
    ]
    text = scrub("\n".join(lines))
    if len(text) > NOTES_LIMIT:
        raise BridgeError("overview_too_large", "Live overview exceeds the ThreadDesk note limit")
    return {
        "text": text,
        "sha256": hashlib.sha256(signature(body).encode("utf-8")).hexdigest(),
        "project_count": len(payload),
        "hidden_count": max(0, hidden),
        "flagged_count": len(flagged),
    }


def _fetch(thread_id: str) -> dict:
    return {"tool": "get_thread", "arguments": {"id": thread_id}}


_UNTRUSTED = re.compile(r'^\s*<untrusted source="[^"]*">\s*(.*?)\s*</untrusted>\s*$', re.DOTALL)


def unwrap(value: str | None) -> str:
    """ThreadDesk returns fields as untrusted data inside an explicit envelope.

    Comparing the raw string against a marker never matches once that envelope is
    there, which would make the idempotent find-or-create silently create a second
    overview thread under any other title.
    """
    text = (value or "").strip()
    match = _UNTRUSTED.match(text)
    return (match.group(1) if match else text).strip()


def find_overview(threads: list, title: str) -> dict | None:
    """The description marker wins; the title is only a fallback for a manual board."""
    for row in threads:
        if unwrap(row.get("description")) == OVERVIEW_MARKER:
            return row
    for row in threads:
        if unwrap(row.get("title")) == title:
            return row
    return None


async def _threads(bridge, principal: str) -> list:
    from kirabridge import threaddesk_dynamic

    listing = await threaddesk_dynamic.read(bridge, principal, "list_threads", {})
    rows = listing.get("value")
    if not listing.get("success") or not isinstance(rows, list):
        # A failed listing is not evidence that the overview is missing.
        raise BridgeError("overview_thread_failed", "Thread list unavailable")
    return rows


async def ensure_thread(bridge, principal: str, title: str, *, threads=None) -> dict:
    """Use only the current refresh's listing, never a cross-request cache."""
    from kirabridge import threaddesk_dynamic

    if threads is None:
        threads = await _threads(bridge, principal)
    found = find_overview(threads, title)
    if found:
        return {
            "thread_id": found["id"],
            "revision": int(found.get("revision") or 0),
            "created": False,
        }
    operation = "overview-create-" + hashlib.sha256(title.encode()).hexdigest()[:16]
    result = await threaddesk_dynamic.call(
        bridge,
        principal,
        "thread_manage",
        {
            "action": "create",
            "data": {"title": title, "description": OVERVIEW_MARKER, "parent_thread_id": None},
            "operation_id": operation,
            "expected_revision": 0,
        },
        operation,
    )
    # call() nests the peer answer under "value": reading result["thread"] finds
    # nothing on a mutation that actually succeeded, and the caller would then
    # create a second overview board on every restart.
    value = result.get("value") if isinstance(result.get("value"), dict) else {}
    thread = value.get("thread") or result.get("thread") or {}
    thread_id = thread.get("id") or value.get("thread_id") or result.get("thread_id")
    if not result.get("success") or not thread_id:
        reason = (result.get("error") or {}).get("code") or value.get("action") or "no_thread_id"
        raise BridgeError(
            "overview_thread_failed", f"Could not create the overview thread: {reason}"
        )
    return {
        "thread_id": thread_id,
        "revision": int(thread.get("revision") or value.get("revision") or 0),
        "created": True,
    }


async def publish(
    bridge,
    principal: str,
    snapshot: dict,
    *,
    resumes: dict[str, dict] | None = None,
    limits: dict | None = None,
    force: bool = False,
    threads: list | None = None,
) -> dict:
    """Rewrite the overview in place, but only when the rendered document changed."""
    from kirabridge import threaddesk_dynamic

    document = render(snapshot, resumes=resumes, limits=limits)
    board = await ensure_thread(
        bridge, principal, (limits or {}).get("title", "Live-Projektübersicht"), threads=threads
    )
    if not force and await _already_stored(
        bridge, principal, board["thread_id"], document["sha256"]
    ):
        return {
            "written": False,
            "reason": "unchanged",
            **board,
            "sha256": document["sha256"],
            "fetch": _fetch(board["thread_id"]),
        }
    # A durable task keys on operation_id, so reusing one content hash for a later
    # attempt collides with the finished task instead of reporting no change. The
    # attempt token keeps retries of this one call idempotent; expected_revision is
    # what actually protects against losing an update.
    operation = f"overview-note-{document['sha256'][:16]}-{int(time.time() * 1000)}"
    result = await threaddesk_dynamic.call(
        bridge,
        principal,
        "thread_manage",
        {
            "action": "set_note",
            "id": board["thread_id"],
            "data": {"text": document["text"], "append": False},
            "operation_id": operation,
            "expected_revision": board["revision"],
        },
        operation,
        compact_response=True,
    )
    if not result.get("success"):
        code = ((result.get("error") or {}).get("code")) or "overview_publish_failed"
        raise BridgeError(code, "Could not publish the live overview")
    value = result.get("value") if isinstance(result.get("value"), dict) else {}
    written_thread = value.get("thread") or result.get("thread") or {}
    revision = written_thread.get("revision") or value.get("revision") or board["revision"] + 1
    return {
        "written": True,
        **board,
        "revision": revision,
        "sha256": document["sha256"],
        "project_count": document["project_count"],
        "document": document,
        "fetch": _fetch(board["thread_id"]),
    }


def document_signature(text: str) -> str | None:
    """Recover the state signature from a stored overview document.

    Comparing rendered text would defeat the guard: the document repeats each
    project's observation time, and any new collection stamps it afresh. The embedded
    JSON block carries the state itself, and signature() already ignores the time
    fields, so unchanged state hashes the same across processes.
    """
    marker = "```json\n"
    start = text.rfind(marker)
    if start < 0:
        return None
    body = text[start + len(marker) :].split("\n```", 1)[0]
    try:
        parsed = json.loads(body)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or parsed.get("schema") != OVERVIEW_SCHEMA:
        return None
    return hashlib.sha256(signature(parsed).encode("utf-8")).hexdigest()


async def _already_stored(bridge, principal: str, thread_id: str, digest: str) -> bool:
    """Ask ThreadDesk what it actually holds, so the guard outlives this process.

    An in-process memory of the last digest would make every separate CLI call, and
    every daemon restart, republish the same unchanged document. When the stored
    document cannot be read, this reports a change: writing an up-to-date overview is
    safe, silently keeping a stale one is not.
    """
    from kirabridge import threaddesk_dynamic

    try:
        stored = await threaddesk_dynamic.read(bridge, principal, "get_thread", {"id": thread_id})
    except BridgeError:
        return False
    value = stored.get("value") if isinstance(stored.get("value"), dict) else {}
    thread = value.get("thread") or value
    notes = thread.get("notes")
    if not isinstance(notes, str) or not notes.strip():
        return False
    stored_digest = document_signature(unwrap(notes))
    return stored_digest is not None and stored_digest == digest


def hausmeister_order(document: dict) -> str:
    """Fixed, short review order: the Hausmeister judges, this module only measures."""
    summary = (
        f"Prüfe diese Live-Projektübersicht ({document['project_count']} Projekte) auf "
        f"Aktualität und Widersprüche. {document['flagged_count']} Auffälligkeiten sind "
        "im Abschnitt Prüfung aufgelistet. Nenne veraltete Projekte und Widersprüche, "
        "die dort nicht stehen. Lösche nichts und fordere keine Schlüssel an."
    )
    return summary[:HAUSMEISTER_ORDER_LIMIT]


def workspace_id(bridge) -> str:
    """ThreadDesk's opaque binding for the configured workspace.

    Every td_* command tool takes this in its envelope. It is derived by ThreadDesk
    itself as "ws-" + sha256(resolved workspace path), see
    threaddesk/services/commands/model.py:workspace_identity.
    """
    from pathlib import Path

    path = str(Path(bridge.config.threaddesk.workspace).resolve())
    return "ws-" + hashlib.sha256(path.encode()).hexdigest()[:32]


async def ask_hausmeister(
    bridge, principal: str, thread_id: str, document: dict, revision: int
) -> dict:
    """Hand the freshness and contradiction review to the ThreadDesk Hausmeister.

    Command tools take a generic envelope (workspace_id, arguments, operation_id,
    expected_revision) rather than the command's own fields, and
    expected_revision is the reviewed thread's revision, because the command declares
    revision_target = "thread_id".
    """
    from kirabridge import threaddesk_dynamic

    order = hausmeister_order(document)
    workspace = workspace_id(bridge)
    # The reviewed ThreadDesk revision already identifies the published job input.
    # A transport repeat keeps the exact order identity instead of minting another job.
    operation = (
        "overview-review-"
        + hashlib.sha256(
            signature(
                {
                    "workspace": workspace,
                    "thread": thread_id,
                    "revision": revision,
                    "document": document["sha256"],
                    "order": order,
                }
            ).encode()
        ).hexdigest()
    )
    try:
        result = await threaddesk_dynamic.call(
            bridge,
            principal,
            "td_hausmeister__enqueue",
            {
                "workspace_id": workspace,
                "arguments": {"thread_id": thread_id, "order": order, "task_id": operation},
                "operation_id": operation,
                "expected_revision": revision,
            },
            operation,
        )
    except BridgeError as exc:
        # The overview is already published; a refused review must not hide that.
        return {"requested": False, "error": exc.code}
    value = result.get("value") if isinstance(result.get("value"), dict) else {}
    inner = value.get("result") if isinstance(value.get("result"), dict) else {}
    # A transport success is not a booking. The live answer was
    # {"ok": false, "error": "module_disabled", "job": null} inside success=true,
    # so reporting requested=true here would claim a review that never runs.
    if not result.get("success"):
        return {
            "requested": False,
            "duplicate": False,
            "job_id": None,
            "error": (result.get("error") or {}).get("code") or "enqueue_failed",
        }
    if (
        inner.get("ok") is False
        and inner.get("error") == "kiros_handoff_unavailable"
        and "job" in inner
        and inner["job"] is None
    ):
        return {
            "requested": False,
            "duplicate": bool(value.get("duplicate")),
            "job_id": None,
            "error": "kiros_handoff_unavailable",
            "handoff": {"order_id": operation, "order": order},
        }
    return {
        "requested": bool(inner.get("ok")),
        "duplicate": bool(inner.get("duplicate") or value.get("duplicate")),
        "job_id": (inner.get("job") or {}).get("id")
        if isinstance(inner.get("job"), dict)
        else None,
        "error": inner.get("error") or None,
    }


def take_over_candidates(config, row: dict) -> list[str]:
    """Agents that could pick this project up: configured, and not already running here."""
    running = set(row.get("agents") or [])
    workers = getattr(getattr(config, "team", None), "workers", {}) or {}
    names = []
    for principal, worker in workers.items():
        agent = getattr(worker, "agent", None) or principal
        if principal in running or agent in running:
            continue
        names.append(principal)
    return sorted(set(names))


def _board_index(threads: list, wanted: set[str]) -> dict[str, str]:
    index = {}
    for row in threads:
        title = row.get("title")
        if title in wanted and title not in index:
            index[title] = row["id"]
    return index


async def refresh(bridge, principal: str, *, force: bool = False) -> dict:
    """Collect, judge, and publish once. The whole order runs through this call."""
    from kirabridge import project_inventory, resume_points

    config = bridge.config
    limits = config.live_overview
    if not limits.enabled:
        raise BridgeError("overview_disabled", "Live overview is disabled")
    if not config.threaddesk.workspace:
        raise BridgeError("overview_workspace", "ThreadDesk workspace is not configured")
    projects = project_inventory.load_projects(config)[: limits.max_projects]
    snapshot = await project_inventory.collect(projects, stale_seconds=limits.stale_seconds)
    wanted = {spec.board_title for spec in projects if spec.board_title}
    threads = await _threads(bridge, principal)
    boards = _board_index(threads, wanted)
    # Worker cwds widen the join: a team order may run in a worktree of the project.
    worker_cwds: dict[str, list[str]] = {}
    for spec in projects:
        prefixes = [str(spec.path)]
        for worker in (getattr(config.team, "workers", {}) or {}).values():
            cwd = getattr(worker, "cwd", None)
            if not cwd:
                continue
            resolved = project_inventory.assign_project(cwd, [spec])
            if resolved == spec.name or (resolved is None and str(cwd).startswith(str(spec.path))):
                prefixes.append(str(cwd))
        worker_cwds[spec.name] = prefixes
    grouped = resume_points.orders_for_project(
        bridge.store, worker_cwds, stale_seconds=limits.stale_seconds
    )
    resumes = {}
    for row in snapshot["projects"]:
        orders = grouped.get(row["project"], [])
        row["waiting_orders"] = [
            {
                "id": item["id"],
                "title": item["title"],
                "state": item["state"],
                "age_hours": item["age_hours"],
                "assignee": item["assignee"],
                "may_take_over": take_over_candidates(config, row),
            }
            for item in orders
            if item["stale"]
        ]
        resumes[row["project"]] = resume_points.resume_for(
            row["project"], row, orders, take_over=take_over_candidates(config, row)
        )
    settings = {
        "max_projects": limits.max_projects,
        "title": limits.title,
    }
    published = await publish(
        bridge, principal, snapshot, resumes=resumes, limits=settings, force=force, threads=threads
    )
    outcome = {"overview": published, "resumes": {}, "hausmeister": None}
    if published.get("written"):
        if limits.ask_hausmeister:
            document = published["document"]
            outcome["hausmeister"] = await ask_hausmeister(
                bridge, principal, published["thread_id"], document, published["revision"]
            )
        for name, resume in resumes.items():
            spec = next((item for item in projects if item.name == name), None)
            board = boards.get(spec.board_title) if spec and spec.board_title else None
            if board is None:
                outcome["resumes"][name] = {"written": False, "reason": "board_unresolved"}
                continue
            try:
                outcome["resumes"][name] = await asyncio.to_thread(
                    resume_points.write_resume_point,
                    config.threaddesk.workspace,
                    board,
                    resume,
                    actor="KiraBridge",
                )
            except BridgeError as exc:
                outcome["resumes"][name] = {"written": False, "reason": exc.code}
    outcome["project_count"] = len(snapshot["projects"])
    outcome["unassigned_agents"] = snapshot["unassigned"]
    return outcome


class LiveOverview:
    """Event-driven owner mounted on the bridge, following the workplan_loop pattern."""

    def __init__(self, bridge) -> None:
        self.bridge = bridge
        self.last_run = 0.0
        self.pending = False
        self.inflight = None
        self.last_result: dict | None = None

    def observe(self, *_args, **_kwargs) -> None:
        """Called on every terminal task transition; coalesced, never blocking."""
        if not self.bridge.config.live_overview.enabled:
            return
        self.pending = True
        task = self.inflight
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.inflight = loop.create_task(self.run_now("event"))

    async def run_now(self, trigger: str) -> dict:
        self.pending = False
        gap = self.bridge.config.live_overview.min_publish_seconds
        since = time.time() - self.last_run
        if trigger == "event" and since < gap:
            # Keep the trigger alive instead of dropping the state change it reported.
            self.pending = True
            await asyncio.sleep(max(0.0, gap - since))
        self.last_run = time.time()
        try:
            self.last_result = await refresh(self.bridge, "local", force=trigger == "manual")
            self.last_result["trigger"] = trigger
        except BridgeError as exc:
            self.last_result = {"trigger": trigger, "error": exc.code}
        except Exception as exc:  # noqa: BLE001 - a bad pass must not end the loop
            # Without this, one unexpected value in the operator's own task rows
            # would stop the overview from ever refreshing again, silently.
            self.last_result = {
                "trigger": trigger,
                "error": f"{type(exc).__name__}",
            }
        self._record(trigger)
        return self.last_result

    def _record(self, trigger: str) -> None:
        """One audit row per pass, so the loop can be proven alive from the chain."""
        store = getattr(self.bridge, "store", None)
        if store is None:
            return
        result = self.last_result or {}
        overview = result.get("overview") or {}
        try:
            store.audit(
                "overview.refresh",
                "local",
                None,
                {
                    "trigger": trigger,
                    "outcome": (
                        "error"
                        if result.get("error")
                        else ("written" if overview.get("written") else "unchanged")
                    ),
                    "error": result.get("error"),
                    "sha256": (overview.get("sha256") or result.get("sha256") or "")[:16],
                    "projects": result.get("project_count"),
                },
            )
        except Exception:  # noqa: BLE001 - observability must not break the refresh
            pass

    async def maintain(self) -> None:
        """Timer floor so a project with no new events still ages visibly."""
        while True:
            await asyncio.sleep(self.bridge.config.live_overview.min_publish_seconds)
            if not self.bridge.config.live_overview.enabled:
                continue
            if self.inflight is not None and not self.inflight.done():
                continue
            # A recently completed event refresh already covered this timer tick.
            if time.time() - self.last_run < self.bridge.config.live_overview.min_publish_seconds:
                continue
            self.inflight = asyncio.create_task(self.run_now("timer"))
            await self.inflight
            if self.pending:
                # A terminal event arrived after the timer started collecting.
                # Schedule one trailing observation using the usual debounce.
                self.observe()


def attach(bridge) -> LiveOverview | None:
    if not bridge.config.live_overview.enabled:
        return None
    overview = LiveOverview(bridge)
    bridge.live_overview = overview
    return overview
