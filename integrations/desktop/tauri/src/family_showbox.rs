//! The native Showbox host owns its panes, placement and settings.
//! Rust grants console readiness after the authenticated probe only.

use std::ffi::c_void;

use tauri::{Runtime, WebviewWindow};

use super::main_turn::next_main_turn;

unsafe extern "C" {
    fn kirabridge_family_showbox_apply(
        window: *mut c_void,
        action: i32,
        first: i32,
        second: i32,
        third: i32,
    ) -> i32;
}

pub(crate) fn set_console_ready<R: Runtime>(
    window: &WebviewWindow<R>,
    ready: bool,
    current: impl FnOnce() -> bool + Send + 'static,
    complete: impl FnOnce(bool) + Send + 'static,
) -> tauri::Result<()> {
    window.with_webview(move |platform| {
        if !current() {
            return;
        }
        // Action 1 is the native admission transition. It can only affect the
        // Showbox host attached to this window on the macOS main thread.
        let result = unsafe {
            kirabridge_family_showbox_apply(platform.ns_window(), 1, i32::from(ready), 0, 0)
        };
        next_main_turn(move || complete(result >= 0));
    })
}
