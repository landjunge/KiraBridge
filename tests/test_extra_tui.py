"""Adapter and generated JXA tests. No interactive processes or model calls."""

import json
import shutil
import subprocess

import pytest

from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters._legacy_readiness import composer_field
from kirabridge.cli_adapters.rendering import native_composer_guard, native_paste_source

_RULE = "─" * 100
_GEMINI = "  Type your message or @path/to/file"
_COPILOT = " Type @ to mention files, # for issues/PRs, / for commands, or ? for shortcuts"


@pytest.fixture(params=["gemini", "gemini-bordered", "copilot"])
def renderer(request):
    if request.param == "copilot":
        return (
            "copilot",
            lambda v=_COPILOT: f"{_RULE}\n❯ {v}\n{_RULE}\n shift+tab switch mode · ctrl+q enqueue",
        )
    prefix = " > {}" if request.param == "gemini" else f"{_RULE}\n│ > {{}} │\n{_RULE}"
    return "gemini", lambda v=_GEMINI: prefix.format(v) + "\n ~/work no sandbox gemini-2.5-pro"


def test_extra_tui_prompt(renderer):
    target, render = renderer
    adapter = adapter_for(target)
    empty = "Warning: API unavailable\n" + render() + "\nError: previous response"
    working = "⠋ Thinking (esc to cancel)\n" + render()
    assert adapter.observe(empty, None)["ready"]
    assert adapter.observe(working, None)["work_state"] == "working"
    assert adapter.insertion_observed(render("hello"), "hello", working)
    assert not adapter.insertion_observed(render("hello"), "hello", render("draft"))
    assert not adapter.return_readiness(empty, None)["ready"]
    assert adapter.return_readiness(render("draft"), None)["ready"]
    for raw in (
        "Approval required\n" + empty,
        empty + "\nEnter to confirm",
        empty + "\n$ ",
        empty + "\n> ",
        render("partial\nmore"),
        "\033[2J" + empty,
        render().replace("> ", "! ").replace("❯", "!"),
    ):
        assert composer_field(target, raw) is None
    for value in ("/model", "!ls", "abc\r", "line\nline"):
        assert not adapter.allows_text(value, True)


def test_extra_tui_native_field(renderer):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    target, render = renderer
    draft = render("draft")
    edited = "Status: next\n" + render("drNEWaft") + "\nError: API"
    guard = native_composer_guard(target, draft, "frame")
    echo = native_paste_source(target, draft, "NEW")
    program = (
        "const [draft,edited]="
        + json.dumps([draft, edited])
        + ";function check(frame){try{"
        + guard
        + "return true;}catch(e){return false;}}"
        + echo
        + r"""
        console.log(JSON.stringify([
          check('Warning: old\n'+draft+'\n⚠ new'),
          check(draft+'\nEnter to confirm'), check(edited),
          observedPaste(draft,edited,100),
          observedPaste(draft,'NEW\n'+draft,100),
          observedPaste(draft,edited+'\nApproval required',100)
        ]));
        """
    )
    assert json.loads(subprocess.check_output([node, "-e", program], timeout=5)) == [
        True,
        False,
        False,
        True,
        False,
        False,
    ]
