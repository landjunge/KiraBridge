"""Verify an OpenRouter account reference without consulting any credential store.

This is accounting metadata, not vault availability or permission to send. The
protected executor must independently authorize and perform the exact operation.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from kirabridge.agent_manager.tollgate_gate import load_pinned_tollgate
from kirabridge.bridge_core.config import is_kiros_local, is_vault_reference


def account_bound(settings, account_id: str, reference: str) -> bool:
    """Match one active account using the same read-only contract as VAULT_CHAT."""
    if not is_vault_reference(reference) or not isinstance(account_id, str) or not account_id:
        return False
    try:
        package = load_pinned_tollgate(settings)
        from tollgate.accounting import accounts, db

        root = Path(package.__file__).resolve().parent / "accounting"
        if any(Path(module.__file__).resolve().parent != root for module in (accounts, db)):
            return False
        path = db.db_path()
        if path.is_symlink() or not path.is_file():
            return False
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            conn.row_factory = sqlite3.Row
            return accounts.openrouter_vault_reference(conn, account_id) == reference
    except Exception:
        # Missing pins, older ledgers and dependency errors cannot attest a binding.
        # Never pass database paths or provider diagnostics into replies or logs.
        return False


def vault_models(config, lane, account, reference):
    if not is_vault_reference(reference):
        return set()
    return bound_models(config, lane, account, reference)


def bound_models(config, lane, account, reference):
    """Fixed routes with account identity checked independently of transport."""
    from kirabridge.agent_manager.tollgate_gate import require_paid_contract
    from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS, OPENROUTER_PAID_MODELS

    if lane.accounts.get(account) != reference:
        return set()
    try:
        if is_kiros_local(reference):
            from kiros.accounts import local_available

            if reference != "kiros:openrouter:" + account or not local_available(reference):
                return set()
        elif not account_bound(config.workflow_control, account, reference):
            return set()
        profile = config.agents[lane.profile]
        if (
            profile.kind != "openrouter_api"
            or lane.profile not in config.principals["kiros"].agents
        ):
            return set()
        allowed = OPENROUTER_FREE_MODELS
        if profile.openrouter_allow_paid and is_vault_reference(reference):
            try:
                require_paid_contract(config.workflow_control)
            except (ImportError, OSError, ValueError):
                pass
            else:
                allowed = allowed | OPENROUTER_PAID_MODELS
        return {
            model
            for model, route in profile.openrouter_credential_routes.items()
            if model in allowed
            and len(route.sources) == 1
            and route.sources[0].reference == reference
            and not route.sources[0].fallback_on
            and not profile.openrouter_auto_free
            and not profile.openrouter_fallback_models
        }
    except Exception:
        return set()
