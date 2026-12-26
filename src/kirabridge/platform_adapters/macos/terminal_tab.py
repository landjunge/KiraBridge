"""One menu action on the exact Terminal target. Never synthesize a global shortcut."""

import re

from kirabridge.bridge_core.models import BridgeError, UncertainExecution

_VERIFY_GROUP = """
const ax=Application("System Events").processes.byName("Terminal");
const window=ax.windows[0];
if(window.tabGroups().length!==1)throw Error("No unique tab group");
const group=window.tabGroups[0];
// Resolve by index. Name-based AX references expire when a CLI updates its title.
const buttons=group.radioButtons().map((_,i)=>group.radioButtons[i]);
function member(device,selected){
 const names=b=>b.title().split(/[^a-zA-Z0-9]+/).includes(device.slice(5));
 const matches=buttons.filter(names);
 return matches.length===1 && matches[0].value()===selected && names(matches[0]);
}
if(!member(anchor,false)||!member(tty,true))throw Error("Tab membership unconfirmed");
"""


_OBSERVE_INVENTORY = """
let found=null;
function observeInventory(){
const next=inventory();
if(found===null && JSON.stringify(next.slice().sort())===before)return null;
// A completed tab retains its device name when macOS recycles the TTY.
const added=next.filter(([id,tty])=>!prior.some(old=>old[0]===id && old[1]===tty));
if(added.length!==1 || JSON.stringify(next.filter(pair=>pair!==added[0]).sort())!==before)
 throw Error("Tab inventory changed");
const [id,tty]=added[0];
if(tty===anchor)throw Error("Source TTY reused");
if(found!==null && found!==JSON.stringify(added[0]))throw Error("New tab changed");
found=JSON.stringify(added[0]);
return added[0];
}
"""


async def open_tab(terminal, parent, principal, on_created=None):
    pane, pid = parent["pane_id"], parent["expected_pid"]
    identity = await terminal.process_identity(pid, detailed=True)
    if identity.split()[1] != parent["tty"].removeprefix("/dev/"):
        raise BridgeError("visible_target_changed", "Source process moved")
    guard = terminal.native_identity_guard({pid: identity})
    target = terminal.native_target(pane)
    surface = await terminal.native(
        target
        + guard
        + terminal.native_focus(pane)[len(target) :]
        + """
checkTargetIdentity();checkFocus();
JSON.stringify({window_id:targetWindow.id(),tty:tab.tty(),bounds:targetWindow.bounds(),
 title:targetWindow.name(),owner_pid:se.processes.byName("Terminal").unixId()});
""",
        mutation=True,
    )
    binding = await terminal.prove_existing_target(parent, surface, principal=principal)
    source = (
        target
        + terminal.native_write_inventory(pane)
        + guard
        + terminal.native_focus_check(pane)
        + terminal.native_window_surface_guard(binding)
        + """
const se=Application("System Events"),owner=se.processes.byName("Terminal");
const inventory=()=>app.windows().flatMap(w=>w.tabs().map(t=>[w.id(),t.tty()]));
const prior=inventory(), before=JSON.stringify(prior.slice().sort()), anchor=tab.tty();
const items=owner.menuBars()[0].menuBarItems.byName("Shell").menus()[0].menuItems()
 .filter(m=>["New Tab","Neuer Tab"].includes(m.name()));
if(items.length!==1)throw Error("New Tab menu ambiguous");
const commands=items[0].menus()[0].menuItems().filter(m=>
 m.attributes.byName("AXMenuItemCmdChar").value()==="T" &&
 m.attributes.byName("AXMenuItemCmdModifiers").value()===0);
if(commands.length!==1 || !commands[0].enabled())throw Error("New Tab action ambiguous");
checkTargetIdentity();checkFocus(true);checkTargetIdentity();checkFocus();
commands[0].click();
// Terminal rebuilds AX objects asynchronously. Repeat only observations,
 // never the menu action. Keep the first discovered new identity pinned.
"""
        + _OBSERVE_INVENTORY
        + """
function observe(){
const pair=observeInventory();
if(!pair)return null;
const [id,tty]=pair, front=app.windows.byId(id);
endedCreationTabs(app.windows().filter(w=>w.id()!==id),tty);
if(!owner.frontmost() || app.windows()[0].id()!==id || front.selectedTab().tty()!==tty)
 throw Error("New tab not selected");
"""
        + _VERIFY_GROUP
        + """
checkTargetIdentity();
return {window_id:id,tty:tty,owner_pid:owner.unixId(),bounds:front.bounds(),title:front.name()};
}
let result;
for(let attempt=0;attempt<5;attempt++){
 delay(attempt===0?0.8:0.25);
 try {result=observe();if(result)break;}
 catch(error){if(attempt===4 || error.errorNumber!==-1728)throw error;}
}
if(!result)throw Error("Tab creation unconfirmed");
JSON.stringify(result);
"""
    )
    try:
        tab = await terminal.native(source, mutation=True)
        if tab["owner_pid"] != surface["owner_pid"] or not re.fullmatch(
            r"/dev/ttys[0-9]+", tab["tty"]
        ):
            raise BridgeError("visible_target_changed", "Invalid new tab identity")
        child = {
            "window_id": tab["window_id"],
            "tty": tab["tty"],
            "pane_id": f"terminal:{tab['window_id']}:{tab['tty'][5:]}",
        }
        proof = await terminal.prove_existing_target(child, tab, principal=principal)
        receipt = {**child, "tab_of": pane, "separate_window": False, "physical_window": proof}
        if on_created:
            await on_created(receipt)
        return receipt
    except Exception as exc:
        raise UncertainExecution(
            "session_open_unknown", "Tab creation unconfirmed; never repeat"
        ) from exc


def launch_guard(row, receipt):
    """Recheck the created tab and its anchor, including physical membership."""
    import json

    proof = receipt["physical_window"]
    anchor = receipt["tab_of"].split(":")[-1]
    if (
        not re.fullmatch("ttys[0-9]+", anchor)
        or row["pane_id"] != receipt["pane_id"]
        or row["tty"] != proof["tty"]
        or row["tty"] == "/dev/" + anchor
        or proof["terminal_window_id"] != receipt["window_id"]
    ):
        raise BridgeError("visible_target_changed", "Tab creation identity changed")
    return (
        "\n{const anchor="
        + json.dumps("/dev/" + anchor)
        + ",tty="
        + json.dumps(row["tty"])
        + ";"
        + "if(tab.tty()!==tty || app.windows()[0].id()!==targetWindow.id()"
        + "|| targetWindow.selectedTab().tty()!==tty)"
        + "throw Error('Selected target identity changed');"
        + _VERIFY_GROUP
        + "}\n"
    )
