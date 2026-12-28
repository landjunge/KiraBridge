import AppKit

@objc protocol FamilyToolbarActions: AnyObject {
    func toggleMagnet()
    func toggleSidebar()
    func toggleInspector()
    func openConsolePermissions()
    func openConsoleSettings(_ sender: NSButton)
}

/// Host actions stay with the owning window. The common toolbar owns presentation only.
final class FamilyWindowToolbar: NSObject, NSToolbarDelegate {
    private weak var target: FamilyToolbarActions?
    private let showsPermissions: Bool
    private let toolbar = NSToolbar(identifier: "KiraBridgeFamilyToolbar")
    private(set) weak var magnetButton: NSButton?
    private var magnetEnabled: Bool?
    private var previewMode = false

    init(target: FamilyToolbarActions, showsPermissions: Bool) {
        self.target = target
        self.showsPermissions = showsPermissions
        super.init()
    }

    func install(_ window: NSWindow) {
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.centeredItemIdentifier = .init("toolbar.magnet")
        window.toolbar = toolbar
        window.toolbarStyle = .unifiedCompact
        window.titleVisibility = .hidden
    }

    func localize() {
        for item in toolbar.items {
            let title = L(item.itemIdentifier.rawValue)
            item.label = title; item.paletteLabel = title; item.toolTip = title
            item.image?.accessibilityDescription = title
            if let button = item.view as? NSButton {
                button.toolTip = title
                button.setAccessibilityLabel(title)
            }
        }
        syncMagnetButton()
    }

    func updatePanels(sidebar: (visible: Bool, enabled: Bool),
                      inspector: (visible: Bool, enabled: Bool), terminal: Bool) {
        for item in toolbar.items {
            let id = item.itemIdentifier.rawValue
            guard id == "toolbar.sidebar" || id == "toolbar.inspector" else { continue }
            let isSidebar = id == "toolbar.sidebar"
            let panel = isSidebar ? sidebar : inspector
            item.autovalidates = false
            item.isEnabled = panel.enabled
            let key = terminal ? (isSidebar ? "toolbar.kirosSidebar" : "toolbar.kirosInspector") : id
            let title = L(key + (item.isEnabled ? (panel.visible ? "Hide" : "Show") : "Narrow"))
            item.label = title; item.toolTip = title
            item.image?.accessibilityDescription = title
        }
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        let common: [NSToolbarItem.Identifier] = [.flexibleSpace, .init("toolbar.magnet"), .flexibleSpace]
        let permissions: [NSToolbarItem.Identifier] = !showsPermissions ? [] : [.init("toolbar.permissions")]
        return common + permissions + [.init("toolbar.settings"), .init("toolbar.sidebar"), .init("toolbar.inspector")]
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let item = NSToolbarItem(itemIdentifier: id)
        item.label = L(id.rawValue); item.toolTip = L(id.rawValue); item.target = target
        switch id.rawValue {
        case "toolbar.sidebar":
            item.image = NSImage(systemSymbolName: "sidebar.left", accessibilityDescription: item.label)
            item.action = #selector(FamilyToolbarActions.toggleSidebar)
        case "toolbar.magnet":
            let button = NSButton(image: FamilyWindowMagnet.icon, target: target,
                                  action: #selector(FamilyToolbarActions.toggleMagnet))
            button.bezelStyle = .toolbar
            button.setButtonType(.pushOnPushOff)
            magnetButton = button
            item.view = button
            syncMagnetButton()
        case "toolbar.permissions":
            item.image = NSImage(systemSymbolName: "desktopcomputer", accessibilityDescription: item.label)
            item.action = #selector(FamilyToolbarActions.openConsolePermissions)
        case "toolbar.settings":
            let button = NSButton(image: NSImage(systemSymbolName: "gearshape", accessibilityDescription: item.label)
                                  ?? NSImage(), target: target, action: #selector(FamilyToolbarActions.openConsoleSettings(_:)))
            button.bezelStyle = .toolbar
            button.toolTip = item.label
            button.setAccessibilityLabel(item.label)
            item.view = button
        case "toolbar.inspector":
            item.image = NSImage(systemSymbolName: "sidebar.right", accessibilityDescription: item.label)
            item.action = #selector(FamilyToolbarActions.toggleInspector)
        default: return nil
        }
        return item
    }

    func updateMagnet(_ enabled: Bool?, preview: Bool = false) {
        magnetEnabled = enabled
        previewMode = preview
        syncMagnetButton()
    }

    private func syncMagnetButton() {
        guard let button = magnetButton else { return }
        let enabled = magnetEnabled ?? previewMode
        button.isEnabled = magnetEnabled != nil
        button.state = enabled ? .on : .off
        button.contentTintColor = enabled ? Palette.green : .secondaryLabelColor
        button.toolTip = L(button.isEnabled ? (enabled ? "toolbar.magnetOn" : "toolbar.magnetOff")
                                           : "toolbar.magnetUnavailable")
        button.setAccessibilityLabel(L("toolbar.magnet"))
        button.setAccessibilityHelp(button.toolTip)
        button.setAccessibilityValue(L(enabled ? "toolbar.magnetEnabled" : "toolbar.magnetDisabled"))
    }
}
