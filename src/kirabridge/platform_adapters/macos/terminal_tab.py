"""One menu action on the exact Terminal target. Never synthesize a global shortcut."""

import re

from kirabridge.bridge_core.models import BridgeError, UncertainExecution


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
checkTargetIdentity();checkFocus();
commands[0].click();
// Terminal rebuilds AX objects asynchronously. Repeat only observations,
 // never the menu action. Keep the first discovered new identity pinned.
let found=null;
function observe(){
const next=inventory(), added=next.filter(pair=>!prior.some(old=>old[1]===pair[1]));
if(added.length!==1 || JSON.stringify(next.filter(pair=>pair!==added[0]).sort())!==before)
 throw Error("Tab inventory changed");
const [id,tty]=added[0], front=app.windows.byId(id);
if(found!==null && found!==JSON.stringify(added[0]))throw Error("New tab changed");
found=JSON.stringify(added[0]);
if(!owner.frontmost() || app.windows()[0].id()!==id || front.selectedTab().tty()!==tty)
 throw Error("New tab not selected");
const ax=Application("System Events").processes.byName("Terminal");
const groups=ax.windows()[0].uiElements().filter(e=>e.role()==="AXTabGroup");
if(groups.length!==1)throw Error("No unique tab group");
const buttons=groups[0].uiElements().filter(e=>e.role()==="AXRadioButton")
 .map(e=>[e.title(),e.value()]);
function member(device,selected){
 const matches=buttons.filter(b=>b[0].split(/[^a-zA-Z0-9]+/).includes(device.slice(5)));
 return matches.length===1 && Boolean(matches[0][1])===selected;
}
if(!member(anchor,false)||!member(tty,true))throw Error("Tab membership unconfirmed");
checkTargetIdentity();
return {window_id:id,tty:tty,owner_pid:owner.unixId(),bounds:front.bounds(),title:front.name()};
}
let result;
for(let attempt=0;attempt<5;attempt++){
 delay(attempt===0?0.8:0.25);
 try {result=observe();break;}
 catch(error){if(attempt===4 || error.errorNumber!==-1728)throw error;}
}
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
