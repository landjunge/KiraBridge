"""Render the production AppKit header/toolbar against two read-only app bundles."""

import argparse
import subprocess
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--simulate-sync", action="store_true", help="Show a ThreadDesk sync and a host update"
    )
    parser.add_argument(
        "--simulate-update", action="store_true", help="Show an update for an installed ThreadDesk"
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("bundles", type=Path, nargs="+")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"

    def part(file, start, end):
        source = (desktop / (file + ".swift")).read_text()
        offset = source.index(start)
        return source[offset : source.index(end, offset)]

    # Only inject bundle access and inert actions. Keep sizing and toolbar delegates intact.
    shell = part("FamilyShell", "enum FamilyHostProduct", "final class FamilySettingsController")
    shell = shell.replace("Bundle.main.", "hostBundle.")
    code = (
        """
import AppKit
import CoreImage
let hostBundle = Bundle(url: URL(fileURLWithPath: CommandLine.arguments[1]))!
"""
        + part("FamilySwitchLogic", "func familyProductBundleInstalled", "func familySwitchAdmits")
        + part("FamilyCollectionBar", "enum FamilyWorkArea", "enum FamilyCollection:")
        + part("FamilyCenter", "enum FamilyServiceStatus", "struct OverviewState")
        + part(
            "FamilyWindowNative", "final class FamilyNativePort", "    let registryPath"
        ).replace(": FamilyWindowPort", "")
        + "}\n"
        + shell
        + """
final class Delegate: NSObject, FamilyToolbarActions {
    var actions: [String] = []
    func toggleMagnet() { actions.append("magnet") }
    func toggleSidebar() { actions.append("sidebar") }
    func toggleInspector() { actions.append("inspector") }
    func openConsolePermissions() { actions.append("permissions") }
    func openConsoleSettings(_ sender: NSButton) { actions.append("settings") }
}
NSApplication.shared.setActivationPolicy(.prohibited)
precondition(FamilyHostProduct.release(in: [:]) == nil)
let fallback = ["KiraBridgeVersion":" ", "CFBundleShortVersionString":"1.2"]
precondition(FamilyHostProduct.release(in: fallback) == "v1.2")
// Exercise another host without a release string or any real service.
let sample = FamilyHeaderIdentity(title: NSAttributedString(string: "Example"),
                                  version: nil, secondaryColor: .gray, showsStatus: true)
precondition(sample.wordmark.accessibilityLabel() == "Example")
precondition(sample.versionLabel.isHidden && sample.service.restartButton.isHidden)
sample.service.setStatus(label: "Ready", color: .green, pulsePeriod: 3.2)
precondition(sample.service.statusDot.accessibilityLabel() == "Ready" &&
    sample.service.statusDot.color == .green)
var restarts = 0
sample.service.onRestart = { restarts += 1 }
sample.service.setRestartTitle("Reload")
precondition(!sample.service.restartButton.isHidden &&
    sample.service.restartButton.accessibilityLabel() == "Reload")
sample.service.restartButton.performClick(nil)
precondition(restarts == 1)
sample.service.onRestart = nil
precondition(sample.service.restartButton.isHidden)
let simulateSync = CommandLine.arguments.contains("--simulate-sync")
let simulateUpdate = CommandLine.arguments.contains("--simulate-update")
let delegate = Delegate()
let header = FamilyHeaderView(frame: .zero)
do {
    // Check release selection and real modal return codes without calling a download or installer.
    let installer = FamilyIconInstaller(repository: "ThreadDesk", name: "ThreadDesk",
                                        bundleID: FamilyNativePort.bundles["threaddesk"]!)
    func release(_ tag: String, draft: Bool = false) -> FamilyIconInstaller.Release {
        #if arch(arm64)
        let file = "ThreadDesk-AppleSilicon.zip"
        #else
        let file = "ThreadDesk-Intel.zip"
        #endif
        let url = URL(string: "https://github.com/landjunge/ThreadDesk/releases/download/" +
            tag + "/" + file)!
        let asset = FamilyIconInstaller.Asset(name: file,
            digest: "sha256:" + String(repeating: "a", count: 64),
                                               size: 1024, browser_download_url: url)
        return .init(tag_name: tag, draft: draft, published_at: "2026-01-01", assets: [asset])
    }
    let package = try installer.select([release("v0.2.0"),
        release("v0.3.0", draft: true), release("v0.2.0rc9")])
    precondition(package.tag == "v0.2.0")
    precondition(FamilyIconInstaller.Version("0.8.0rc103")! >
        FamilyIconInstaller.Version("0.8.0rc84")!)
    for response in [NSApplication.ModalResponse.alertFirstButtonReturn, .alertSecondButtonReturn] {
        let timer = Timer(timeInterval: 0.1, repeats: false) { _ in
            NSApp.stopModal(withCode: response) }
        RunLoop.main.add(timer, forMode: .modalPanel)
        let confirmed = header.products.confirmInstall(installer, package: package, updating: true)
        precondition(confirmed == (response == .alertSecondButtonReturn))
    }
    let newer = try installer.select([release("v999.0.0")])
    MainActor.assumeIsolated {
        header.products.status.releaseLookup = { product in
            if simulateSync && product.repository == FamilyHostProduct.title { return newer }
            if simulateUpdate && product.repository == "ThreadDesk" { return newer }
            throw FamilyIconInstaller.Failure.network
        }
    }
    let icons = header.products.arrangedSubviews.compactMap { $0 as? FamilyInstallIcon }
    precondition(icons.count == 6)
    precondition(icons.allSatisfy { $0.image?.size == NSSize(width: 36, height: 36) })
    let empty = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    header.products.refreshInstallations(applications: empty)
    let artwork = icons.map { $0.image }
    func border(_ icon: FamilyInstallIcon) -> CALayer {
        icon.layer!.sublayers!.first { $0.name == "installationStatus" }!
    }
    precondition(icons.allSatisfy { !border($0).isHidden && border($0).animationKeys() == nil })
    icons[0].show(.update, reduceMotion: true)
    precondition(!border(icons[0]).isHidden &&
        border(icons[0]).animation(forKey: "updatePulse") == nil)
    icons[0].show(.update, reduceMotion: false)
    precondition(border(icons[0]).animation(forKey: "updatePulse") != nil)
    precondition(icons.allSatisfy { $0.toolTip?.contains(L("family.notInstalled")) == true })
    header.products.refreshInstallations()
    for (index, icon) in icons.enumerated() {
        let app = URL(fileURLWithPath: "/Applications/" + ProductHeaderView.names[index] + ".app")
        let present = familyProductBundleInstalled(app,
            expectedID: FamilyNativePort.bundles[icon.identifier!.rawValue]!)
        precondition(icon.image === artwork[index] && border(icon).isHidden == present)
        precondition(border(icon).animation(forKey: "updatePulse") == nil)
        let handler = icon.checkRelease
        precondition(handler != nil)
        var requests = 0
        icon.checkRelease = { requests += 1 }
        for count in 1...3 {
            let event = NSEvent.mouseEvent(with: .leftMouseDown, location: .zero, modifierFlags: [],
                timestamp: 0, windowNumber: 0, context: nil,
                    eventNumber: count, clickCount: count, pressure: 1)!
            icon.mouseDown(with: event)
            precondition(requests == (count == 1 ? 0 : 1))
        }
        icon.checkRelease = handler
    }
}
let window = NSWindow(contentRect: NSRect(x:0,y:0,width:1440,height:100),
                      styleMask: [.titled,.closable,.miniaturizable,.resizable],
                      backing: .buffered, defer: false)
window.isReleasedWhenClosed = false
window.title = FamilyHostProduct.title
window.contentView = header
let toolbar = FamilyWindowToolbar(target: delegate, showsPermissions: !FamilyHostProduct.isKirOS)
toolbar.install(window)
toolbar.updateMagnet(true)
let identifiers = window.toolbar!.items.map { $0.itemIdentifier.rawValue }
precondition(identifiers.contains("toolbar.permissions") == !FamilyHostProduct.isKirOS)
toolbar.updatePanels(sidebar: (true, true), inspector: (false, true),
    terminal: FamilyHostProduct.isKirOS)
for item in window.toolbar!.items where item.itemIdentifier.rawValue.hasPrefix("toolbar.") {
    if let button = item.view as? NSButton {
        button.performClick(nil)
    } else {
        precondition(NSApp.sendAction(item.action!, to: item.target, from: item))
    }
}
precondition(delegate.actions == (
    FamilyHostProduct.isKirOS ? ["magnet"] : ["magnet", "permissions"])
    + ["settings", "sidebar", "inspector"])
toolbar.updateMagnet(true)
var destinations: [String] = []
header.navigation.onOpen = { destinations.append($0) }
header.navigation.onOpenKirOS = { destinations.append("kiros"); return true }
for button in header.navigation.arrangedSubviews.compactMap({$0 as? NSButton}) {
    button.performClick(nil) }
precondition(destinations == FamilyProducts.ids)

window.center()
window.orderFrontRegardless()
defer { window.close() }
for width in [1440,820,1025] {
    window.setContentSize(NSSize(width: width, height: 100))
    window.center()
    RunLoop.main.run(until: Date().addingTimeInterval(0.45))
    do {
        for icon in header.products.arrangedSubviews {
            let isUpdate = (simulateSync && icon.identifier?.rawValue == FamilyHostProduct.id) ||
                simulateUpdate && icon.identifier?.rawValue == "threaddesk" &&
                familyProductBundleInstalled(URL(fileURLWithPath: "/Applications/ThreadDesk.app"),
                                             expectedID: FamilyNativePort.bundles["threaddesk"]!)
            precondition(icon.toolTip?.contains(L("family.updateAvailable")) == isUpdate)
            let border = icon.layer!.sublayers!.first { $0.name == "installationStatus" }!
            precondition(border.frame.size == NSSize(width: 36, height: 36))
            precondition(border.borderWidth == 2 &&
                border.frame.midX == icon.bounds.midX && border.frame.midY == icon.bounds.midY)
            let pulse = border.animation(forKey: "updatePulse") as? CABasicAnimation
            precondition((pulse != nil) == (isUpdate &&
                !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion))
            precondition(pulse == nil || pulse?.keyPath == "borderColor")
        }
    }
    if width == 820, simulateUpdate,
       let icon = header.products.arrangedSubviews[1] as? FamilyInstallIcon,
       icon.toolTip?.contains(L("family.updateAvailable")) == true {
        let event = NSEvent.mouseEvent(with: .leftMouseDown, location: .zero, modifierFlags: [],
            timestamp: 0, windowNumber: window.windowNumber, context: nil,
                eventNumber: 2, clickCount: 2, pressure: 1)!
        var cancelled = false
        let cancel = Timer(timeInterval: 0.1, repeats: false) { _ in
            precondition(NSApp.modalWindow != nil)
            cancelled = true
            NSApp.stopModal(withCode: .alertFirstButtonReturn)
        }
        RunLoop.main.add(cancel, forMode: .modalPanel)
        icon.mouseDown(with: event)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        precondition(cancelled && icon.toolTip?.contains(L("family.updateAvailable")) == true)
    }
    do {
        precondition((header.identity.versionLabel.textColor == .systemOrange) == simulateSync)
        precondition(header.identity.versionLabel.stringValue == FamilyHostProduct.version)
        if simulateSync {
            header.products.showSync(for: "threaddesk")
            RunLoop.main.run(until: Date().addingTimeInterval(0.36))
        }
    }
    precondition(abs(header.products.frame.midX - header.bounds.midX) < 0.5)
    precondition(abs(header.navigation.frame.midX - header.bounds.midX) < 0.5)
    precondition(header.navigation.arrangedSubviews.count == 6)
    let selected = header.navigation.arrangedSubviews.compactMap { $0 as? CompactActionButton }
        .filter { $0.selectedBorder != nil }.map { $0.title }
    precondition(selected == [FamilyHostProduct.title])
    let previousFrame = header.products.frame
    header.showDetail("Test")
    header.layoutSubtreeIfNeeded()
    precondition(header.detail.toolTip == "Test" && header.products.frame == previousFrame)
    header.showDetail("")
    precondition(header.detail.toolTip == nil)
    let magnet = toolbar.magnetButton!
    let delta = magnet.convert(magnet.bounds, to: nil).midX - window.frame.width/2
    precondition(header.identity.service.restartButton.isHidden == FamilyHostProduct.isKirOS)
    precondition(!header.identity.service.statusDot.isHidden)
    precondition(!header.identity.service.serverDot.isHidden)
    precondition(header.identity.service.serverDot.toolTip?.contains("Server") == true)
    precondition(!header.identity.frame.intersects(header.products.frame))
    let label = header.identity.versionLabel
    let mark = header.identity.wordmark.frame
    print(window.title, width, label.stringValue, "delta", delta, mark, label.frame)
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    proc.arguments = ["-xo","-l",String(window.windowNumber),
                      CommandLine.arguments[2] + "/" + window.title + "-" + String(width) + ".png"]
    try proc.run()
    proc.waitUntilExit()
    precondition(proc.terminationStatus == 0 && !label.isHidden && !label.stringValue.isEmpty)
    if simulateUpdate,
       let icon = header.products.arrangedSubviews[1] as? FamilyInstallIcon,
       icon.toolTip?.contains(L("family.updateAvailable")) == true {
        let screenshot = NSBitmapImageRep(data:
            try Data(contentsOf: URL(fileURLWithPath: proc.arguments!.last!)))!
        let scale = CGFloat(screenshot.pixelsWide) / window.frame.width
        let center = icon.convert(NSPoint(x: icon.bounds.midX, y: icon.bounds.midY), to: nil)
        let x = Int(center.x * scale)
        let y = screenshot.pixelsHigh - Int((center.y + 17) * scale)
        let pixel = screenshot.colorAt(x: x, y: y)!.usingColorSpace(.sRGB)!
        precondition(pixel.redComponent > 0.85 && pixel.blueComponent < 0.5)
    }
    precondition(label.frame.minX == mark.minX && label.frame.minY == mark.maxY + 1)
    precondition(header.identity.frame.maxY <= header.navigation.frame.minY)
    precondition(abs(delta) <= 0.5)
}
"""
    )
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "main.swift"
        source.write_text(code)
        binary = Path(work) / "header"
        files = [
            "FamilyProductStatus",
            "FamilyHeaderNotice",
            "FamilyServiceControls",
            "FamilyProductNavigation",
            "FamilyWindowToolbar",
            "FamilyVersionLabel",
            "FamilySyncActivity",
            "FamilyIconInstaller",
            "FamilyHeaderIdentity",
            "FamilyComponents",
            "FamilyViewSupport",
            "FamilyWindowMagnet",
        ]
        subprocess.run(
            [
                "xcrun",
                "swiftc",
                "-swift-version",
                "5",
                "-whole-module-optimization",
                source,
                *(desktop / (f + ".swift") for f in files),
                "-o",
                binary,
            ],
            check=True,
        )
        for bundle in args.bundles:
            flags = ["--simulate-update"] if args.simulate_update else []
            if args.simulate_sync:
                flags.append("--simulate-sync")
            subprocess.run([binary, bundle.resolve(), args.output.resolve(), *flags], check=True)


if __name__ == "__main__":
    main()
