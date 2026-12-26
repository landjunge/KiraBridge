"""The explicit ChatGPT paste path must retain KirOS REPL wrap evidence."""

import json
import shutil
import subprocess

import pytest
from test_explicit_cli_edit import configure, send
from test_session_return import key_visible, literal_visible, visible  # noqa: F401

from kirabridge.bridge_core.models import UncertainExecution
from kirabridge.cli_adapters._legacy_readiness import composer_field
from kirabridge.cli_adapters.rendering import native_paste_source
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

READY = "KirOS\nkiros> "
TEXT = "Bitte diesen " + "Auftrag bestätigen"
WRAPPED = READY + TEXT[:13] + "\n" + TEXT[13:]


def test_wrapped_prompt_native_echo_and_buffer_guard():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    source = native_paste_source("kiros", READY, TEXT)
    guard = TerminalAppTransport.native_screen_guard(WRAPPED)
    program = (
        "const [before,after,text]="
        + json.dumps([READY, WRAPPED, TEXT])
        + ";"
        + source
        + "function accepts(frame){const tab={history:()=>frame};try{"
        + guard
        + "return true;}catch(e){return false;}}"
        + "console.log(JSON.stringify([observedPaste(before,after,20),"
        "observedPaste(before,after,40),observedPaste(before,after.slice(0,-1),20),"
        "observedPaste(before,after+' Approval required',20),"
        "observedPaste(before,'other '+text,20),accepts(after),accepts(after+'!')]));"
    )
    result = subprocess.run([node, "-"], input=program, text=True, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [True, False, False, False, False, True, False]
    assert composer_field("kiros", WRAPPED) is None


@pytest.mark.parametrize("suffix", ["", "!", "\n⋯ KirOS arbeitet (Strg+C bricht ab)"])
async def test_exact_wrapped_paste_only_once(key_visible, monkeypatch, suffix):  # noqa: F811
    bridge, transport, row, _ = key_visible
    configure(bridge, row, "kiros")
    transport["text"] = READY
    calls = []

    async def insert(pane, text, **guards):
        assert guards["identity_guard"][901].endswith("/bin/kiros")
        assert guards["composer_only"] == "kiros"
        calls.append(text)
        transport["text"] = WRAPPED + suffix

    async def enter(pane, **guards):
        assert guards["identity_guard"][901].endswith("/bin/kiros")
        assert guards["expected_screen"] == WRAPPED
        assert not guards.get("composer_only")
        calls.append("Return")

    monkeypatch.setattr(bridge.sessions.terminal_app, "insert", insert)
    monkeypatch.setattr(bridge.sessions.terminal_app, "press_return", enter)
    args = dict(pane_id=row["pane_id"], expected_pid=900, expected_agent_pid=901, text=TEXT)
    if suffix:
        with pytest.raises(UncertainExecution):
            await send(bridge, args)
        assert calls == [TEXT]
    else:
        result = await send(bridge, args)
        assert result["submitted"] and result["insertion_verified"]
        assert calls == [TEXT, "Return"]


def test_old_tui_dialog_before_repl_is_frozen_but_not_active():
    before = "│ (Use Enter to select) │\nhost % kiros\nkiros> "
    guard = TerminalAppTransport.native_screen_guard(before, composer_only="kiros")
    source = (
        "function ok(v){const tab={history:()=>v};try{"
        + guard
        + "return true;}catch(e){return false;}} const v="
        + json.dumps(before)
        + ";if(!ok(v)||ok(v+'draft')||ok(v+'\\nApproval required')||ok('new'+v))process.exit(1);"
    )
    subprocess.run(["node", "-e", source], check=True)
