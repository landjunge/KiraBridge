"""Verify the native continuation boundary without starting Tauri or AppKit."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TAURI = Path(__file__).resolve().parents[1] / "integrations/desktop/tauri"


def test_product_attach_releases_the_wry_lock_before_show_and_bootstrap(tmp_path):
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("Rust compiler required")
    main = (TAURI / "src/main.rs").read_text()
    install = "fn install(" + main.split("fn install(", 1)[1].split("\n}\n", 1)[0]
    source = tmp_path / "main.rs"
    source.write_text(
        f"#[path = {json.dumps(str(TAURI / 'src/main_turn.rs'))}] mod main_turn;\n"
        f"#[path = {json.dumps(str(TAURI / 'src/family_showbox.rs'))}] mod family_showbox;\n"
        + r"""
use std::{
    cell::RefCell, collections::VecDeque, ffi::c_void, marker::PhantomData,
    sync::{Arc, Mutex},
};
use main_turn::next_main_turn;

type Callback = unsafe extern "C" fn(*mut c_void);
type Queued = (*mut c_void, Callback);
thread_local! {
    static QUEUE: RefCell<VecDeque<Queued>> = RefCell::new(VecDeque::new());
    static ATTACHED: RefCell<Option<*mut c_void>> = const { RefCell::new(None) };
    static EVENTS: RefCell<Vec<&'static str>> = const { RefCell::new(Vec::new()) };
}

#[unsafe(no_mangle)]
extern "C" fn kirabridge_tauri_next_main_turn(context: *mut c_void, run: Callback) {
    QUEUE.with_borrow_mut(|tasks| tasks.push_back((context, run)));
}

fn record(event: &'static str) { EVENTS.with_borrow_mut(|events| events.push(event)); }
fn events() -> Vec<&'static str> { EVENTS.with_borrow(Clone::clone) }
fn run_next() {
    let (context, run) = QUEUE.with_borrow_mut(VecDeque::pop_front).unwrap();
    unsafe { run(context) };
}

extern crate self as tauri;
pub type Result<T> = std::result::Result<T, &'static str>;
pub trait Runtime {}
struct FixtureRuntime;
impl Runtime for FixtureRuntime {}
#[derive(Clone)]
struct ProductWindow { window: Window }
#[derive(Clone)]
struct Window { window_id: Arc<Mutex<bool>>, attach: bool, show: bool }
pub struct WebviewWindow<R: Runtime>(Window, PhantomData<R>);
impl<R: Runtime> WebviewWindow<R> {
    fn with_webview(&self, callback: impl FnOnce(Platform)) -> tauri::Result<()> {
        self.0.with_webview(callback)
    }
}
struct Platform { attach: bool }
impl Platform {
    fn ns_window(&self) -> *mut c_void { std::ptr::null_mut() }
    fn inner(&self) -> *mut c_void { usize::from(self.attach) as *mut c_void }
}
impl Window {
    fn with_webview(&self, callback: impl FnOnce(Platform)) -> tauri::Result<()> {
        assert!(self.window_id.try_lock().is_ok(), "nested Wry window-id dispatch");
        let dispatch = |_| { callback(Platform { attach: self.attach }); Ok(()) };
        // The pinned Wry dispatcher holds this argument temporary until
        // its main-thread send_user_message, including the callback, returns.
        dispatch(*self.window_id.lock().unwrap())
    }
    fn show(&self) -> tauri::Result<()> {
        assert!(self.window_id.try_lock().is_ok());
        record("show");
        self.show.then_some(()).ok_or("show refused")
    }
    fn app_handle(&self) -> &Self { self }
    fn exit(&self, status: i32) { assert_eq!(status, 78); record("exit"); }
}
unsafe fn kirabridge_tauri_product_attach(
    _window: *mut c_void, console: *mut c_void, context: *mut c_void,
    _event: unsafe extern "C" fn(*mut c_void, i32), _release: Callback,
) -> bool {
    record("attach");
    if console.is_null() { return false; }
    ATTACHED.with_borrow_mut(|owned| assert!(owned.replace(context).is_none()));
    true
}
unsafe extern "C" fn product_event(_: *mut c_void, _: i32) {}
unsafe extern "C" fn product_release(context: *mut c_void) {
    drop(unsafe { Box::from_raw(context.cast::<ProductWindow>()) });
    record("release");
}
#[unsafe(no_mangle)]
extern "C" fn kirabridge_family_showbox_apply(
    _window: *mut c_void, action: i32, ready: i32, second: i32, third: i32,
) -> i32 {
    assert_eq!((action, ready, second, third), (1, 1, 0, 0));
    record("ready");
    0
}
impl ProductWindow {
    fn start_console(&self) { self.window.with_webview(|_| record("start")).unwrap(); }
"""
        + install
        + r"""
}

fn main() {
    for (attach, show) in [(true, true), (false, true), (true, false)] {
        EVENTS.with_borrow_mut(Vec::clear);
        let window = Window { window_id: Arc::new(Mutex::new(false)), attach, show };
        ProductWindow { window }.install().unwrap();
        assert_eq!(events(), if attach { vec!["attach"] } else { vec!["attach", "release"] });
        run_next();
        assert_eq!(events(), match (attach, show) {
            (true, true) => vec!["attach", "show", "start"],
            (true, false) => vec!["attach", "show", "exit"],
            _ => vec!["attach", "release", "exit"],
        });
        if let Some(context) = ATTACHED.with_borrow_mut(Option::take) {
            unsafe { product_release(context) };
        }
        assert!(QUEUE.with_borrow(VecDeque::is_empty));
    }
    EVENTS.with_borrow_mut(Vec::clear);
    let window = Window { window_id: Arc::new(Mutex::new(false)), attach: true, show: true };
    let console = WebviewWindow::<FixtureRuntime>(window.clone(), PhantomData);
    family_showbox::set_console_ready(&console, true, || false, |_| unreachable!()).unwrap();
    assert!(events().is_empty() && QUEUE.with_borrow(VecDeque::is_empty));
    family_showbox::set_console_ready(&console, true, || true, move |ready| {
        assert!(ready);
        window.with_webview(|_| record("authenticated")).unwrap();
    }).unwrap();
    assert_eq!(events(), ["ready"]);
    run_next();
    assert_eq!(events(), ["ready", "authenticated"]);
}
"""
    )
    binary = tmp_path / "dispatch-fixture"
    subprocess.run(
        [rustc, "--edition", "2024", str(source), "-o", str(binary)], check=True, timeout=120
    )
    subprocess.run([str(binary)], check=True, timeout=5, capture_output=True)


def test_native_continuation_really_waits_for_the_next_main_turn(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS Swift compiler required")
    swift = (TAURI / "FamilyTauriProductShell.swift").read_text()
    marker = '@_cdecl("kirabridge_tauri_next_main_turn")'
    bridge = marker + swift.split(marker, 1)[1].split("\n@MainActor", 1)[0]
    source = tmp_path / "main.swift"
    source.write_text(
        "import Foundation\n"
        "public typealias FamilyTauriMainTurn = @convention(c) (UnsafeMutableRawPointer) -> Void\n"
        + bridge
        + """
final class State {
    var scheduling = true
    var calls = 0
}
let state = State()
queueKiraBridgeTauriMainTurn(Unmanaged.passUnretained(state).toOpaque()) { pointer in
    let state = Unmanaged<State>.fromOpaque(pointer).takeUnretainedValue()
    precondition(Thread.isMainThread && !state.scheduling)
    state.calls += 1
}
precondition(state.calls == 0)
state.scheduling = false
let deadline = Date().addingTimeInterval(2)
while state.calls == 0 && Date() < deadline {
    _ = RunLoop.main.run(mode: .default, before: deadline)
}
precondition(state.calls == 1)
"""
    )
    binary = tmp_path / "main-turn-fixture"
    subprocess.run(
        ["xcrun", "swiftc", "-swift-version", "5", str(source), "-o", str(binary)],
        check=True,
        timeout=45,
    )
    subprocess.run([str(binary)], check=True, timeout=5, capture_output=True)
