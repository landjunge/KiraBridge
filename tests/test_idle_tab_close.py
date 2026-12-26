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


@pytest.mark.parametrize(
    "change",
    [
        {"tab_count": 1},
        {"busy": True},
        {"busy": None},
        {"miniaturized": True},
        {"process_owner_verified": False},
        {"identity_ambiguous": True},
        {"selection_ambiguous": True},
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
        prepare_shell_paste=AsyncMock(),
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


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required for JXA fixtures")
async def test_exact_id_and_native_races():
    transport = TerminalAppTransport(asyncio.Lock())

    # Exercise the actual JXA source with a front neighbor and a non-selected target.
    async def native(source, *, mutation):
        assert mutation
        fixture = r"""
        function run(mode) {
          let ids=[101,102,103], calls=[], reads=0;
          const rect={x:1,y:2,width:800,height:500};
          if(mode==='ended'||mode==='foreign')ids.push(104);
          const tab=id=>({tty:()=>'/dev/ttys00'+(id===104?3:mode==='alias'&&id===103?2:id-100),
            contents:()=>id===104&&mode==='ended'?'[Prozess beendet]':'live',
            history:()=>mode==='typed'?'draft':'% ',
            busy:()=>mode==='busy' && ++reads>1});
          const window=id=>({id:()=>id,miniaturized:()=>false,frontmost:()=>id===101,
            bounds:()=>rect,tabs:()=>mode==='shared'&&id===102?[tab(id),tab(103)]:[tab(id)],
            close:()=>{calls.push(id);if(mode!=='dialog')ids=ids.filter(i=>i!==id);
              if(mode==='lost')ids=[101];}});
          const windows=()=>ids.map(window);windows.byId=window;
          const group={role:()=>'AXTabGroup',uiElements:()=>ids.map(id=>({
            role:()=>'AXRadioButton',value:()=>id===101}))};
          const owner={frontmost:()=>true,windows:()=>[{subrole:()=>'AXStandardWindow',
            position:()=>[1,2],size:()=>[800,500],uiElements:()=>[group]}]};
          function Application(){return {running:()=>true,windows,processes:{byName:()=>owner}};}
          Application.currentApplication=()=>({doShellScript:cmd=>{
            if(cmd.includes('snapshot') && mode==='split')ids=[102];return 'ok';}});
          function delay(){}
          try{return [calls,JSON.parse(eval(SOURCE))]}catch(e){return [calls,e.message]}
        }
        console.log(JSON.stringify(['ok','busy','typed','shared','split','alias','foreign','ended','dialog','lost'].map(run)));
        """
        results = json.loads(
            await asyncio.to_thread(
                subprocess.check_output,
                ["node", "-e", fixture.replace("SOURCE", json.dumps(source))],
                text=True,
                timeout=10,
            )
        )
        success, *rest = results
        assert success == [[102], {"closed": True, "remaining": 2, "closed_window_id": 102}]
        for calls, reason in rest[:6]:
            assert not calls and reason in {
                "Selected terminal is busy",
                "Selected terminal input changed",
                "Selected target identity changed",
            }
        assert rest[6] == [[102], {"closed": True, "remaining": 3, "closed_window_id": 102}]
        assert rest[7:] == [[[102], {"closed": False}]] * 2
        return rest[-1][1]

    transport.native = native
    proof = dict(
        identities={345: "ok"}, screen="% ", snapshot={"command": ["snapshot"], "rows": ["ok"]}
    )
    with pytest.raises(UncertainExecution, match="unknown"):
        await transport.close_idle_tab(target(), proof)
