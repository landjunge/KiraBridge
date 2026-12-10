//! The native window drains its owned native sessions before closing.

use std::{
    ffi::c_void,
    sync::{Arc, Mutex},
};

use tauri::{Manager, WebviewWindow, Wry};

unsafe extern "C" {
    fn kirabridge_tauri_product_drain_kiros(
        window: *mut c_void,
        context: *mut c_void,
        complete: unsafe extern "C" fn(*mut c_void, bool),
    );
}

use super::kiros_shutdown_gate::{Intent, PendingClose};

#[derive(Clone, Default)]
pub(crate) struct Shutdown(Arc<Mutex<PendingClose>>);

impl Shutdown {
    pub fn request(&self, window: &WebviewWindow<Wry>, requested: Intent) {
        let Ok(mut pending) = self.0.lock() else {
            return;
        };
        if !pending.request(requested) {
            return;
        }
        drop(pending);

        let state = self.clone();
        let owned_window = window.clone();
        let staged = window.with_webview(move |platform| {
            let callback = Box::into_raw(Box::new((state, owned_window))).cast();
            // Swift completes exactly once for this specific window, even when
            // it owns no live session or the view has already detached.
            unsafe {
                kirabridge_tauri_product_drain_kiros(platform.ns_window(), callback, drained);
            }
        });
        if staged.is_err() {
            if let Ok(mut pending) = self.0.lock() {
                pending.complete();
            }
        }
    }
}

unsafe extern "C" fn drained(context: *mut c_void, proven: bool) {
    let (state, window) =
        *unsafe { Box::from_raw(context.cast::<(Shutdown, WebviewWindow<Wry>)>()) };
    if !proven {
        eprintln!("KiraBridge could not confirm closure of its owned native sessions.");
    }
    // Like AppKit, allow an explicit close after the owner has returned a
    // cleanup result. Never resend a close to a PID or lease ourselves.
    let scheduled = window.clone().run_on_main_thread(move || {
        let intent = state
            .0
            .lock()
            .ok()
            .and_then(|mut pending| pending.complete());
        match intent {
            Some(Intent::Window) => {
                let _ = window.destroy();
            }
            Some(Intent::Application) => window.app_handle().exit(0),
            None => {}
        }
    });
    if scheduled.is_err() {
        eprintln!("KiraBridge could not finish the window close request.");
    }
}
