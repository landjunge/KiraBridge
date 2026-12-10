//! The KiraBridge macOS Tauri product entry point.

mod family_console;
mod family_protocol;
mod family_showbox;
mod kiros_shutdown;
mod kiros_shutdown_gate;
mod main_turn;
mod system_worker_mode;

use std::{ffi::c_void, io};

use family_console::ConsoleNavigation;
use kiros_shutdown::Shutdown;
use kiros_shutdown_gate::Intent;
use main_turn::next_main_turn;
use tauri::{
    Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent, Wry,
    webview::PageLoadEvent,
};

unsafe extern "C" {
    fn kirabridge_tauri_product_attach(
        window: *mut c_void,
        console: *mut c_void,
        context: *mut c_void,
        event: unsafe extern "C" fn(*mut c_void, i32),
        release: unsafe extern "C" fn(*mut c_void),
    ) -> bool;
    fn kirabridge_tauri_product_status(window: *mut c_void, status: i32);
    fn kirabridge_tauri_product_reopen_main(window: *mut c_void);
    fn kirabridge_tauri_is_review_bundle() -> bool;
    fn kirabridge_tauri_permits_installed_app() -> bool;
    fn kirabridge_tauri_run_system_worker() -> i32;
}

#[derive(Clone)]
struct ProductWindow {
    window: WebviewWindow<Wry>,
    console: ConsoleNavigation,
}

#[repr(i32)]
#[derive(Clone, Copy)]
enum Connection {
    Connecting = 0,
    Authenticated = 1,
    Unavailable = 2,
}

fn show_status(window: &WebviewWindow<Wry>, status: Connection) {
    show_status_if(window, status, || true);
}

fn show_status_if(
    window: &WebviewWindow<Wry>,
    status: Connection,
    current: impl FnOnce() -> bool + Send + 'static,
) {
    let _ = window.with_webview(move |platform| {
        if current() {
            unsafe { kirabridge_tauri_product_status(platform.ns_window(), status as i32) };
        }
    });
}

impl ProductWindow {
    fn start_console(&self) {
        show_status(&self.window, Connection::Connecting);
        let window = self.window.clone();
        if family_console::start(&self.window, self.console.clone(), move |result| {
            if let Err(error) = result {
                if error != family_console::StartupError::AlreadyStarting {
                    show_status(&window, Connection::Unavailable);
                }
            }
        })
        .is_err()
        {
            show_status(&self.window, Connection::Unavailable);
        }
    }

    fn navigation_failed(&self) {
        let _ = family_console::reset_views(&self.window);
        show_status(&self.window, Connection::Unavailable);
    }

    fn install(self) -> tauri::Result<()> {
        let window = self.window.clone();
        window.with_webview(move |platform| {
            let context = Box::into_raw(Box::new(self.clone())).cast();
            // AppKit owns the live window and WebKit view throughout this callback.
            let attached = unsafe {
                kirabridge_tauri_product_attach(
                    platform.ns_window(),
                    platform.inner(),
                    context,
                    product_event,
                    product_release,
                )
            };
            if !attached {
                unsafe { product_release(context) };
            }
            // Wry retains the webview dispatcher's window-id lock here.
            // Return to AppKit before showing the window or reentering Wry.
            next_main_turn(move || {
                if !attached {
                    eprintln!("KiraBridge: native product window attachment failed.");
                    self.window.app_handle().exit(78);
                } else if let Err(error) = self.window.show() {
                    eprintln!("KiraBridge: could not show the product window: {error}");
                    self.window.app_handle().exit(78);
                } else {
                    self.start_console();
                }
            });
        })
    }
}

unsafe extern "C" fn product_event(context: *mut c_void, event: i32) {
    // The native main-thread shell keeps this context until its window closes.
    let product = unsafe { &*context.cast::<ProductWindow>() }.clone();
    if event == 0 {
        product.console.begin_navigation();
    }
    next_main_turn(move || match event {
        0 => product.navigation_failed(),
        1 => product.start_console(),
        _ => {}
    });
}

unsafe extern "C" fn product_release(context: *mut c_void) {
    // Swift releases exactly one successful attachment when its window closes.
    drop(unsafe { Box::from_raw(context.cast::<ProductWindow>()) });
}

fn main() -> tauri::Result<()> {
    // Bundle metadata is the only Review preflight. Run it before Wry can open
    // the default profile or construct an AppKit console starter.
    let review = unsafe { kirabridge_tauri_is_review_bundle() };
    match system_worker_mode::select(review, std::env::args_os().skip(1)) {
        system_worker_mode::Mode::ReviewRefused => {
            eprintln!("KiraBridge: this review bundle is for static verification.");
            std::process::exit(78);
        }
        system_worker_mode::Mode::Worker => {
            let status = unsafe { kirabridge_tauri_run_system_worker() };
            eprintln!("KiraBridge: installed native worker metadata is unavailable.");
            std::process::exit(status);
        }
        system_worker_mode::Mode::App => {}
    }
    if !unsafe { kirabridge_tauri_permits_installed_app() } {
        eprintln!("KiraBridge: installed native app metadata is unavailable.");
        std::process::exit(78);
    }
    let shutdown = Shutdown::default();
    let window_shutdown = shutdown.clone();
    tauri::Builder::default()
        .setup(move |app| {
            let console = ConsoleNavigation::default();
            let permitted = console.clone();
            let loading = console.clone();
            let protocol_owner = app.handle().clone();
            let protocol_navigation = console.clone();
            let url = "about:blank".parse().map_err(io::Error::other)?;
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("KiraBridge")
                .inner_size(1200.0, 800.0)
                .min_inner_size(880.0, 550.0)
                .incognito(false)
                .visible(false)
                .on_navigation(move |url| permitted.allows(url))
                .on_new_window(move |url, _| {
                    family_protocol::request(&protocol_owner, &protocol_navigation, &url)
                })
                .on_page_load(move |window, event| {
                    let loading = loading.clone();
                    let url = event.url().clone();
                    let event = event.event();
                    if matches!(event, PageLoadEvent::Started) {
                        loading.begin_navigation();
                    }
                    next_main_turn(move || {
                        let observed = window.clone();
                        let pending = loading.clone();
                        if matches!(event, PageLoadEvent::Started) {
                            show_status(&window, Connection::Connecting);
                        }
                        if family_console::page_load(
                            &window,
                            &loading,
                            event,
                            &url,
                            move |ready, generation| {
                                let status = if ready {
                                    Connection::Authenticated
                                } else {
                                    Connection::Unavailable
                                };
                                show_status_if(&observed, status, move || {
                                    pending.is_current(generation)
                                });
                            },
                        )
                        .is_err()
                        {
                            show_status(&window, Connection::Unavailable);
                        }
                    });
                })
                .build()?;
            let closing_window = window.clone();
            let shutdown = window_shutdown.clone();
            window.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    shutdown.request(&closing_window, Intent::Window);
                }
            });
            ProductWindow { window, console }.install()?;
            Ok(())
        })
        .build(tauri::generate_context!())?
        .run(move |app, event| match event {
            RunEvent::Reopen { .. } => {
                if let Some(main) = app.get_webview_window("main") {
                    let _ = main.with_webview(|platform| unsafe {
                        kirabridge_tauri_product_reopen_main(platform.ns_window());
                    });
                }
            }
            RunEvent::ExitRequested {
                code: None, api, ..
            } => {
                if let Some(window) = app.get_webview_window("main") {
                    api.prevent_exit();
                    shutdown.request(&window, Intent::Application);
                }
            }
            _ => {}
        });
    Ok(())
}
