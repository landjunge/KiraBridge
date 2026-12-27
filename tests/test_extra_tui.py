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


def test_gemini_relaunch_requires_one_matching_foreground_pair():
    from kirabridge.platform_adapters.terminal_app import _gemini_launchers

    args = "node --no-warnings=DEP0040 /usr/local/bin/gemini"
    parent = (5, 10, 10, "ttys005", args)
    child = (10, 10, 10, "ttys005", "/usr/local/bin/" + args)
    assert _gemini_launchers({10: parent, 12: child}) == {10}
    for other in (
        (5, *child[1:]),
        (10, 12, 12, *child[3:]),
        (10, 10, 99, *child[3:]),
        (*child[:3], "ttys006", child[-1]),
        (*child[:-1], child[-1] + " --resume"),
    ):
        assert not _gemini_launchers({10: parent, 12: other})
    assert not _gemini_launchers({10: parent, 12: child, 13: child})


@pytest.mark.parametrize(
    "target, screen, reason",
    [
        (
            "gemini",
            "Sign in with Google\nNo authentication method selected.",
            "cli_sign_in_required",
        ),
        ("grok", "Click to copy sign-in URL\nWaiting for approval…", "cli_sign_in_required"),
        ("copilot", "Please use /login to sign in to use Copilot", "cli_sign_in_required"),
        ("gemini", "Do you trust the files in this folder?", "cli_folder_trust_required"),
        ("copilot", "Do you trust the files in this folder?", "cli_folder_trust_required"),
    ],
)
def test_external_decisions_never_offer_input(target, screen, reason):
    state = adapter_for(target).observe(screen, None)
    assert state["reason"] == reason
    assert not state["ready"] and not state["allowed_actions"]
