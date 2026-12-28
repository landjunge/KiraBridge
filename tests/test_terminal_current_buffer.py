"""Executable native-reader/guard regressions; never access a host Terminal."""

import asyncio
import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.platform_adapters.shell_prompt import empty_shell_prompt
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport


@pytest.fixture
def javascript():
    node = shutil.which("node")
    if not node:
        pytest.skip("JavaScript runtime unavailable")

    def run(source):
        result = subprocess.run(
            [node, "-e", source], capture_output=True, text=True, check=True, timeout=5
        )
        return json.loads(result.stdout)

    return run


@pytest.mark.parametrize(
    "history,viewport,expected_empty",
    [
        pytest.param(
            "installed\nKiraBridge visible % ",
            "old installation output without current prompt",
            True,
            id="scrolled-old-viewport-does-not-hide-current-empty-prompt",
        ),
        pytest.param(
            "installed\nKiraBridge visible % do not overwrite",
            "KiraBridge visible % ",
            False,
            id="old-empty-viewport-does-not-hide-real-current-input",
        ),
    ],
)
async def test_reader_uses_exact_selected_tabs_current_buffer(
    javascript, monkeypatch, history, viewport, expected_empty
):
    transport = TerminalAppTransport(asyncio.Lock())

    async def native(source, **kwargs):
        # Execute the actual target selection and reader against several views.
        # Reading any viewport is a failure; it is never a fallback input source.
        return javascript(
            "const makeTab=(tty,history)=>({tty:()=>tty,history:()=>history,"
            "contents:()=>{throw Error('Viewport is not an input observation');}});"
            "const foreign=makeTab('/dev/ttys001','foreign pending input');"
            "const selected=makeTab('/dev/ttys004',"
            + json.dumps(history)
            + ");const other=makeTab('/dev/ttys003','other tab pending input');"
            "const views=[{id:()=>99,tabs:()=>[foreign]},"
            "{id:()=>123,tabs:()=>[other,selected]}];"
            "const windows=()=>views;windows.byId=id=>views.find(v=>v.id()===id);"
            "function Application(){return {running:()=>true,windows};}"
            "process.stdout.write(eval(" + json.dumps(source) + "));"
        )

    monkeypatch.setattr(transport, "native", native)
    observed = await transport.read("terminal:123:ttys004")
    assert observed == history
    assert observed != viewport
    assert empty_shell_prompt(observed) is expected_empty


@pytest.mark.parametrize(
    "observed,expected,blocked",
    [
        ("KiraBridge visible % ", "KiraBridge visible % ", False),
        ("KiraBridge visible % user input", "KiraBridge visible % ", True),
        ("KiraBridge visible % ", "KiraBridge visible % user input", True),
        ("new activity\n› ", "old activity\n› ", True),
    ],
)
def test_native_guard_freezes_current_input_not_viewport(javascript, observed, expected, blocked):
    guard = TerminalAppTransport.native_screen_guard(expected)
    value = javascript(
        "let inputCalls=0,viewportReads=0;const tab={history:()=>"
        + json.dumps(observed)
        + ",contents:()=>{viewportReads++;return 'unrelated viewport';}};"
        "let blocked=false;try {" + guard + ";inputCalls++;}catch(error){blocked=true;}"
        "process.stdout.write(JSON.stringify({blocked,inputCalls,viewportReads}));"
    )
    assert value == {"blocked": blocked, "inputCalls": 0 if blocked else 1, "viewportReads": 0}


def test_missing_current_buffer_never_falls_back_to_empty_viewport(javascript):
    expression = TerminalAppTransport.native_input_tail(65536)
    value = javascript(
        "let viewportReads=0;const tab={history:()=>{throw Error('unavailable');},"
        "contents:()=>{viewportReads++;return 'KiraBridge visible % ';}};"
        "let refused=false;try {" + expression + ";}catch(error){refused=true;}"
        "process.stdout.write(JSON.stringify({refused,viewportReads}));"
    )
    assert value == {"refused": True, "viewportReads": 0}


def test_native_read_tail_bounds_complete_unicode_points(javascript):
    text = "old output\n" + "🧠" * 70000 + "\nKiraBridge visible % "
    observed = javascript(
        "const tab={history:()=> 'old output\\n'+'🧠'.repeat(70000)"
        "+'\\nKiraBridge visible % '};process.stdout.write(JSON.stringify("
        + TerminalAppTransport.native_input_tail(65536)
        + "));"
    )
    assert observed == text[-65536:]


@pytest.mark.parametrize("operation", ["paste", "return"])
@pytest.mark.parametrize(
    "change",
    [
        "stable",
        "slow-echo",
        "switch",
        "reorder",
        "search",
        "duplicate",
        "ended",
        "sheet",
        "field-switch",
        "background",
        "ax-error",
    ],
)
async def test_last_buffer_read_cannot_redirect_native_input(javascript, operation, change):
    @asynccontextmanager
    async def clipboard(_):
        yield SimpleNamespace(generation=7)

    transport = TerminalAppTransport(asyncio.Lock(), clipboard_owner=clipboard)
    transport.focus_and_prove_existing_target = AsyncMock(
        return_value={
            "terminal_window_id": 123,
            "tty": "/dev/ttys004",
            "bounds": {"x": 1, "y": 2, "width": 800, "height": 600},
        }
    )
    transport.native = AsyncMock()
    pane = "terminal:123:ttys004"
    if operation == "paste":
        await transport.insert(pane, "literal", require_physical_visibility=True)
    else:
        await transport.press_return(pane, expected_screen="prompt ")
    source = transport.native.await_args.args[0]
    observed = javascript(
        "const change=" + json.dumps(change) + ";"
        """
        const target='/dev/ttys004', other='/dev/ttys005';
        let selected=target, referenced=target, sent=0, error=null;
        const view={tty:()=>referenced,numberOfColumns:()=>80,history:()=>{
          if(change==='switch')selected=other;
          if(change==='reorder')referenced=other;
          return sent && (change!=='slow-echo'||Date.now()>6000)?'prompt literal':'prompt ';
        }};
        const win={id:()=>123,tabs:()=>[{tty:()=>other},view],
          bounds:()=>({x:1,y:2,width:800,height:600}),selectedTab:()=>({tty:()=>selected})};
        const sibling={id:()=>456,tabs:()=>[{tty:()=>target,
          busy:()=>change==='duplicate',contents:()=>'[Process completed]'}]};
        const windows=()=>['duplicate','ended'].includes(change)?[win,sibling]:[win];
        windows.byId=()=>win;
        const paste={name:()=>'Paste',enabled:()=>true,actions:{
          name:()=>['AXPress'],byName:()=>({perform:()=>sent++})}};
        const menu={menuItems:()=>({6:paste}),actions:{byName:()=>({perform:()=>{}})}};
        const edit={click:()=>{},menus:()=>[menu]};
        const owner={frontmost:()=>true,attributes:{byName:()=>({value:()=>({
          role:()=>change==='search'?'AXTextField':'AXTextArea'})})},menuBars:()=>[{menuBarItems:()=>({3:edit})}]};
        const Application=name=>name==='System Events'
          ?{processes:{byName:()=>owner},keyCode:()=>sent++}
          :{running:()=>true,windows,activate:()=>{}};
        const ObjC={import:()=>{},bindFunction:()=>{},unwrap:x=>x,castRefToObject:x=>x};
        const $=x=>x, Ref=()=>[]; let reads=0;
        $.NSPasteboard={generalPasteboard:{changeCount:7}};
        $.NSClassFromString=()=>({runningApplicationsWithBundleIdentifier:()=>({
          count:1,objectAtIndex:()=>({processIdentifier:7})})});
        $.AXUIElementCreateApplication=x=>x;
        $.CFEqual=(a,b)=>a===b;
        $.AXUIElementCopyAttributeValue=(el,name,out)=>{
          if(change==='ax-error')return -25202;
          if(name==='AXFocusedUIElement') reads++;
          out[0]={AXFocusedUIElement:change==='field-switch'?reads:1,
             AXWindow:change==='sheet'?3:2,AXFocusedWindow:2,AXFrontmost:change!=='background',
             AXRole:change==='search'?'AXTextField':'AXTextArea'}[name];
          return 0;
        };
        let clock=0;
        Date.now=()=>clock;
        const delay=seconds=>{clock+=seconds*1000;};
        try {eval("""
        + json.dumps(source)
        + """);} catch(e){error=e.message;}
        process.stdout.write(JSON.stringify({sent,error}));
        """
    )
    if change in {"stable", "ended", "slow-echo"}:
        assert observed == {"sent": 1, "error": None}
    else:
        assert observed["sent"] == 0
        assert ("identity changed" if change == "duplicate" else "focus changed") in observed[
            "error"
        ]


async def test_read_discards_history_when_positional_tab_moves(javascript):
    transport = TerminalAppTransport(asyncio.Lock())

    async def native(source):
        return javascript(
            "let tty='/dev/ttys004';const tab={tty:()=>tty,"
            "history:()=>{tty='/dev/ttys005';return 'wrong tab';}};"
            "const w={id:()=>123,tabs:()=>[tab]},windows=()=>[w];windows.byId=()=>w;"
            "function Application(){return {running:()=>true,windows};}"
            "let result;try{result=eval(" + json.dumps(source) + ");}"
            "catch(e){result=e.message;}process.stdout.write(JSON.stringify(result));"
        )

    transport.native = native
    assert await transport.read("terminal:123:ttys004") == "Selected target identity changed"


@pytest.mark.parametrize("key,code", [("left", 123), ("backspace", 51), ("delete", 117)])
async def test_draft_key_requires_exact_native_guards(key, code):
    from kirabridge.bridge_core.models import BridgeError

    transport = TerminalAppTransport(asyncio.Lock())
    transport.native = AsyncMock()
    pane = "terminal:123:ttys004"
    guards = dict(
        composer_only="codex",
        identity_guard={901: "owned"},
        expected_screen="› Entwurf\n\n  GPT-6 high · ~",
    )
    for change in (
        {"composer_only": False},
        {"identity_guard": None},
        {"expected_screen": None},
        {"dialog_only": True},
        {"shell_snapshot": {}},
    ):
        with pytest.raises(BridgeError):
            await transport.press_key(pane, key, **{**guards, **change})
    transport.native.assert_not_awaited()
    await transport.press_key(pane, key, **guards)
    transport.native.assert_awaited_once()
    source = transport.native.await_args.args[0]
    assert source.count("se.keyCode(") == 1
    assert f"se.keyCode({code});" in source and "se.keyCode(36);" not in source
    assert (
        source.rindex("checkTargetIdentity();")
        < source.rindex("Selected terminal input changed")
        < source.rindex("checkFocus();")
        < source.index("se.keyCode(")
    )
