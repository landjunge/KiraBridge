"""Fresh readback must distinguish exact submitted rows from stale or partial echoes."""

import pytest

from kirabridge.prompt_receipt import (
    _history_entry,
    _kiros_transcript,
    codex_transcript,
    prior_echo_absent,
)


@pytest.mark.parametrize(
    "cli", ["codex", "local", "claude", "kiros", "qwen", "opencode", "gemini", "copilot", "grok"]
)
def test_wrapped_prior_echo_excludes_freshness(cli):
    assert prior_echo_absent(cli, "ready", "abc\ndef")
    assert not prior_echo_absent(cli, "abc    \n  def", "abc\ndef")
    assert not prior_echo_absent(cli, "a\x1b[32mbc\ndef", "abcdef")
    assert not prior_echo_absent(cli, "\x1b[2J", "probe")


@pytest.mark.parametrize("codex,marker", [(True, "› "), (False, "❯ "), (False, "❯ ")])
def test_multiline_exact_history_only(codex, marker):
    text = "Grüße\nSchritt  2"
    rows = [marker + "Grüße", "  Schritt  2", ""]
    assert _history_entry(rows, text, codex=codex)
    for wrong in [
        rows[:1],
        [rows[0], "  Schritt 2", ""],
        [*rows[:2], "  Schritt 3", ""],
        [*rows, marker + "Weitere", ""],
        rows + rows,
    ]:
        assert not _history_entry(wrong, text, codex=codex)
    if codex:
        live = "› Ask Codex to do anything\n\n  GPT-6 high · ~"
        assert codex_transcript("\n".join(rows + [live]), text)
        assert not codex_transcript("\n".join(rows), text)


def test_kiros_working_receipt_binds_latest_prompt_including_wrap():
    work = "⋯ KirOS arbeitet (Strg+C bricht ab)"
    entry = "kiros> Test-\nAuftrag\n" + work
    assert _kiros_transcript(entry, "Test-Auftrag")
    assert _kiros_transcript(entry + "\nErgebnis\nkiros> ", "Test-Auftrag")
    for raw in [
        "kiros> Test-Auftrag",
        "kiros> Test-Auftrag\nkiros> ",
        entry + "\nkiros> andere\n" + work,
        entry + "\n" + entry,
        entry + "\nkiros> Entwurf",
        entry.replace("Auftrag", "Auftrag+"),
    ]:
        assert not _kiros_transcript(raw, "Test-Auftrag")


def test_kiros_wrap_preserves_internal_spaces():
    raw = "kiros> Test \nAuftrag\n⋯ KirOS is working (Ctrl+C cancels)"
    assert not _kiros_transcript(raw, "TestAuftrag")
    assert _kiros_transcript(raw, "Test Auftrag")


async def test_bound_readback_rejects_stale_transcript_and_draft_without_submit(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from kirabridge.prompt_receipt import follow_prompt, selection_digest

    ids = {8: "pid8:start12"}
    args = {"pane_id": "terminal:1:ttys003", "expected_pid": 7}
    binding = SimpleNamespace(agent_pid=8)
    observed = {
        "adapter": "kiros",
        "selection_digest": selection_digest(ids),
        "history_baseline": 1,
        "prior_echo_absent": True,
    }
    receipt = {"insertion_verified": True, "return_observed": True}
    task = {
        "args": dict(args, expected_agent_pid=8, text="Prüf-123"),
        "prompt_delivery": receipt,
        "result": {"prompt_binding": observed},
    }
    view = {"text": "kiros> Prüf-123\n⋯ KirOS arbeitet (Strg+C bricht ab)"}

    async def selected(*args):
        return binding

    @asynccontextmanager
    async def selection(*args):
        yield

    async def identity(pid, detailed):
        return ids[pid]

    async def execute(principal, operation, arguments):
        assert operation == "session.read" and arguments == args
        return view

    bridge = SimpleNamespace(
        task=lambda *_: task,
        security=SimpleNamespace(principal=lambda *_: None),
        sessions=SimpleNamespace(
            handoff_selected=selected,
            explicit_agent_binding=lambda selected: ("kiros", selected),
            agent_selection=selection,
            current_selection=lambda: ("kiros", binding, ids),
            terminal_app=SimpleNamespace(process_identity=identity),
        ),
        terminal_queries=SimpleNamespace(execute=execute),
    )

    async def read():
        result = await follow_prompt(bridge, "chatgpt", "test", args)
        observation = result["prompt_observation"]
        assert not observation["execution_confirmed"] and not observation["automatic_retry"]
        return observation["stage"]

    assert await read() == "matching_transcript_entry"
    for source, key, value in [
        (receipt, "return_observed", False),
        (observed, "prior_echo_absent", False),
        (observed, "history_baseline", None),
        (receipt, "insertion_verified", False),
        (view, "truncated", True),
    ]:
        with monkeypatch.context() as patch:
            patch.setitem(source, key, value)
            assert await read() == "unconfirmed"


def test_provider_refusal_is_distinct_from_a_draft_or_an_answer():
    from kirabridge.prompt_receipt import _provider_refusal

    for target, raw, reason in [
        (
            "qwen",
            "  > exact text  \n  ✕ [API Error: membership required: upgrade your plan]\n",
            "membership_required",
        ),
        (
            "opencode",
            "  ┃\n  ┃  exact text\n  ┃\n\nUpgrade\nFree limit reached     esc\n"
            "You've used today's free messages.\n",
            "free_limit_reached",
        ),
    ]:
        assert _provider_refusal(target, raw, "exact text") == reason
        assert _provider_refusal(target, raw, "exact") is None
        assert _provider_refusal(target, raw + raw, "exact text") is None
        assert _provider_refusal(target, raw.split("text")[0] + "text", "exact text") is None
