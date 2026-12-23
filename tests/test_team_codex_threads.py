"""Historical Codex thread evidence using only synthetic team rows and in-process MCP."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from jsonschema import validate
from test_team_coordinator_roles import TEAM, record, setup_team, status
from test_team_manager import core, work
from test_team_manager import domain as domain_fixture

from kirabridge.bridge_core.config import CodexReturnBinding, NativeCodexBinding
from kirabridge.mcp_gateway.server import create_server
from kirabridge.session_identity import issue
from kirabridge.team_manager import TeamManager
from kirabridge.team_manager.models import TeamSessionClear

domain = domain_fixture
THREAD = "11111111-1111-7111-8111-111111111111"
PROVIDER = "22222222-2222-7222-8222-222222222222"


async def test_distinct_codex_identities_survive_completion_without_live_lookup(
    domain, tmp_path, monkeypatch
):
    setup_team(domain, coordinator="grok")
    cli, _ = issue(domain.store, "codex", "codex")
    routes = domain.config.visible_handoffs
    routes.native_codex = NativeCodexBinding(
        session_id=PROVIDER,
        thread_id=THREAD,
        source="cli",
        codex_home=str(tmp_path),
        host_executable=str(tmp_path / "codex"),
    )
    routes.codex_return = CodexReturnBinding(host_session=cli, thread_id=THREAD)
    domain.config.team.workers["codex"].execution_scope = "existing_native_codex_root"
    item = domain.delegate("local", work(team_id=TEAM, title="SECRET title", body="SECRET body"))
    claimed = domain.claim(item["id"])
    observed = core(
        domain,
        claimed,
        evidence={
            "adapter": "codex",
            "session_id": PROVIDER,
            "thread_id": THREAD,
            "model": "SECRET model",
            "raw": "SECRET raw",
        },
    )
    domain.bind_task(item["id"], observed)
    domain.finish(item["id"], "SECRET result", {"session_id": PROVIDER})
    db = domain.store.db
    db.execute("UPDATE team_session_observations SET observed_at=123.25")
    routes.native_codex = routes.codex_return = None
    monkeypatch.setattr(domain.bridge, "teams", domain)
    server = create_server(domain.bridge, principal="local")
    changes = db.total_changes
    expected = [
        dict(
            principal="codex",
            source="native",
            cli_session_id=cli,
            provider_session_id=PROVIDER,
            thread_id=THREAD,
            generation=0,
            observed_at=123.25,
            work_id=item["id"],
            live_state="unknown",
        )
    ]
    for name in ("team_coordinator_status", "coordinator_status"):
        snapshot = await server._tool_manager.get_tool(name).fn(TEAM, None)
        schema = Path(__file__).resolve().parents[1] / "docs/contracts/codex-threads.v1.schema.json"
        validate(snapshot["codex_threads"], json.loads(schema.read_text()))
        assert snapshot["codex_threads"] == expected
        assert snapshot["codex_threads_truncated"] is False
        assert "SECRET" not in json.dumps(snapshot["codex_threads"])
    assert status(domain, "grok")["codex_threads"] == expected
    assert "codex_threads" not in status(domain, "codex")
    assert "codex_threads_truncated" not in status(domain, "codex")
    assert db.total_changes == changes


def test_cli_threads_are_team_scoped_latest_per_generation(domain):
    setup_team(domain, coordinator="grok")
    record(domain, "grok", session="foreign-agent")
    record(domain, "codex", session="other-team", team_id="test-team")
    record(domain, "codex", session=THREAD, key="one")
    last = record(domain, "codex", session=THREAD, key="two")
    domain.clear_session(
        "local", TeamSessionClear(team_id=TEAM, member="codex", idempotency_key="clear")
    )
    fresh = record(domain, "codex", session=THREAD, key="three")
    rows = status(domain)["codex_threads"]
    assert [(r["work_id"], r["generation"]) for r in rows] == [(fresh, 1), (last, 0)]
    for row in rows:
        assert row["source"] == "cli"
        assert row["provider_session_id"] == row["thread_id"] == THREAD
        assert row["cli_session_id"] is None
        assert row["live_state"] == "unknown"


def test_legacy_observation_does_not_invent_native_thread_or_time(domain):
    setup_team(domain, coordinator="grok")
    work_id = record(domain, "codex", session=PROVIDER)
    db = domain.store.db
    db.execute(
        "UPDATE team_events SET metadata=json_set(metadata,'$.session_scope',"
        "'existing_native_codex_root') WHERE kind='team.work_dispatching'"
    )
    db.execute("UPDATE team_work SET session_generation=NULL WHERE id=?", (work_id,))
    db.execute("UPDATE team_session_observations SET observed_at=0")
    db.execute("DROP TABLE team_codex_threads")
    reopened = TeamManager(domain.bridge)
    (row,) = status(reopened)["codex_threads"]
    assert row["source"] == "native" and row["provider_session_id"] == PROVIDER
    assert (
        row["thread_id"] is row["cli_session_id"] is row["generation"] is row["observed_at"] is None
    )
    db.execute("DELETE FROM team_events WHERE kind='team.work_dispatching'")
    (row,) = status(reopened)["codex_threads"]
    assert row["source"] == "unknown" and row["thread_id"] is None


def test_codex_threads_bounded_by_observation_time(domain):
    setup_team(domain, coordinator="grok")
    db = domain.store.db
    for i in range(21):
        item = record(domain, "codex", session=f"thread-{i}", state="running")
        db.execute(
            "UPDATE team_session_observations SET observed_at=? WHERE work_id=?", (100 - i, item)
        )
    snapshot = status(domain)
    assert snapshot["codex_threads_truncated"] is True
    assert [r["thread_id"] for r in snapshot["codex_threads"]] == [f"thread-{i}" for i in range(20)]


def test_codex_thread_never_borrowed_from_another_session(domain):
    setup_team(domain, coordinator="grok")
    item = record(domain, "codex", session=PROVIDER)
    domain.store.db.execute(
        "UPDATE team_work SET evidence=? WHERE id=?",
        (json.dumps({"native_evidence": {"session_id": "other", "thread_id": THREAD}}), item),
    )
    (row,) = status(domain)["codex_threads"]
    assert row["provider_session_id"] == PROVIDER
    assert row["thread_id"] is None


# Identical positional upsert in ac9f33c8 and 13b6c58a. Keep this independent
# of the current writer and runnable in a shallow checkout.
OLD_OBSERVATION = (
    "INSERT INTO team_session_observations VALUES(?,?,?,?,?,?,?,?) "
    "ON CONFLICT(work_id) DO UPDATE SET "
    "model=CASE WHEN excluded.model_source='provider_reported' THEN excluded.model "
    "ELSE COALESCE(model,excluded.model) END,"
    "model_source=CASE WHEN excluded.model_source='provider_reported' "
    "THEN excluded.model_source ELSE COALESCE(model_source,excluded.model_source) END,"
    "observed_at=excluded.observed_at WHERE session_id=excluded.session_id"
)


@pytest.mark.parametrize("view3_preview", [False, True])
def test_original_insert_after_upgrade_and_rollback(domain, monkeypatch, view3_preview):
    setup_team(domain, coordinator="grok")
    first = record(domain, "codex", session=PROVIDER)
    second = domain.delegate("local", work(team_id=TEAM, idempotency_key="second"))["id"]
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        domain.store.db.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DROP TABLE team_codex_threads")
        if view3_preview:
            db.execute("ALTER TABLE team_session_observations ADD COLUMN thread_id TEXT")
            db.execute("UPDATE team_session_observations SET thread_id=?", (THREAD,))
        with monkeypatch.context() as patch:
            patch.setattr(domain.store, "db", db)
            TeamManager(domain.bridge)
            assert len(db.execute("PRAGMA table_info(team_session_observations)").fetchall()) == 8
            for key, session in ((first, PROVIDER), (second, "other-session")):
                db.execute(
                    OLD_OBSERVATION,
                    (key, TEAM, "codex", session, "codex", "m", "provider_reported", 123.5),
                )
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM team_session_observations WHERE observed_at=123.5"
                ).fetchone()[0]
                == 2
            )
            TeamManager(domain.bridge)
            pairs = dict(db.execute("SELECT work_id,thread_id FROM team_codex_threads"))
            assert pairs == ({first: THREAD} if view3_preview else {})
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_rejected_observation_cannot_replace_side_table_thread(domain):
    setup_team(domain, coordinator="grok")
    item = record(domain, "codex", session=PROVIDER)
    worker = domain.config.team.workers["codex"]
    with domain.store.transaction() as db:
        for provider, thread in ((PROVIDER, THREAD), ("other", "wrong"), (PROVIDER, None)):
            domain.coordinator_roles.record_observation(
                domain._work(item), worker, {"session_id": provider, "thread_id": thread}
            )
        assert dict(db.execute("SELECT work_id,thread_id FROM team_codex_threads")) == {
            item: THREAD
        }
