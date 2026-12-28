"""Refusals before tab closure and confirmation after one exact native command."""

import asyncio
import json
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport
from kirabridge.session_manager import SessionClose


def target():
    return dict(
        pane_id="terminal:102:ttys002",
        expected_pid=345,
        window_id=102,
        visual_window_id=101,
        tty="/dev/ttys002",
        tab_count=3,
        ui_window_count=1,
        identity_ambiguous=False,
        selection_ambiguous=False,
        miniaturized=False,
        process_owner_verified=True,
        busy=False,
        processes=[{"pid": 345, "name": "zsh"}],
    )


def test_close_confirmation_is_explicit():
    ref = dict(pane_id=target()["pane_id"], expected_pid=345)
    assert not SessionClose(**ref).confirm_tab_close
    with pytest.raises(ValidationError):
        SessionClose(**ref, confirm_tab_close="true")
    assert not SessionClose(**ref).confirm_last_window
    with pytest.raises(ValidationError):
        SessionClose(**ref, confirm_last_window="true")
    with pytest.raises(ValidationError):
        SessionClose(**ref, confirm_last_window=True, confirm_tab_close=True)


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"busy": True},
        {"process_owner_verified": False},
        {"ui_window_count": 2},
        {"ui_window_count": None},
        {"tab_count": 2},
        {"selection_ambiguous": None},
    ],
)
async def test_last_window_requires_explicit_idle_proof(bridge, config, change):
    config.principals["local"].capabilities.append("session.inspect")
    row = dict(target(), tab_count=1, visual_window_id=102, selection_ambiguous=False)
    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[row]),
        close_tab=AsyncMock(),
        prepare_idle_close=AsyncMock(return_value={"surface": "fresh"}),
        close_idle_tab=AsyncMock(return_value={"closed": True, "remaining": 0}),
    )
    bridge.sessions.terminal_app = native
    close = bridge.sessions.close_tab
    with pytest.raises(BridgeError, match="only visible"):
        await close("local", row["pane_id"], 345)
    row.update(selection_ambiguous=True)
    row.update(change)
    if change:
        with pytest.raises(BridgeError):
            await close("local", row["pane_id"], 345, confirm_last_window=True)
        native.prepare_idle_close.assert_not_awaited()
        native.close_idle_tab.assert_not_awaited()
    else:
        result = await close("local", row["pane_id"], 345, confirm_last_window=True)
        assert result["closed"] and result["remaining"] == 0
        native.prepare_idle_close.assert_awaited_once()
        native.close_idle_tab.assert_awaited_once()
        assert native.close_idle_tab.await_args.args[1] == {
            "surface": "fresh",
            "confirm_last_window": True,
        }
    native.close_tab.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        {"tab_count": 1},
        {"busy": True},
        {"busy": None},
        {"miniaturized": True},
        {"process_owner_verified": False},
        {"identity_ambiguous": True},
        {"selection_ambiguous": None},
        {"processes": [{"pid": 345, "name": "zsh"}, {"pid": 346, "name": "sleep"}]},
    ],
)
async def test_refuse_before_effect(bridge, config, change):
    config.principals["local"].capabilities.append("session.inspect")
    row = {**target(), **change}
    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[row]),
        close_tab=AsyncMock(),
        close_idle_tab=AsyncMock(),
        prepare_idle_close=AsyncMock(),
    )
    bridge.sessions.terminal_app = native
    intent = AsyncMock()
    with pytest.raises(BridgeError):
        await bridge.sessions.close_tab(
            "local", row["pane_id"], 345, confirm_tab_close=True, before_transport=intent
        )
    intent.assert_not_awaited()
    native.close_tab.assert_not_awaited()
    native.close_idle_tab.assert_not_awaited()


async def test_duplicate_terminal_view_is_not_a_unique_close_target(bridge, config):
    config.principals["local"].capabilities.append("session.inspect")
    row = target()
    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[row, dict(row, pane_id="terminal:103:ttys002")]),
        prepare_idle_close=AsyncMock(),
        close_idle_tab=AsyncMock(),
    )
    bridge.sessions.terminal_app = native
    with pytest.raises(BridgeError):
        await bridge.sessions.close_tab("local", row["pane_id"], 345, confirm_tab_close=True)
    native.prepare_idle_close.assert_not_awaited()
    native.close_idle_tab.assert_not_awaited()


async def test_unknown_foreground_can_close_exact_idle_tab_after_focus_proof(bridge, config):
    config.principals["local"].capabilities.append("session.inspect")
    row = {**target(), "selection_ambiguous": True}
    calls = []

    async def prepare(selected, *, principal):
        assert selected["pane_id"] == row["pane_id"] and principal == "local"
        calls.append("prepare")
        return {"surface": "fresh-focus"}

    async def intent():
        calls.append("intent")

    async def close(selected, proof):
        assert selected["expected_pid"] == 345 and proof["surface"] == "fresh-focus"
        calls.append("close")
        return {"closed": True, "remaining": 2}

    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[row]),
        prepare_idle_close=prepare,
        close_idle_tab=close,
    )
    bridge.sessions.terminal_app = native
    result = await bridge.sessions.close_tab(
        "local", row["pane_id"], 345, confirm_tab_close=True, before_transport=intent
    )
    assert result["closed"] and calls == ["prepare", "intent", "close"]


async def test_prepare_close_rechecks_idle_after_focus_and_rejects_replaced_shell():
    transport = TerminalAppTransport(asyncio.Lock())
    first = {
        "identities": {345: "original"},
        "screen": "host% ",
        "snapshot": {"rows": ["original"]},
    }
    second = {**first, "screen": "other-host% "}
    surface = {"terminal_window_id": 102, "tty": "/dev/ttys002"}
    transport.prepare_shell_paste = AsyncMock(side_effect=[first, second])
    transport.focus_and_prove_existing_target = AsyncMock(return_value=surface)
    assert await transport.prepare_idle_close(target(), principal="local") == {
        **second,
        "surface": surface,
    }
    transport.focus_and_prove_existing_target.assert_awaited_once_with(
        target(),
        principal="local",
        identity_guard=first["identities"],
        shell_snapshot=first["snapshot"],
    )
    transport.prepare_shell_paste.side_effect = [
        first,
        {**second, "identities": {345: "replacement"}},
    ]
    with pytest.raises(BridgeError, match="Selected shell changed"):
        await transport.prepare_idle_close(target(), principal="local")


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required for JXA fixtures")
@pytest.mark.parametrize("last", [False, True])
async def test_exact_id_and_native_races(last):
    transport = TerminalAppTransport(asyncio.Lock())

    # Exercise actual close JXA after the exact target was focused; a later
    # neighbor focus change must refuse without closing anything.
    async def native(source, *, mutation):
        assert mutation
        fixture = r"""
        function run(mode) {
          let ids=LAST?[102]:[101,102,103], calls=[], reads=0;
          const rect={x:1,y:2,width:800,height:500};
          const tab=id=>({tty:()=>'/dev/ttys00'+(id-100),history:()=>mode==='typed'?'draft':'% ',
            busy:()=>mode==='busy' && ++reads>1});
          const front=mode==='focus_changed'?101:102;
          const window=id=>({id:()=>id,miniaturized:()=>false,frontmost:()=>id===front,
            selectedTab:()=>tab(id),
            bounds:()=>rect,tabs:()=>mode==='shared'&&id===102?[tab(id),tab(103)]:[tab(id)],
            close:()=>{calls.push(id);if(mode!=='dialog')ids=ids.filter(i=>i!==id);
              if(mode==='lost')ids=[101];}});
          const windows=()=>[...ids].sort((a,b)=>(b===front)-(a===front)).map(window);
          windows.byId=window;
          const group={role:()=>'AXTabGroup',uiElements:()=>ids.map(id=>({
            role:()=>'AXRadioButton',value:()=>id===front}))};
          const owner={frontmost:()=>true,windows:()=>[{subrole:()=>'AXStandardWindow',
            position:()=>[1,2],size:()=>[800,500],uiElements:()=>LAST?[]:[group]}]};
          function Application(){return {running:()=>true,windows,processes:{byName:()=>owner}};}
          Application.currentApplication=()=>({doShellScript:cmd=>{
            if(cmd.includes('snapshot') && mode==='split')ids=LAST?[101,102]:[102];return 'ok';}});
          function delay(){}
          try{return [calls,JSON.parse(eval(SOURCE))]}catch(e){return [calls,e.message]}
        }
        console.log(JSON.stringify(['ok','busy','typed','shared','split','focus_changed','dialog','lost'].map(run)));
        """
        results = json.loads(
            await asyncio.to_thread(
                subprocess.check_output,
                [
                    "node",
                    "-e",
                    fixture.replace("LAST", json.dumps(last)).replace("SOURCE", json.dumps(source)),
                ],
                text=True,
                timeout=10,
            )
        )
        success, *rest = results
        assert success == [
            [102],
            {"closed": True, "remaining": 0 if last else 2, "closed_window_id": 102},
        ]
        for calls, reason in rest[:4]:
            assert not calls and reason in {
                "Selected terminal is busy",
                "Selected terminal input changed",
                "Selected target identity changed",
            }
        assert not rest[4][0] and rest[4][1].startswith(
            "Selected target identity changed" if last else "Selected terminal focus changed"
        )
        assert rest[5:] == [[[102], {"closed": False}]] * 2
        return rest[-1][1]

    transport.native = native
    proof = dict(
        identities={345: "ok"},
        screen="% ",
        snapshot={"command": ["snapshot"], "rows": ["ok"]},
        surface={
            "terminal_window_id": 102,
            "tty": "/dev/ttys002",
            "bounds": dict(x=1, y=2, width=800, height=500),
        },
    )
    with pytest.raises(UncertainExecution, match="unknown"):
        row = dict(target(), tab_count=1, visual_window_id=102) if last else target()
        await transport.close_idle_tab(row, dict(proof, confirm_last_window=last))
