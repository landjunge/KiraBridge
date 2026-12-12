//! Product console startup and Showbox readiness. No renderer commands are exposed.

use std::{
    ffi::c_void,
    path::PathBuf,
    slice, str,
    sync::{Arc, Mutex},
};

use tauri::{Runtime, Url, WebviewWindow, webview::PageLoadEvent};

use super::{family_protocol, family_showbox, main_turn::next_main_turn};

unsafe extern "C" {
    fn kirabridge_desktop_console_bootstrap(
        view: *mut c_void,
        context: *mut c_void,
        callback: unsafe extern "C" fn(*mut c_void, i32, *const u8, usize),
    );
    fn kirabridge_desktop_console_load_login(
        view: *mut c_void,
        path: *const u8,
        count: usize,
    ) -> bool;
    fn kirabridge_desktop_console_probe(
        view: *mut c_void,
        context: *mut c_void,
        retry_startup: bool,
        callback: unsafe extern "C" fn(*mut c_void, bool),
    );
}

#[derive(Clone, Default)]
pub struct ConsoleNavigation {
    state: Arc<Mutex<NavigationState>>,
}

#[derive(Default)]
struct NavigationState {
    login_file: Option<PathBuf>,
    generation: u64,
    authenticated: bool,
    starting: bool,
}

fn is_console(url: &Url) -> bool {
    url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port() == Some(8766)
        && url.username().is_empty()
        && url.password().is_none()
}

impl ConsoleNavigation {
    /// Pass to the Tauri window's native on_navigation handler.
    pub fn allows(&self, url: &Url) -> bool {
        if is_console(url) {
            return matches!(url.path(), "/" | "/login");
        }
        let Ok(state) = self.state.lock() else {
            return false;
        };
        if url.as_str() == "about:blank" {
            return state.login_file.is_none();
        }
        if url.scheme() == "file" && url.query().is_none() && url.fragment().is_none() {
            return url
                .to_file_path()
                .is_ok_and(|path| state.login_file.as_ref() == Some(&path));
        }
        false
    }

    fn reserve_start(&self) -> bool {
        let Ok(mut state) = self.state.lock() else {
            return false;
        };
        if state.starting {
            return false;
        }
        state.starting = true;
        true
    }

    fn release_start(&self) {
        if let Ok(mut state) = self.state.lock() {
            state.starting = false;
        }
    }

    fn set_login_file(&self, path: PathBuf) -> bool {
        if let Ok(mut state) = self.state.lock() {
            state.login_file = Some(path);
            true
        } else {
            false
        }
    }

    pub(crate) fn begin_navigation(&self) {
        if let Ok(mut state) = self.state.lock() {
            state.generation = state.generation.wrapping_add(1);
            state.authenticated = false;
        }
    }

    fn snapshot(&self) -> Option<u64> {
        self.state
            .lock()
            .ok()
            .and_then(|state| state.login_file.as_ref().map(|_| state.generation))
    }

    pub(crate) fn is_current(&self, generation: u64) -> bool {
        self.snapshot() == Some(generation)
    }

    /// The current navigation's readiness proof. A protocol request still
    /// checks the active browser session with the server before it may open.
    pub(crate) fn authenticated_generation(&self) -> Option<u64> {
        let state = self.state.lock().ok()?;
        state.authenticated.then_some(state.generation)
    }

    fn authenticate(&self, generation: u64) -> bool {
        let Ok(mut state) = self.state.lock() else {
            return false;
        };
        if state.login_file.is_none() || state.generation != generation {
            return false;
        }
        state.authenticated = true;
        true
    }
}

#[derive(Debug, Eq, PartialEq)]
pub enum StartupError {
    LauncherFailed,
    CleanupUnknown,
    Unavailable,
    AlreadyStarting,
    InvalidReceipt,
    LoginLoadFailed,
}

type Complete = Box<dyn FnOnce(Result<(), StartupError>) + Send + 'static>;

struct Bootstrap<R: Runtime> {
    window: WebviewWindow<R>,
    navigation: ConsoleNavigation,
    complete: Complete,
}

/// Start the existing approvals launcher from the real product window.
/// The Swift side guards the bundle and its default persistent WebKit store.
pub fn start<R: Runtime>(
    window: &WebviewWindow<R>,
    navigation: ConsoleNavigation,
    complete: impl FnOnce(Result<(), StartupError>) + Send + 'static,
) -> tauri::Result<()> {
    if !navigation.reserve_start() {
        complete(Err(StartupError::AlreadyStarting));
        return Ok(());
    }
    let release = navigation.clone();
    let state = Bootstrap {
        window: window.clone(),
        navigation: navigation.clone(),
        complete: Box::new(move |result| {
            next_main_turn(move || {
                release.release_start();
                complete(result);
            });
        }),
    };
    let scheduled = window.with_webview(move |platform| {
        let context = Box::into_raw(Box::new(state)).cast();
        // The Swift callback completes exactly once, including error cases.
        unsafe {
            kirabridge_desktop_console_bootstrap(platform.inner(), context, bootstrapped::<R>)
        };
    });
    if scheduled.is_err() {
        navigation.release_start();
    }
    scheduled
}

unsafe extern "C" fn bootstrapped<R: Runtime>(
    context: *mut c_void,
    status: i32,
    bytes: *const u8,
    length: usize,
) {
    // The launcher alone receives this allocation and returns it exactly once.
    let state = unsafe { Box::from_raw(context.cast::<Bootstrap<R>>()) };
    let Bootstrap {
        window,
        navigation,
        complete,
    } = *state;
    if status != 0 {
        complete(Err(match status {
            1 => StartupError::LauncherFailed,
            2 => StartupError::CleanupUnknown,
            4 => StartupError::AlreadyStarting,
            _ => StartupError::Unavailable,
        }));
        return;
    }
    if bytes.is_null() || !(1..=4096).contains(&length) {
        complete(Err(StartupError::InvalidReceipt));
        return;
    }
    // The Swift buffer is valid only for this callback.
    let borrowed = unsafe { slice::from_raw_parts(bytes, length) };
    let Ok(path) = str::from_utf8(borrowed) else {
        complete(Err(StartupError::InvalidReceipt));
        return;
    };
    let owned = PathBuf::from(path);
    if !owned.is_absolute()
        || owned.file_name().and_then(|n| n.to_str()) != Some("approval-login.html")
        || !navigation.set_login_file(owned)
    {
        complete(Err(StartupError::InvalidReceipt));
        return;
    }
    let data = borrowed.to_vec();
    let completion = Arc::new(Mutex::new(Some(complete)));
    let dispatched = Arc::clone(&completion);
    let scheduled = window.with_webview(move |platform| {
        let loaded = unsafe {
            kirabridge_desktop_console_load_login(platform.inner(), data.as_ptr(), data.len())
        };
        finish(
            &dispatched,
            loaded.then_some(()).ok_or(StartupError::LoginLoadFailed),
        );
    });
    if scheduled.is_err() {
        finish(&completion, Err(StartupError::LoginLoadFailed));
    }
}

fn finish(completion: &Mutex<Option<Complete>>, value: Result<(), StartupError>) {
    let callback = completion.lock().ok().and_then(|mut lock| lock.take());
    if let Some(callback) = callback {
        callback(value);
    }
}

struct PendingProbe {
    navigation: ConsoleNavigation,
    generation: u64,
    complete: Box<dyn FnOnce(bool, u64) + Send + 'static>,
}

/// Reuse the product console's own authenticated server check without
/// transferring the bearer token out of the verified main WebKit document.
pub(crate) fn probe<R: Runtime>(
    window: &WebviewWindow<R>,
    navigation: &ConsoleNavigation,
    generation: u64,
    retry_startup: bool,
    complete: impl FnOnce(bool, u64) + Send + 'static,
) -> tauri::Result<()> {
    let pending = PendingProbe {
        navigation: navigation.clone(),
        generation,
        complete: Box::new(complete),
    };
    window.with_webview(move |platform| {
        if pending.navigation.is_current(generation) {
            let context = Box::into_raw(Box::new(pending)).cast();
            // Swift resolves this exact callback once; no credential leaves the view.
            unsafe {
                kirabridge_desktop_console_probe(platform.inner(), context, retry_startup, probed)
            };
        }
    })
}

/// Update the native views after the page-load callback. Its Started event
/// already revoked the current generation before handing work to this turn.
pub fn page_load<R: Runtime>(
    window: &WebviewWindow<R>,
    navigation: &ConsoleNavigation,
    event: PageLoadEvent,
    url: &Url,
    complete: impl FnOnce(bool, u64) + Send + 'static,
) -> tauri::Result<()> {
    match event {
        PageLoadEvent::Started => reset_views(window),
        PageLoadEvent::Finished if is_console(url) && url.path() == "/" => {
            let Some(generation) = navigation.snapshot() else {
                return Ok(());
            };
            let owner = window.clone();
            let current = navigation.clone();
            probe(
                window,
                navigation,
                generation,
                true,
                move |ready, generation| {
                    if !ready {
                        complete(false, generation);
                        return;
                    }
                    // The native panel host can change while its dispatch is pending.
                    let on_done = std::sync::Arc::new(std::sync::Mutex::new(Some(complete)));
                    let on_accept = on_done.clone();
                    let accepting = current.clone();
                    let result = family_showbox::set_console_ready(
                        &owner,
                        true,
                        {
                            let current = current.clone();
                            move || current.is_current(generation)
                        },
                        move |accepted| {
                            if accepting.is_current(generation) {
                                let finish = on_accept.lock().ok().and_then(|mut slot| slot.take());
                                if let Some(finish) = finish {
                                    finish(accepted && accepting.authenticate(generation), generation);
                                }
                            }
                        },
                    );
                    if result.is_err() {
                        let finish = on_done.lock().ok().and_then(|mut slot| slot.take());
                        if let Some(finish) = finish {
                            finish(false, generation);
                        }
                    }
                },
            )
        }
        PageLoadEvent::Finished => Ok(()),
    }
}

/// Reset these views after native navigation has revoked the current generation.
pub fn reset_views<R: Runtime>(window: &WebviewWindow<R>) -> tauri::Result<()> {
    family_protocol::close(window);
    family_showbox::set_console_ready(window, false, || true, |_| {})
}

unsafe extern "C" fn probed(context: *mut c_void, authenticated: bool) {
    let state = unsafe { Box::from_raw(context.cast::<PendingProbe>()) };
    next_main_turn(move || {
        if state.navigation.is_current(state.generation) {
            (state.complete)(authenticated, state.generation);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn protocol_authority_tracks_only_the_authenticated_console_generation() {
        let navigation = ConsoleNavigation::default();
        assert_eq!(navigation.authenticated_generation(), None);
        assert!(!navigation.authenticate(0));
        assert!(navigation.set_login_file(PathBuf::from("/fixture/approval-login.html")));
        assert_eq!(navigation.authenticated_generation(), None);

        let first = navigation.snapshot().unwrap();
        assert!(navigation.authenticate(first));
        assert_eq!(navigation.authenticated_generation(), Some(first));
        navigation.begin_navigation();
        let second = navigation.snapshot().unwrap();
        assert_ne!(first, second);
        assert_eq!(navigation.authenticated_generation(), None);
        assert!(!navigation.authenticate(first));
        assert!(navigation.authenticate(second));
        assert_eq!(navigation.authenticated_generation(), Some(second));
    }
}
