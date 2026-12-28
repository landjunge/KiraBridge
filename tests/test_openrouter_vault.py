"""Public synthetic references only. Never open a live vault or a user ledger."""

import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from kirabridge.agent_manager import openrouter_vault as vault
from kirabridge.bridge_core.config import AgentConfig, OpenRouterWorkerBudget
from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL

REF = "4allpass:" + "ab" * 32
ENV = "env:OPENROUTER_API_KEY_OLD"


def lane(accounts):
    return OpenRouterWorkerBudget(
        workspace_id=uuid4(),
        profile="worker",
        project_id="p",
        workflow_id="w",
        consumer_id="consumer",
        accounts=accounts,
    )


def profile(*sources, **options):
    options.setdefault("openrouter_fallback_models", [])
    return AgentConfig(
        kind="openrouter_api",
        model=OPENROUTER_DEFAULT_MODEL,
        openrouter_credential_routes={OPENROUTER_DEFAULT_MODEL: {"sources": list(sources)}},
        **options,
    )


def test_reference_round_trip_preserves_existing_named_environment_lanes():
    config = lane({"approved": REF, "legacy": ENV})
    assert config.model_dump()["accounts"] == {"approved": REF, "legacy": ENV}
    route = profile({"reference": REF}).model_dump()["openrouter_credential_routes"]
    assert route[OPENROUTER_DEFAULT_MODEL]["sources"] == [{"reference": REF, "fallback_on": []}]
    assert vault.is_vault_reference(REF)
    assert not vault.is_vault_reference(ENV)
    with pytest.raises(ValidationError):
        lane({"one": REF, "two": REF})


@pytest.mark.parametrize(
    "ref",
    [
        "4allpass:openrouter",
        "4allpass:OPENROUTER_API_KEY",
        REF[:-1],
        REF + "0",
        REF + "\n",
        REF.upper().replace("ALLPASS", "allpass"),
    ],
)
def test_alias_or_malformed_reference_never_designates_a_vault_account(ref, monkeypatch):
    monkeypatch.setattr(vault, "load_pinned_tollgate", lambda _: pytest.fail("unexpected read"))
    assert not vault.account_bound(None, "approved", ref)
    with pytest.raises(ValidationError):
        lane({"a": ref})
    with pytest.raises(ValidationError):
        profile({"reference": ref})


def test_vault_route_cannot_change_store_or_model():
    for sources, options in [
        ([{"reference": REF}, {"reference": ENV}], {}),
        ([{"reference": ENV}, {"reference": REF}], {}),
        ([{"reference": REF, "fallback_on": ["unavailable"]}], {}),
        ([{"reference": REF}], {"openrouter_auto_free": True}),
        ([{"reference": REF}], {"openrouter_fallback_models": [OPENROUTER_DEFAULT_MODEL]}),
    ]:
        with pytest.raises(ValidationError):
            profile(*sources, **options)


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    path = tmp_path / "synthetic.db"
    package = SimpleNamespace(__file__=str(tmp_path / "__init__.py"))
    root = tmp_path / "accounting"
    db = SimpleNamespace(__file__=str(root / "db.py"), db_path=lambda: path)

    def lookup(conn, account):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM bindings")
        row = conn.execute("SELECT reference FROM bindings WHERE id=?", (account,)).fetchone()
        return row["reference"] if row else None

    accounts = SimpleNamespace(
        __file__=str(root / "accounts.py"), openrouter_vault_reference=lookup
    )
    monkeypatch.setattr(vault, "load_pinned_tollgate", lambda _: package)
    monkeypatch.setitem(
        sys.modules, "tollgate.accounting", SimpleNamespace(accounts=accounts, db=db)
    )
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE bindings(id TEXT,reference TEXT)")
        conn.execute("INSERT INTO bindings VALUES(?,?)", ("approved", REF))
        conn.commit()
    return path, accounts


def test_binding_is_exact_read_only_and_rechecked(ledger):
    path, _ = ledger
    assert vault.account_bound(None, "approved", REF)
    assert not vault.account_bound(None, "other", REF)
    assert not vault.account_bound(None, "approved", "4allpass:" + "00" * 32)
    path.unlink()
    assert not vault.account_bound(None, "approved", REF)
    assert not path.exists()


def test_untrusted_or_missing_ledger_does_not_confirm_binding(ledger, monkeypatch):
    path, accounts = ledger
    accounts.__file__ = str(path.parent / "unrelated" / "accounts.py")
    assert not vault.account_bound(None, "approved", REF)

    def reject(settings):
        raise ValueError("unapproved package")

    monkeypatch.setattr(vault, "load_pinned_tollgate", reject)
    assert not vault.account_bound(None, "approved", REF)
