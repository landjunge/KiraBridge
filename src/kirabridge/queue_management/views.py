"""Streaming principal-scoped inventory and exact revisions, without delivery effects."""

import hashlib
import json

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.completion_manager import SOURCE_CAPABILITIES, completion_capability
from kirabridge.operations import OPERATIONS
from kirabridge.queue_management.message_archive import MESSAGE_TABLES
from kirabridge.queue_management.schema import SPECS, TERMINAL


def execution_lane(operation):
    spec = OPERATIONS.get(operation)
    return spec.execution_class if spec else "unknown"


def canonical_header(principal, queue_id):
    return bytes.fromhex(digest([principal, queue_id]))


def _queue_columns(family):
    # The target belongs to one assignment, never to the principal's current window.
    columns = "rowid AS queue_cursor,*"
    if family == "team-work":
        columns += (
            ", (SELECT session FROM team_work_targets WHERE work_id=team_work.id)"
            " AS assignee_session"
        )
    return columns


class QueueViews:
    def __init__(self, store, security, tasks, messages, handoffs, teams):
        self.store, self.security, self.tasks = store, security, tasks
        self.messages, self.handoffs, self.teams = messages, handoffs, teams

    def _spec(self, principal, queue_id):
        family, _, target = queue_id.partition("/")
        if family not in SPECS:
            raise BridgeError("not_found", "Queue not found")
        table, key, cap = SPECS[family]
        if cap:
            self.security.principal(principal, cap)
        else:
            policy = self.security.principal(principal)
            if not set(SOURCE_CAPABILITIES.values()).intersection(policy.capabilities):
                raise BridgeError("forbidden", "Completion read permission required")
        return family, target, table, key

    def _hold(self, family, identifier):
        return self.store.db.execute(
            "SELECT actor,created,reason FROM queue_holds WHERE queue_id=? AND item_id=?",
            (family, identifier),
        ).fetchone()

    def _withdrawal(self, family, identifier):
        return self.store.db.execute(
            "SELECT actor,created,reason_sha256 FROM queue_withdrawals "
            "WHERE queue_id=? AND item_id=?",
            (family, identifier),
        ).fetchone()

    def _archive(self, family, identifier):
        if family in MESSAGE_TABLES:
            row = self.store.db.execute(
                "SELECT actor,created,acknowledged,ack_kind,ack_seq,reason_sha256 "
                "FROM message_archives WHERE queue_id=? AND item_id=?",
                (family, identifier),
            ).fetchone()
            return dict(row) if row else None
        return None

    def _access(self, principal, family, row, session):
        if family in {"tasks", "handoffs", "completions"}:
            if row["principal"] != principal and not (
                family == "handoffs" and row["target"] == principal
            ):
                raise BridgeError("not_found", "Entry not found")
        elif family == "messages":
            self.messages._row(principal, row["id"])
        elif family.startswith("team-"):
            self.teams._team(principal, row["team_id"])
            if family == "team-messages" and row["recipient"] == principal:
                from kirabridge.team_manager import session_may_read

                if not session_may_read(dict(row), session):
                    raise BridgeError("not_found", "Entry not found")
        elif family == "voice-buffers":
            if row["sender"] != principal:
                raise BridgeError("not_found", "Entry not found")
        elif family == "session-input":
            self.store.get(row["task_id"], principal)
        if family == "completions":
            self.security.principal(principal, completion_capability(row["source"]))

    def _view(self, principal, family, row):
        identifier = row[SPECS[family][1]]
        if family == "tasks":
            value = self.store.get(identifier, principal)
            state, target = value["state"], value.get("agent") or value["operation"]
        elif family == "messages":
            value = self.messages.get(principal, identifier)
            job = value["processing"] or {}
            state = job.get("state") or ("acknowledged" if row["acknowledged"] else "queued")
            target = row["recipient"]
        elif family == "handoffs":
            value = self.handoffs.status(
                principal, identifier
            )  # Observation only, no reconciliation.
            state, target = row["state"], row["target"]
        else:
            value = dict(row)
            # Whitelist data; receipts/approval tokens are not queue-control capabilities.
            for field in ("receipt", "idem", "request_hash"):
                value.pop(field, None)
            # team_work.result is native text, including empty/JSON-looking text.
            # Only storage columns explicitly encoded as JSON may be decoded here.
            for field in ("request", "payload", "evidence"):
                if field in value and isinstance(value[field], str):
                    value[field] = json.loads(value[field])
            if family == "session-input":
                value["task"] = self.store.get(identifier, principal)
            state = row.get("state") or ("acknowledged" if row.get("acknowledged") else "queued")
            if family == "team-work":
                from kirabridge.team_manager.work_reporter import public_target

                public_target(value)
                state = value["state"]
                # Preserve the stored revision input for unaddressed work.
                row.pop("assignee_session", None)
            target = row.get("recipient") or row.get("assignee") or row.get("target") or principal
        hold = self._hold(family, identifier)
        withdrawal = self._withdrawal(family, identifier)
        archive = self._archive(family, identifier)
        active = (
            not archive and not hold and not withdrawal and state not in TERMINAL | {"acknowledged"}
        )
        mail_status = {}
        if family in MESSAGE_TABLES:
            source = "team" if family == "team-messages" else "direct"
            active = (
                active
                and (source, identifier, row["sender"], row["recipient"])
                in self.messages.in_flight()
            )
            mail_status = {
                "awaiting_ack": row["acknowledged"] is None,
                "counts_toward_pending": (
                    row["acknowledged"] is None and not hold if source == "team" else bool(active)
                ),
                "archive": archive,
            }
        if family == "voice-buffers" or (
            family == "handoffs" and state in {"unknown", "sent", "confirmed", "return_sent"}
        ):
            active = False
        version = digest(
            {
                "family": family,
                "row": dict(row),
                "hold": dict(hold) if hold else None,
                "withdrawal": dict(withdrawal) if withdrawal else None,
                "detail": value,
                **({"archive": archive} if archive else {}),
            }
        )
        return {
            "id": identifier,
            "cursor": row["queue_cursor"],
            "target": target,
            "created": row.get("created"),
            "state": state,
            "execution_state": state,
            "delivery_active": bool(active),
            "hold": dict(hold) if hold else None,
            "withdrawal": dict(withdrawal) if withdrawal else None,
            "revision": version,
            "detail": value,
            "stop_confirmed": False,
            "history_preserved": True,
            **mail_status,
        }

    def entries(self, principal, queue_id, after=0, limit=50, active_only=True, *, session=None):
        if after < 0 or not 1 <= limit <= 100:
            raise BridgeError("invalid_cursor", "Use cursor >=0 and limit 1..100")
        family, target, table, _ = self._spec(principal, queue_id)
        result, cursor, exhausted, position = [], after, False, 0
        # Stream rows with bounded page memory; positions are ranked within this authorized view.
        for row in self.store.db.execute(
            f"SELECT {_queue_columns(family)} FROM {table} ORDER BY rowid",
        ):
            if row["queue_cursor"] > after:
                cursor = row["queue_cursor"]
            row = dict(row)
            # Finished tasks do not affect an active queue. Skip them before
            # loading the stored result, which is the expensive part of a catalog.
            if (
                active_only
                and family == "tasks"
                and row.get("state") in TERMINAL | {"acknowledged"}
            ):
                continue
            try:
                self._access(principal, family, row, session)
            except BridgeError:
                continue
            if family == "tasks" and target:
                lane = execution_lane(row["operation"])
                if lane != target:
                    continue
            elif family == "team-work":
                if target and target != row["assignee"]:
                    continue
            elif target and target != (row.get("recipient") or row.get("target")):
                continue
            entry = self._view(principal, family, row)
            if not active_only or entry["delivery_active"]:
                position += 1
                if row["queue_cursor"] <= after:
                    continue
                entry["position"] = position
                entry.pop("detail")  # Full content uses the revision-bound paginated entry tool.
                entry["content_tool"] = "queue_entry"
                result.append(entry)
                if len(result) == limit:
                    break
        else:
            exhausted = (
                len(
                    self.store.db.execute(
                        f"SELECT 1 FROM {table} WHERE rowid>? LIMIT 1", (cursor,)
                    ).fetchall()
                )
                == 0
            )
        return {
            "queue_id": queue_id,
            "entries": result,
            "next_cursor": cursor,
            "has_more": not exhausted,
            "scope": "authorized identity only; immutable history retained",
        }

    def read_entry(
        self,
        principal,
        queue_id,
        identifier,
        offset=0,
        max_chars=16384,
        expected_revision=None,
        *,
        session=None,
    ):
        if offset < 0 or not 1 <= max_chars <= 16384:
            raise BridgeError("invalid_cursor", "Use content offset >=0 and max_chars 1..16384")
        entry = self.get(principal, queue_id, identifier, session=session)
        if expected_revision is not None and expected_revision != entry["revision"]:
            raise BridgeError("queue_changed", "Entry changed during content paging")
        from kirabridge.bridge_core.models import canonical

        content = canonical(entry.pop("detail"))
        if offset > len(content):
            raise BridgeError("invalid_cursor", "Content offset exceeds entry length")
        next_offset = min(len(content), offset + max_chars)
        return {
            **entry,
            "detail_json_chunk": content[offset:next_offset],
            "content_offset": offset,
            "next_content_offset": next_offset,
            "content_total_chars": len(content),
            "has_more_content": next_offset < len(content),
            "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
        }

    def _all(self, principal, queue_id, active_only):
        result, cursor = [], 0
        while True:
            page = self.entries(principal, queue_id, cursor, 100, active_only)
            result.extend(page["entries"])
            if len(result) > 10000:
                raise BridgeError(
                    "queue_batch_limit", "Use individual/page control above 10000 entries"
                )
            if not page["has_more"]:
                return result
            cursor = page["next_cursor"]

    def snapshot(self, principal, queue_id, *, exclude_id=None):
        checksum = hashlib.sha256(canonical_header(principal, queue_id))
        count, cursor = 0, 0
        while True:
            page = self.entries(principal, queue_id, cursor, 100, True)
            for row in page["entries"]:
                if row["id"] == exclude_id:
                    continue
                checksum.update(bytes.fromhex(digest([row["id"], row["revision"]])))
                count += 1
            if not page["has_more"]:
                return {"queue_id": queue_id, "count": count, "revision": checksum.hexdigest()}
            cursor = page["next_cursor"]

    def _catalog_family(self, principal, family, table):
        """Hash active entries once, in the same row order as snapshot() for every target."""
        checksums, counts = {}, {}

        def include(target):
            if target not in checksums:
                queue_id = family + ("/" + target if target else "")
                checksums[target] = hashlib.sha256(canonical_header(principal, queue_id))
                counts[target] = 0

        include("")
        where, parameters = "", ()
        if family == "tasks":
            for lane in ("read", "normal", "stop", "unknown"):
                include(lane)
            # Do not transfer potentially large completed task results into Python.
            inactive = (*TERMINAL, "acknowledged")
            where = " WHERE principal=? AND state NOT IN (" + ",".join("?" * len(inactive)) + ")"
            parameters = (principal, *inactive)
        elif family == "completions":
            where, parameters = " WHERE principal=?", (principal,)

        for record in self.store.db.execute(
            f"SELECT {_queue_columns(family)} FROM {table}{where} ORDER BY rowid", parameters
        ):
            row = dict(record)
            try:
                self._access(principal, family, row, None)
            except BridgeError:
                continue
            target = ""
            if family == "tasks":
                target = execution_lane(row["operation"])
            elif family == "team-work":
                target = row["assignee"]
                include(target)
            elif family in {"messages", "handoffs", "completions"}:
                target = row.get("recipient") or row["target"]
                include(target)  # Keep historical authorized targets even when empty.
            if family == "completions" and row["acknowledged"]:
                continue
            entry = self._view(principal, family, row)
            if not entry["delivery_active"]:
                continue
            part = bytes.fromhex(digest([entry["id"], entry["revision"]]))
            for key in ("", target) if target and target in checksums else ("",):
                checksums[key].update(part)
                counts[key] += 1
        return [
            {
                "queue_id": family + ("/" + target if target else ""),
                "count": counts[target],
                "revision": checksums[target].hexdigest(),
                "family": family,
            }
            for target in sorted(checksums)
        ]

    def catalog(self, principal):
        result = []
        for family in SPECS:
            try:
                _, _, table, _ = self._spec(principal, family)
            except BridgeError as exc:
                if exc.code in {"forbidden", "not_found"}:
                    continue
                raise
            result.extend(self._catalog_family(principal, family, table))
        return {
            "queues": result,
            "scope": "this KiraBridge store and authorized identities",
            "external_queues": (
                "Remote provider queues are outside this store; "
                "use event_queue_entries for the authenticated webhook adapter"
            ),
        }

    def get(self, principal, queue_id, identifier, *, session=None):
        family, _, table, key = self._spec(principal, queue_id)
        row = self.store.db.execute(
            f"SELECT {_queue_columns(family)} FROM {table} WHERE {key}=?", (identifier,)
        ).fetchone()
        if row is None:
            raise BridgeError("not_found", "Queue entry not found")
        self._access(principal, family, row, session)
        # Verify selected subqueue as well as ownership.
        view = self._view(principal, family, dict(row))
        _, _, target = queue_id.partition("/")
        if (
            target
            and (execution_lane(row["operation"]) if family == "tasks" else view["target"])
            != target
        ):
            raise BridgeError("not_found", "Entry is outside selected queue")
        return view
