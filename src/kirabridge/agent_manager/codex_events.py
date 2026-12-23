"""One fresh Codex exec process per explicitly configured Linux event task."""

import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError, UncertainExecution


def require_subscription(directory, task, target):
    """Use only the configured sidecar's verification, never a caller's ID alone."""
    path = Path(directory) / "events.sqlite3"
    try:
        for entry, check_type in ((path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
            info = entry.lstat()
            if not check_type(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise BridgeError("event_subscription", "Expected a private event journal")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            match = db.execute(
                "SELECT 1 FROM subscriptions WHERE id=? AND target=? AND principal=? "
                "AND task_id=? AND state='active' AND verified>0 AND expires>?",
                (target[5:], target, task["principal"], task["id"], time.time()),
            ).fetchone()
    except (OSError, ValueError, sqlite3.Error):
        match = None
    if not match:
        raise BridgeError("event_subscription", "No active verified subscription for this task")


class CodexEventTurn:
    """Bind the stdout stream to one new thread and one turn of this Core task."""

    def __init__(self, task_id):
        self.task_id = task_id
        self.thread = None
        self.started = self.completed = self.failed = False
        self.answer_seen = False
        self.last = None
        self.steps = {}
        self.turn_id = None

    def binding(self):
        # exec --json has no provider turn ID. The one-shot task owns the process.
        return {"session_id": self.thread, "handoff_id": self.task_id, "execution_id": self.task_id}

    async def observe(self, row, progress):
        kind = row.get("type")
        if kind == "thread.started":
            thread = row.get("thread_id")
            if (
                self.thread
                or not isinstance(thread, str)
                or not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", thread)
            ):
                raise UncertainExecution("agent_identity", "Expected one new Codex thread")
            self.thread = thread
            await progress({**self.binding(), "agent": "codex", "event": "session_created"})
            return
        item = row.get("item") or {}
        for record in (row, item):
            if not isinstance(record, dict) or record.get("thread_id", self.thread) != self.thread:
                raise UncertainExecution("agent_identity", "Codex thread changed")
            if "turn_id" in record:
                turn = record["turn_id"]
                if not isinstance(turn, str) or not turn or self.turn_id not in (None, turn):
                    raise UncertainExecution("agent_identity", "Codex turn changed")
                self.turn_id = turn
        if self.completed:
            raise UncertainExecution("agent_identity", "Unexpected Codex event stream")
        if kind in {"error", "turn.failed"}:
            self.failed = True
        elif kind == "turn.started":
            if not self.thread or self.started:
                raise UncertainExecution("agent_identity", "Expected one bound Codex turn")
            self.started = True
        elif kind in {"item.completed", "turn.completed"}:
            if not self.started:
                raise UncertainExecution("agent_identity", "Codex turn not started")
            if kind == "turn.completed":
                self.completed = True
                return
            if item.get("type") != "agent_message" or self.failed:
                return
            text = item.get("text")
            if not isinstance(text, str) or not isinstance(item.get("id"), str) or not item["id"]:
                raise UncertainExecution("agent_identity", "Incomplete Codex message")
            marker = re.fullmatch(
                r"KB_EVENT (plan_changed|blocked|check_passed) ([1-9][0-9]?)", text
            )
            self.last = None
            if not marker:
                if item.get("phase") in (None, "final_answer"):
                    if self.answer_seen or not item["id"].strip():
                        raise UncertainExecution("agent_identity", "Ambiguous Codex final answer")
                    self.answer_seen = True
                    self.last = (item["id"], text)
                return
            if item.get("phase") not in (None, "commentary"):
                return
            step, label = int(marker[2]), marker[1]
            if step in self.steps:
                if self.steps[step] != label:
                    raise UncertainExecution("agent_identity", "Conflicting Codex step")
                return
            self.steps[step] = label
            await progress(
                {**self.binding(), "event": "codex_milestone", "step": step, "milestone": label}
            )

    def final(self, answer):
        if (
            not self.completed
            or self.failed
            or not self.last
            or self.last[1].rstrip("\n") != answer.rstrip("\n")
        ):
            raise UncertainExecution("agent_unconfirmed", "No matching Codex final answer")
        return {
            **self.binding(),
            "reply_source": "managed_codex_exec",
            "final_item_id": self.last[0],
            "completion_scope": "local_agent_turn",
        }
