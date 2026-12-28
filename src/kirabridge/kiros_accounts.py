"""Local account setup for the installed KirOS client. Never handle key material here."""

from kirabridge.bridge_core.config import is_kiros_local, is_vault_reference


def vault_choices(config):
    from kirabridge.agent_manager.openrouter_vault import account_bound

    choices = {}
    policy = config.principals.get("kiros")
    for lane in config.workflow_control.openrouter_workers.values():
        if not policy or lane.profile not in policy.agents:
            continue
        for account, ref in lane.accounts.items():
            if is_vault_reference(ref):
                choices.setdefault(account, set()).add(ref)
    return {
        name: next(iter(refs))
        for name, refs in choices.items()
        if len(refs) == 1 and account_bound(config.workflow_control, name, next(iter(refs)))
    }


def setup(config, source, name):
    from kiros.accounts import AccountError, add

    if not is_kiros_local("kiros:openrouter:" + name):
        return {"status": "invalid"}
    if source == "4allpass":
        reference = vault_choices(config).get(name)
        if not reference:
            return {"status": "unavailable"}
    elif source == "clipboard":
        reference = None
    else:
        return {"status": "invalid"}
    try:
        result = add("openrouter", name, source, reference)
    except AccountError as error:
        return {"status": "exists" if str(error) == "account_exists" else "unavailable"}
    expected = reference or "kiros:openrouter:" + name
    if result.get("credential_ref") != expected or result.get("account") != name:
        return {"status": "unknown"}
    return {"status": "ok"}
