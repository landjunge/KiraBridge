import asyncio
import json
import shutil
import subprocess

import pytest

from kirabridge.cli_adapters.claude_clipped import CLIPPED_SOURCE


def test_clipped_composer_needs_head_tail_overlap_and_exact_payload():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    rule = "─" * 24
    mode = "  ⏵⏵ auto mode on · 7 background tasks"
    head = (
        f"{rule}\n❯ First line of\n  a longer prompt\n  with exact text\n─── ↓ 1 more ───\n{mode}"
    )
    tail = f"─── ↑ 1 more ───\n  a longer prompt\n  with exact text\n  final words.\n{rule}\n{mode}"
    payload = "First line of a longer prompt with exact text final words."
    cases = [
        ["candidate", tail, payload],
        [head, tail, payload],
        [head.replace("First", "Wrong"), tail, payload],
        [head, tail.replace("exact text", "other text"), payload],
        [head, tail.replace("↑ 1 more", "↑ 3 more"), payload],
        [head, tail.replace("auto mode", "bypass permissions"), payload],
        [head, tail + "\nApproval required", payload],
        [head + "\n" + tail, tail, payload],
        [head, tail, payload.replace("longer prompt", "longerprompt")],
    ]
    script = (
        CLIPPED_SOURCE
        + "\nconst cases="
        + json.dumps(cases)
        + ";console.log(JSON.stringify(cases.map(c=>c[0]==='candidate'?"
        "clippedTailCandidate(c[1],c[2]):clippedProves(...c))));"
    )
    proc = subprocess.run([node, "-"], input=script, text=True, capture_output=True, timeout=5)
    assert proc.returncode == 0, proc.stderr
    # Soft wrap can remove the boundary space between rows, never inside a row.
    assert json.loads(proc.stdout) == [True, True, False, False, False, False, False, False, False]


@pytest.mark.parametrize("old_head", [False, True])
async def test_native_clipped_return_never_submits_a_historical_head(monkeypatch, old_head):
    from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    rule = "─" * 24
    mode = "  ⏵⏵ auto mode on · 7 background tasks"
    head = (
        f"{rule}\n❯ First line of\n  a longer prompt\n  with exact text\n─── ↓ 1 more ───\n{mode}"
    )
    tail = f"─── ↑ 1 more ───\n  a longer prompt\n  with exact text\n  final words.\n{rule}\n{mode}"
    payload = "First line of a longer prompt with exact text final words."
    transport = object.__new__(TerminalAppTransport)
    monkeypatch.setattr(transport, "native_focus", lambda *_: "function checkFocus(){}\n")
    monkeypatch.setattr(transport, "native_write_inventory", lambda *_: "")
    monkeypatch.setattr(
        transport, "native_identity_guard", lambda *_: "function checkTargetIdentity(){}\n"
    )
    monkeypatch.setattr(transport, "native_keyboard_guard", lambda: "const focused=true;")
    monkeypatch.setattr(transport, "native_input_tail", lambda *_: "screen")

    async def native(source, *, mutation):
        assert mutation
        # Simulate the native navigation script without any desktop calls.
        # If Ctrl-A does not move, an old head already in history is not proof.
        initial = head + "\n" + tail if old_head else tail
        script = (
            "let screen="
            + json.dumps(initial)
            + ";const head="
            + json.dumps(head)
            + ";const tail="
            + json.dumps(initial)
            + ";let keys=[];const delay=()=>{};"
            + "let tick=0;Date.now=()=>{tick+=100;return tick};"
            + "const se={keystroke(k){keys.push(k);if(k==='a'&&!"
            + json.dumps(old_head)
            + ")screen=head;else if(k==='e')screen=tail;},keyCode(k){keys.push(k);}};"
            + "try{"
            + source
            + "}catch(e){keys.push('rejected')}console.log(JSON.stringify(keys));"
        )
        result = await asyncio.to_thread(
            subprocess.run, [node, "-"], input=script, text=True, capture_output=True, timeout=5
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    monkeypatch.setattr(transport, "native", native)
    result = await transport.press_verified_clipped_return(
        "terminal:1:ttys001", payload, identity_guard={42: "identity"}, expected_screen=tail
    )
    assert result == (["a", "e", "rejected"] if old_head else ["a", "e", 36])
