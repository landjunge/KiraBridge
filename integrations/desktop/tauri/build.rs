use std::{env, path::PathBuf, process::Command};

const SWIFT: &[&str] = &[
    "../DesktopConsoleBootstrap.swift",
    "../FamilyConfiguration.swift",
    "../FamilyViewSupport.swift",
    "../ProtocolExport.swift",
    "../FamilyComponents.swift",
    "../FamilyCollectionBar.swift",
    "../ThreadDeskFamilyView.swift",
    "../FamilyAccount.swift",
    "../FamilyInstalledKirOS.swift",
    "../FamilyTerminal.swift",
    "../KirOSTerminalSocket.swift",
    "../FamilySwitchLogic.swift",
    "../FamilyWindowBroker.swift",
    "../FamilyWindowNative.swift",
    "../TollGateFamily.swift",
    "../SystemBridge.swift",
    "../SystemControl.swift",
    "../SystemServices.swift",
    "../SystemKeyboard.swift",
    "../SystemShortcuts.swift",
    "../SystemSpecialKeys.swift",
    "../SystemMouse.swift",
    "../KirOSWorkspaceModel.swift",
    "../KirOSWorkspace.swift",
    "../KirOSResultsView.swift",
    "../FamilyKirOSLaunchAuthority.swift",
    "../FamilyShowboxPolicy.swift",
    "../FamilyShowboxSurface.swift",
    "DesktopConsoleTauriBootstrap.swift",
    "FamilyShowboxTauriHost.swift",
    "FamilyTauriProtocolWindow.swift",
    "FamilyTauriProductShell.swift",
    "FamilyTauriThreadDeskWorkspace.swift",
    "TauriSystemWorker.swift",
    "FamilyTauriTollGatePilot.swift",
    "KirOSWorkspaceSelection.swift",
    "KirOSOwnedSession.swift",
    "KirOSTauriLauncherCheck.swift",
    "KirOSTauriWorkspaceAdapter.swift",
];

fn main() {
    assert_eq!(env::var("CARGO_CFG_TARGET_OS").as_deref(), Ok("macos"));
    let architecture = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("x86_64") => "x86_64",
        Ok("aarch64") => "arm64",
        _ => panic!("Unsupported KiraBridge macOS architecture"),
    };
    let config: serde_json::Value = serde_json::from_str(include_str!("tauri.conf.json"))
        .expect("Read KiraBridge bundle configuration");
    let minimum = config["bundle"]["macOS"]["minimumSystemVersion"]
        .as_str()
        .expect("KiraBridge bundle macOS minimum");
    let target = format!("{architecture}-apple-macosx{minimum}");
    let info = Command::new("xcrun")
        .args(["swiftc", "-target", &target, "-print-target-info"])
        .output()
        .expect("Find Swift runtime search paths");
    assert!(info.status.success(), "Read Swift runtime search paths");
    let info: serde_json::Value = serde_json::from_slice(&info.stdout).expect("Swift target info");
    for path in info["paths"]["runtimeLibraryPaths"]
        .as_array()
        .expect("Swift runtime paths")
    {
        println!(
            "cargo:rustc-link-search=native={}",
            path.as_str().expect("Swift path")
        );
    }
    let sdk = Command::new("xcrun")
        .args(["--sdk", "macosx", "--show-sdk-path"])
        .output()
        .expect("Find macOS SDK");
    assert!(sdk.status.success(), "Find macOS SDK");
    let sdk = String::from_utf8(sdk.stdout).expect("macOS SDK path");
    let out = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo output directory"));
    let native_pty = out.join("FamilyOwnedPTY.o");
    let status = Command::new("xcrun")
        .args([
            "clang",
            "-target",
            &target,
            "-isysroot",
            sdk.trim(),
            "-O2",
            "-c",
        ])
        .arg("../pty/FamilyOwnedPTY.c")
        .arg("-o")
        .arg(&native_pty)
        .status()
        .expect("Compile the existing owned Darwin PTY");
    assert!(status.success(), "Compile the existing owned Darwin PTY");
    let pty_archive = out.join("libKiraBridgeOwnedPTY.a");
    let status = Command::new("xcrun")
        .args(["libtool", "-static", "-o"])
        .arg(&pty_archive)
        .arg(&native_pty)
        .status()
        .expect("Archive the existing owned Darwin PTY");
    assert!(status.success(), "Archive the existing owned Darwin PTY");
    let library = out.join("libKiraBridgeMacHost.a");
    let status = Command::new("xcrun")
        .args(["swiftc", "-target", &target, "-sdk", sdk.trim()])
        .args(["-parse-as-library", "-O", "-whole-module-optimization"])
        .args(["-D", "FAMILY_WINDOW_BROKER"])
        .args(["-import-objc-header", "../pty/FamilyOwnedPTY.h"])
        .args([
            "-emit-library",
            "-static",
            "-module-name",
            "KiraBridgeMacHost",
        ])
        .args(SWIFT)
        .arg("-o")
        .arg(&library)
        .status()
        .expect("Compile the native KiraBridge host");
    assert!(status.success(), "Compile the native KiraBridge host");
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=KiraBridgeMacHost");
    println!("cargo:rustc-link-lib=static=KiraBridgeOwnedPTY");
    for framework in [
        "AppKit",
        "Foundation",
        "WebKit",
        "Quartz",
        "Carbon",
        "ScreenCaptureKit",
        "UserNotifications",
        "ImageIO",
        "UniformTypeIdentifiers",
        "ApplicationServices",
        "CryptoKit",
        "SystemConfiguration",
        "Security",
        "CoreAudio",
        "IOKit",
    ] {
        println!("cargo:rustc-link-lib=framework={framework}");
    }
    println!("cargo:rustc-link-arg=-Wl,-rpath,/usr/lib/swift");
    for source in SWIFT
        .iter()
        .copied()
        .chain(["../pty/FamilyOwnedPTY.c", "../pty/FamilyOwnedPTY.h"])
    {
        println!("cargo:rerun-if-changed={source}");
    }
    for variable in ["DEVELOPER_DIR", "SDKROOT", "MACOSX_DEPLOYMENT_TARGET"] {
        println!("cargo:rerun-if-env-changed={variable}");
    }
    tauri_build::build();
}
