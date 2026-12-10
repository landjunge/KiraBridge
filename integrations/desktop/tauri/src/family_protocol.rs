//! A separate native activity log for the authenticated console.

use std::ffi::c_void;

use tauri::{AppHandle, Manager, Url, WebviewWindow, Wry, webview::NewWindowResponse};

use super::family_console::{self, ConsoleNavigation};
use super::main_turn::next_main_turn;

const PROTOCOL_URL: &str = "http://127.0.0.1:8766/protocol";

unsafe extern "C" {
    fn kirabridge_tauri_protocol_open(console: *mut c_void);
    fn kirabridge_tauri_protocol_close(console: *mut c_void);
}

fn is_protocol(url: &Url) -> bool {
    url.as_str() == PROTOCOL_URL
}

/// Keep WebKit's renderer popup closed. The one admitted route opens in an
/// AppKit-owned window with a fresh WebKit view and no Wry/Tauri bridge.
pub fn request(
    app: &AppHandle<Wry>,
    navigation: &ConsoleNavigation,
    url: &Url,
) -> NewWindowResponse<Wry> {
    if !is_protocol(url) {
        return NewWindowResponse::Deny;
    }
    let (Some(generation), Some(console)) = (
        navigation.authenticated_generation(),
        app.get_webview_window("main"),
    ) else {
        return NewWindowResponse::Deny;
    };
    let navigation = navigation.clone();
    next_main_turn(move || {
        let pending = navigation.clone();
        let opened_from = console.clone();
        let _ = family_console::probe(
            &console,
            &navigation,
            generation,
            false,
            move |ready, generation| {
                if !ready {
                    return;
                }
                let _ = opened_from.with_webview(move |platform| {
                    if pending.authenticated_generation() == Some(generation) {
                        // The view is owned by Wry until this platform callback returns.
                        unsafe { kirabridge_tauri_protocol_open(platform.inner()) };
                    }
                });
            },
        );
    });
    NewWindowResponse::Deny
}

pub(crate) fn close<R: tauri::Runtime>(console: &WebviewWindow<R>) {
    let _ = console.with_webview(|platform| {
        // Swift will match the exact owner view before closing anything.
        unsafe { kirabridge_tauri_protocol_close(platform.inner()) };
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn popup_admits_only_the_existing_protocol_entry() {
        assert!(is_protocol(&PROTOCOL_URL.parse().unwrap()));
        for url in [
            "http://127.0.0.1:8766/",
            "http://127.0.0.1:8766/login",
            "http://127.0.0.1:8766/api/control/protocol",
            "http://127.0.0.1:8766/protocol/",
            "http://127.0.0.1:8766/protocol?next=/",
            "http://127.0.0.1:8766/protocol#entry",
            "http://127.0.0.1:8766/%70rotocol",
            "http://user@127.0.0.1:8766/protocol",
            "http://localhost:8766/protocol",
            "http://127.0.0.1:8765/protocol",
            "https://127.0.0.1:8766/protocol",
            "https://example.test/protocol",
            "about:blank",
            "file:///protocol",
            "tauri://localhost/protocol",
        ] {
            assert!(!is_protocol(&url.parse().unwrap()), "{url}");
        }
    }
}
