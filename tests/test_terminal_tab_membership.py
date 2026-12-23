"""Execute the actual AX membership check without opening a native window."""

import json
import shutil
import subprocess

import pytest

from kirabridge.platform_adapters.macos.terminal_tab import _VERIFY_GROUP


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for JXA fixture")
@pytest.mark.parametrize(
    "change", ["stable", "renamed", "duplicate", "wrong-focus", "missing-value", "other-group"]
)
def test_only_exact_source_and_selected_child_share_a_tab_group(change):
    source = (
        "const change="
        + json.dumps(change)
        + ";"
        + """
const anchor="/dev/ttys002",tty="/dev/ttys003";
let title="Shell — ttys003";
const radios=[
 {title:()=>"Working "+Date.now()+" — ttys001",value:()=>{throw Error("unrelated tab")}},
 {title:()=>"Shell — ttys002",value:()=>change==="missing-value"?undefined:false},
 {title:()=>title,value:()=>{
    if(change==="renamed")title="Shell — ttys004";
    return change!=="wrong-focus";
 }}
];
if(change==="duplicate")radios.push(radios[2]);
const indexed=xs=>Object.assign(()=>xs.map(()=>({})),xs);
const fakeGroup={radioButtons:indexed(radios)};
const win={tabGroups:indexed(change==="other-group"?[fakeGroup,fakeGroup]:[fakeGroup])};
function Application(){return {processes:{byName:()=>({windows:indexed([win])})}}}
"""
        + _VERIFY_GROUP
    )
    result = subprocess.run(["node", "-e", source], capture_output=True, text=True, timeout=5)
    if change == "stable":
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert (
            "Tab membership unconfirmed" in result.stderr or "No unique tab group" in result.stderr
        )
