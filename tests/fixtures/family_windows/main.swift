import Foundation
import Darwin

@MainActor
func check(_ value: @autoclosure () -> Bool,_ message: String) throws {
    if !value() { throw FamilyFailure("fixture_"+message) }
}
@MainActor
final class Journal: FamilyWindowJournal {
    var pending=false; var begins=0;var receipt: [String:Any]?
    func begin(source: FamilyIdentity,target: String) throws -> String {
        if pending { throw FamilyFailure("family_previous_unknown",unknown:true) }
        pending=true;begins+=1;return "fixture-operation"
    }
    func finish(_ value: [String:Any]) throws { receipt=value;pending=false }
    func unknown(_ operation: String) throws { pending=true }
    func noEffect(_ operation: String) throws { pending=false }
}
@MainActor
final class Port: FamilyWindowPort {
    var apps: [String:FamilyIdentity]=[:];var views: [String:FamilyWindow]=[:]
    var active: Int32=100;var events: [String]=[];var missing=false;var ambiguous="";var modal=""
    var hideLosesAX=false
    var focusFailure=false;var resizeRace=false;var focusRace=false;var launchFailure=false
    var visibleFrame = FamilyRect(x: 0, y: 24, width: 1600, height: 850)
    var frame = FamilyRect(x: 0, y: 0, width: 1600, height: 900)
    var displayID: UInt32 = 1
    var afterFocus: ((Port) -> Void)?
    var pendingReads = 0
    init() {
        for (n,p) in FamilyWindowBroker.products.enumerated() {
            let id=make(p,n)
            apps[p]=id;views[p]=FamilyWindow(token:p,bounds:FamilyRect(x:100,y:50,width:1358,height:664),visible:true)
        }
    }
    func make(_ p: String,_ n: Int) -> FamilyIdentity {
        FamilyIdentity(product:p,pid:Int32(100+n),start:"1700000000.123456",uid:getuid(),path:"/fixture/"+p+".app",
                       executable:"/fixture/"+p+".app/Contents/MacOS/main",installation:"stable-install")
    }
    func caller(pid: Int32,start: String?) throws -> FamilyIdentity {
        guard let a=apps.values.first(where: { $0.pid==pid }),start==nil || start==a.start else { throw FamilyFailure("family_source_changed") };return a
    }
    func identity(_ product: String) throws -> FamilyIdentity? { apps[product] }
    func validate(_ app: FamilyIdentity) throws { guard apps[app.product]==app else { throw FamilyFailure("family_identity_changed") } }
    func policy() throws {}
    func destination(_ product: String) throws { if missing { throw FamilyFailure("family_file_unavailable") } }
    func window(_ app: FamilyIdentity) throws -> FamilyWindow? {
        try validate(app)
        if app.product==ambiguous { throw FamilyFailure("family_window_ambiguous") }
        if app.product==modal { throw FamilyFailure("family_modal_or_fullscreen") }
        return views[app.product]
    }
    func pendingWindow(_ app: FamilyIdentity) throws -> FamilyWindow? {
        if pendingReads > 0 { pendingReads -= 1; return nil }
        return try window(app)
    }
    func invisible(_ app: FamilyIdentity) throws -> Bool { try validate(app);return views[app.product]?.visible != true }
    func screens() throws -> [FamilyDisplay] { [FamilyDisplay(id: displayID, frame: frame, visibleFrame: visibleFrame)] }
    func launch(_ product: String,check: () throws -> Void) async throws -> FamilyIdentity {
        try check();events.append("launch:"+product)
        if launchFailure { throw FamilyFailure("family_launch_unknown",unknown:true) }
        let a=make(product,FamilyWindowBroker.products.firstIndex(of:product)!)
        apps[product]=a;views[product]=FamilyWindow(token:product,bounds:FamilyRect(x:0,y:0,width:1000,height:780),visible:false);return a
    }
    func reopen(_ app: FamilyIdentity,check: () throws -> Void) async throws {
        try check();events.append("reopen:"+app.product)
        views[app.product]=FamilyWindow(token:app.product,bounds:FamilyRect(x:0,y:0,width:1000,height:780),visible:false)
    }
    func bounds(_ app: FamilyIdentity,_ w: FamilyWindow,_ r: FamilyRect,check: () throws -> Void) throws {
        try check();events.append("bounds:"+app.product)
        views[app.product]=FamilyWindow(token:w.token,bounds:r,visible:w.visible)
        if resizeRace { apps["kirabridge"]=FamilyIdentity(product:"kirabridge",pid:100,start:"1900000000.000001",uid:getuid(),path:"/changed",executable:"/changed",installation:"changed") }
        try check()
    }
    func focus(_ app: FamilyIdentity,_ w: FamilyWindow,check: () throws -> Void) async throws {
        try check();events.append("focus:"+app.product)
        if focusFailure { throw FamilyFailure("family_focus_unknown",unknown:true) }
        active=app.pid;let current=views[app.product]!
        views[app.product]=FamilyWindow(token:current.token,bounds:current.bounds,visible:true)
        if focusRace { apps[app.product]=FamilyIdentity(product:app.product,pid:app.pid,start:"1900000000.000001",uid:getuid(),path:app.path,executable:app.executable,installation:app.installation) }
        afterFocus?(self)
    }
    func hide(_ app: FamilyIdentity,_ w: FamilyWindow,check: () throws -> Void) async throws {
        try check();events.append("hide:"+app.product)
        if hideLosesAX { views.removeValue(forKey:app.product) }
        else { views[app.product]=FamilyWindow(token:w.token,bounds:w.bounds,visible:false) }
    }
    func restore(_ app: FamilyIdentity,_ w: FamilyWindow,check: () throws -> Void) async throws {
        try check();events.append("restore:"+app.product);active=app.pid
        views[app.product]=FamilyWindow(token:w.token,bounds:w.bounds,visible:true)
    }
    func frontmost() -> Int32? { active }
}
@main
struct FamilyFixture {
    @MainActor static func main() async throws {
        let arguments = CommandLine.arguments
        if arguments.count >= 3 && arguments[1] == "registration-path" {
            print(FamilyNativePort.registrationPath(home: arguments[2],
                  familyHome: arguments.count == 4 ? arguments[3] : nil))
            return
        }
        let p=Port(),j=Journal();let original=p.apps
        let result=try await FamilyWindowBroker(p,j).switchTo("threaddesk",sourcePID:100,sourceStart:nil)
        try check(result["success"] as? Bool==true,"success_receipt")
        try check(result["visible_family_windows"] as? Int==1,"single_visible")
        try check(p.apps==original,"processes_and_paths_preserved")
        try check(p.events.prefix(2)==["bounds:threaddesk","focus:threaddesk"],"show_before_hide")
        try check(p.events.last=="hide:kirabridge","source_last")
        try check(p.events.filter { $0.hasPrefix("hide:") }.count==4,"registered_only")
        let sameDisplay=Port()
        sameDisplay.afterFocus = { $0.visibleFrame.y = 0 }
        let continued = try await FamilyWindowBroker(sameDisplay,Journal()).switchTo("threaddesk",sourcePID:100,sourceStart:nil)
        try check(continued["success"] as? Bool == true,"compatible_work_area_change")
        for change in ["work_area", "display_id", "frame"] {
            let changed=Port(), pending=Journal()
            changed.afterFocus = { port in
                if change == "work_area" { port.visibleFrame.height = 600 }
                if change == "display_id" { port.displayID += 1 }
                if change == "frame" { port.frame.height -= 1 }
            }
            do {
                _=try await FamilyWindowBroker(changed,pending).switchTo("threaddesk",sourcePID:100,sourceStart:nil)
                throw FamilyFailure("fixture_display_change_accepted")
            } catch let error as FamilyFailure {
                try check(error.code == "family_display_changed" && error.unknown && pending.pending,"incompatible_display_change_refused")
            }
        }
        for mode in ["foreign","stale","missing","ambiguous","modal"] {
            let p=Port(),j=Journal()
            if mode=="missing" { p.missing=true };if mode=="ambiguous" { p.ambiguous="4allpass" };if mode=="modal" { p.modal="4allpass" }
            do {
                _=try await FamilyWindowBroker(p,j).switchTo("threaddesk",sourcePID:mode=="foreign" ? 31781:100,sourceStart:mode=="stale" ? "1900000000.000000":nil)
                throw FamilyFailure("fixture_preflight_accepted")
            } catch let e as FamilyFailure { try check(!e.unknown && !e.code.hasPrefix("fixture_"),"preflight_known") }
            try check(p.events.isEmpty && j.begins==0,"no_preflight_effect")
        }
        for mode in ["focus","resize_race","focus_race","launch_unknown"] {
            let p=Port(),j=Journal()
            p.focusFailure=mode=="focus";p.resizeRace=mode=="resize_race";p.focusRace=mode=="focus_race";p.launchFailure=mode=="launch_unknown"
            if p.launchFailure { p.apps.removeValue(forKey:"threaddesk");p.views.removeValue(forKey:"threaddesk") }
            do { _=try await FamilyWindowBroker(p,j).switchTo("threaddesk",sourcePID:100,sourceStart:nil);throw FamilyFailure("fixture_race_accepted") }
            catch let e as FamilyFailure { try check(e.unknown,"effect_unknown") }
            try check(!p.events.contains { $0.hasPrefix("hide:") },"no_hide_after_failure")
            try check(j.pending,"unknown_durable")
            let count=p.events.count
            if mode != "resize_race" {
                do { _=try await FamilyWindowBroker(p,j).switchTo("threaddesk",sourcePID:100,sourceStart:nil);throw FamilyFailure("fixture_replayed") }
                catch let e as FamilyFailure { try check(e.code=="family_previous_unknown","no_blind_retry") }
            }
            try check(p.events.count==count,"no_retry_effect")
        }
        for target in FamilyWindowBroker.products {
            let port=Port(),journal=Journal(),source=target=="kirabridge" ? "threaddesk" : "kirabridge"
            let sourcePID=port.apps[source]!.pid
            port.active=sourcePID
            port.pendingReads=2
            port.apps.removeValue(forKey:target);port.views.removeValue(forKey:target)
            let cold=try await FamilyWindowBroker(port,journal).switchTo(target,sourcePID:sourcePID,sourceStart:nil)
            let identity=port.apps[target]!
            try check(cold["active_product"] as? String==target && port.active==identity.pid && port.pendingReads==0,"cold_exact_focus")
            try check(port.events.filter { $0.hasPrefix("launch:") }==["launch:"+target],"one_launch")
            _=try await FamilyWindowBroker(port,journal).switchTo(source,sourcePID:identity.pid,sourceStart:nil)
            let warm=try await FamilyWindowBroker(port,journal).switchTo(target,sourcePID:sourcePID,sourceStart:nil)
            try check(warm["active_product"] as? String==target && port.active==identity.pid && port.apps[target]==identity,
                      "warm_exact_same_identity")
            try check(port.events.filter { $0.hasPrefix("launch:") }==["launch:"+target],"warm_never_launches")
        }
        let reopen=Port(),reopenJournal=Journal();let oldPID=reopen.apps["threaddesk"]!
        reopen.views.removeValue(forKey:"threaddesk")
        _=try await FamilyWindowBroker(reopen,reopenJournal).switchTo("threaddesk",sourcePID:100,sourceStart:nil)
        try check(reopen.events.filter { $0.hasPrefix("reopen:") }.count==1,"one_reopen")
        try check(!reopen.events.contains { $0.hasPrefix("launch:") } && reopen.apps["threaddesk"]==oldPID,"reopen_preserves_process")
        let turns=Port(),turnJournal=Journal();turns.hideLosesAX=true;let stable=turns.apps
        _=try await FamilyWindowBroker(turns,turnJournal).switchTo("threaddesk",sourcePID:100,sourceStart:nil)
        let secondTurn=try await FamilyWindowBroker(turns,turnJournal).switchTo("4allpass",sourcePID:101,sourceStart:nil)
        try check(secondTurn["active_product"] as? String=="4allpass" && turns.apps==stable,"two_turns_no_ax_processes_preserved")
        try check(turns.events.contains("reopen:4allpass") && !turns.events.contains { $0.hasPrefix("launch:") },"second_turn_reopen_without_launch")
        let input=FamilyRect(x:-1800,y:-10,width:1700,height:1000)
        let clamped=try input.clamped(to:[FamilyRect(x:-1600,y:0,width:1600,height:900),FamilyRect(x:0,y:24,width:1600,height:850)])
        try check(clamped==FamilyRect(x:-1600,y:0,width:1600,height:900),"negative_monitor_clamp")
        let source=p.make("kirabridge",0)
        func record(_ pid: Int32,_ parent: Int32,_ uid: UInt32=getuid(),_ start: String="1700000000.123456") -> SystemServices.Record {
            SystemServices.Record(pid:pid,parent:parent,uid:uid,realUID:uid,savedUID:uid,name:"fixture",path:nil,start:start,tty:false)
        }
        let valid=try FamilyNativePort.callerChain(source,first:200) { record($0,$0==200 ? 100:1) }
        try check(valid==source,"native_ancestry")
        for mode in ["foreign_uid","foreign_parent","changed_start"] {
            do {
                _=try FamilyNativePort.callerChain(source,first:200) { id in
                    record(id,mode=="foreign_parent" ? 1:100,mode=="foreign_uid" ? getuid()+1:getuid(),mode=="changed_start" ? "1900000000.000000":"1700000000.123456")
                };throw FamilyFailure("fixture_ancestry_accepted")
            } catch let e as FamilyFailure { try check(!e.code.hasPrefix("fixture_"),"native_ancestry_refused") }
        }
        try check(FamilyNativePort.processMatches(record(100,1),observedExecutable:source.executable,expectedExecutable:source.executable),"native_path_match")
        try check(!FamilyNativePort.processMatches(record(100,1,getuid()+1),observedExecutable:source.executable,expectedExecutable:source.executable),"foreign_uid_refused")
        try check(!FamilyNativePort.processMatches(record(100,1),observedExecutable:"/foreign/main",expectedExecutable:source.executable),"foreign_path_refused")
        let directory=FileManager.default.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString).path
        defer { try? FileManager.default.removeItem(atPath:directory) }
        try FileManager.default.createDirectory(atPath:directory,withIntermediateDirectories:true,
            attributes:[.posixPermissions:0o700])
        let familyDirectory=directory+"/KiraBridge"
        let legacyRegistry=directory+"/.config/kirabridge/family-windows.json"
        try check(FamilyNativePort.registrationPath(home:directory,familyHome:directory)==legacyRegistry,"inactive_registry")
        try FileManager.default.createDirectory(atPath:familyDirectory,withIntermediateDirectories:false)
        try Data(#"{"layout_state":"active"}"#.utf8).write(to:URL(fileURLWithPath:familyDirectory+"/tool.json"))
        try check(FamilyNativePort.registrationPath(home:directory,familyHome:directory)==familyDirectory+"/config/family-windows.json",
                  "central_registry")
        let scopedPath=directory+"/Scoped.app"
        try FileManager.default.createDirectory(atPath:scopedPath,withIntermediateDirectories:false)
        var scoped=stat();try check(lstat(scopedPath,&scoped)==0,"scope_directory")
        let scopeReceipt: [String:Any]=["success":true,"target":"threaddesk","app_path":scopedPath,
            "policy_sha256":"policy","registry_sha256":"registry",
            "directory_device":String(scoped.st_dev),"directory_inode":String(scoped.st_ino)]
        func proof(_ value: [String:Any]) throws -> FamilyPathScope.Proof {
            try FamilyPathScope.validate(JSONSerialization.data(withJSONObject:value),target:"threaddesk",
                path:scopedPath,policySHA:"policy",registrySHA:"registry")
        }
        let granted=try proof(scopeReceipt)
        try FamilyPathScope.revalidate(granted,path:scopedPath)
        for change: [String:Any] in [["success":1],["success":false],["target":"4allpass"],
            ["app_path":"/foreign.app"],["policy_sha256":"stale"],["registry_sha256":"stale"],
            ["error":["code":"path_denied"]],["execution_outcome_unknown":true],["directory_inode":1]] {
            do {
                _=try proof(scopeReceipt.merging(change) { _,new in new })
                throw FamilyFailure("fixture_scope_receipt_accepted")
            } catch let e as FamilyFailure { try check(e.code=="family_path_denied","scope_receipt_bound") }
        }
        try FileManager.default.moveItem(atPath:scopedPath,toPath:scopedPath+".retained")
        try FileManager.default.createDirectory(atPath:scopedPath,withIntermediateDirectories:false)
        do { try FamilyPathScope.revalidate(granted,path:scopedPath);throw FamilyFailure("fixture_scope_replacement_accepted") }
        catch let e as FamilyFailure { try check(e.code=="family_path_changed","scope_directory_replacement") }
        let output=try await Task.detached { try FamilyPathScope.run(executable:"/bin/echo",arguments:["scope-fixture"]) }.value
        try check(String(decoding:output,as:UTF8.self)=="scope-fixture\n","scope_child_receipt")
        do {
            _=try await Task.detached { try FamilyPathScope.run(executable:"/usr/bin/false",arguments:[]) }.value
            throw FamilyFailure("fixture_scope_child_failure_accepted")
        } catch let e as FamilyFailure { try check(e.code=="family_path_denied","scope_child_failed_closed") }
        var first: FamilyNativeJournal?=try FamilyNativeJournal(directory:directory)
        _=try first!.begin(source:source,target:"threaddesk")
        do { _=try FamilyNativeJournal(directory:directory);throw FamilyFailure("fixture_concurrent_lock") }
        catch let e as FamilyFailure { try check(e.code=="family_busy","global_lock") }
        first=nil
        let second=try FamilyNativeJournal(directory:directory)
        do { _=try second.begin(source:source,target:"threaddesk");throw FamilyFailure("fixture_restart_replay") }
        catch let e as FamilyFailure { try check(e.code=="family_previous_unknown" && e.unknown,"restart_unknown") }
        try check(!FamilyNativePort.isRegisteredCandidate(path:source.path,regular:false,pid:31781,expectedPath:source.path,worker:getpid()),"accessory_helper_excluded")
        try check(!FamilyNativePort.isRegisteredCandidate(path:"/Applications/ThreadDesk.app",regular:true,pid:123,expectedPath:"/Users/fixture/Applications/ThreadDesk.app",worker:getpid()),"second_installation_excluded")
        try check(FamilyNativePort.isOtherGUIInstance(path:"/Applications/ThreadDesk.app",regular:true,pid:123,expectedPath:"/Users/fixture/Applications/ThreadDesk.app",worker:getpid()),"other_gui_installation_detected")
        try check(!FamilyNativePort.isOtherGUIInstance(path:"/Release/KiraBridge.app",regular:false,pid:123,expectedPath:source.path,worker:getpid()),"native_helper_not_a_second_installation")
        let open = FamilyNativePort.openConfiguration()
        try check(!open.activates && !open.createsNewApplicationInstance && !open.allowsRunningApplicationSubstitution,
                  "launchservices_cannot_substitute_another_installation")
        try check(!FamilyNativePort.isRegisteredCandidate(path:"/System/Applications/Utilities/Terminal.app",regular:true,pid:123,expectedPath:source.path,worker:getpid()),"terminal_excluded")
        let retained=try FamilyNativePort.retainedMainID([123]);try check(retained==123,"retained_main_identity")
        for ids in [[Int](),[123,124],[124]] {
            do { try FamilyNativePort.checkRetainedMain(123,ids);throw FamilyFailure("fixture_reopen_handle_adopted") }
            catch let e as FamilyFailure { try check(e.unknown && !e.code.hasPrefix("fixture_"),"reopen_handle_refused") }
        }
        let own=try SystemServices.kernelRecord(getpid());try check(own.uid==getuid(),"real_readonly_uid")
        let data=try JSONSerialization.data(withJSONObject:result,options:[.sortedKeys]);print(String(decoding:data,as:UTF8.self))
        print("family identity/foreign PID/missing/modal/focus/race/geometry/order/serialization/PathScope passed; effects_on_real_windows=0")
    }
}
