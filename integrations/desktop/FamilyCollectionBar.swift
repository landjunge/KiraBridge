import AppKit

enum FamilyWorkArea: String, CaseIterable {
    case threaddesk, vault = "4allpass", tollgate, authority = "agent-authority"

    var title: String {
        switch self {
        case .threaddesk: return "ThreadDesk"
        case .vault: return "4AllPass"
        case .tollgate: return "TollGate"
        case .authority: return "Agent Authority"
        }
    }

    var accent: NSColor {
        switch self {
        case .threaddesk: return Palette.adaptive("b49af4", "6948a5")
        case .vault: return Palette.adaptive("62d6d3", "176c69")
        case .tollgate: return Palette.hex("e77745")
        case .authority: return Palette.hex("3b78fc")
        }
    }
}

enum FamilyCollection: String, CaseIterable {
    case k1 = "K1", k2 = "K2", k3 = "K3"
}

final class FamilyCollectionBar: LayoutView {
    private let workspace: FamilyWorkArea
    private let preferences: UserDefaults?
    private let onSelect: (FamilyCollection) -> Void
    private let onOpenOriginal: () -> Void
    private let segments = NSSegmentedControl()
    private let choose = NSPopUpButton(frame: .zero, pullsDown: true)
    private let original = NSButton()
    private let rule = SurfaceView(frame: .zero)
    private(set) var collections: [FamilyCollection]
    private(set) var selected: FamilyCollection
    private var key: String { "family.collections." + workspace.rawValue }

    init(workspace: FamilyWorkArea, preferences: UserDefaults?,
         onSelect: @escaping (FamilyCollection) -> Void, onOpenOriginal: @escaping () -> Void) {
        self.workspace = workspace
        self.preferences = preferences
        self.onSelect = onSelect
        self.onOpenOriginal = onOpenOriginal
        let saved = preferences?.dictionary(forKey: "family.collections." + workspace.rawValue)
        let codes = (saved?["visible"] as? [String]) ?? []
        let visible = FamilyCollection.allCases.filter { codes.contains($0.rawValue) }
        let available = visible.isEmpty ? FamilyCollection.allCases : visible
        collections = available
        let previous = (saved?["active"] as? String).flatMap(FamilyCollection.init(rawValue:))
        selected = previous.flatMap { available.contains($0) ? $0 : nil } ?? available[0]
        super.init(frame: .zero)
        color = Palette.background
        rule.color = Palette.border
        segments.controlSize = .small
        segments.segmentStyle = .rounded
        segments.trackingMode = .selectOne
        segments.selectedSegmentBezelColor = workspace.accent
        segments.target = self
        segments.action = #selector(selectSegment)
        choose.controlSize = .small
        original.controlSize = .small
        original.bezelStyle = .rounded
        original.target = self
        original.action = #selector(openOriginal)
        for view in [segments, choose, original, rule] as [NSView] { addSubview(view) }
        arrange = { [weak self] frame in self?.place(frame) }
        localize()
    }

    required init?(coder: NSCoder) { nil }

    func activate() { onSelect(selected) }

    func localize() {
        segments.setAccessibilityLabel(workspace.title + " · " + workspaceText("Sammlungen", "Collections"))
        if workspace == .threaddesk {
            original.title = workspaceText("ThreadDesk öffnen", "Open ThreadDesk")
            original.setAccessibilityLabel(original.title)
        } else {
            original.title = workspaceText("Original öffnen", "Open original")
            original.setAccessibilityLabel(original.title + " · " + workspace.title)
        }
        render()
    }

    private func place(_ frame: NSRect) {
        let width = CGFloat(collections.count) * 52
        let y = (frame.height - FamilyLayout.fieldHeight) / 2
        segments.frame = NSRect(x: frame.midX - width / 2, y: y, width: width,
                                height: FamilyLayout.fieldHeight)
        choose.frame = NSRect(x: 12, y: y, width: 140, height: FamilyLayout.fieldHeight)
        original.frame = NSRect(x: frame.maxX - 142, y: y, width: 130, height: FamilyLayout.fieldHeight)
        rule.frame = NSRect(x: 0, y: frame.height - 1, width: frame.width, height: 1)
    }

    private func render() {
        segments.segmentCount = collections.count
        for (index, collection) in collections.enumerated() {
            segments.setLabel(collection.rawValue, forSegment: index)
            segments.setWidth(52, forSegment: index)
        }
        segments.selectedSegment = collections.firstIndex(of: selected) ?? 0
        choose.removeAllItems()
        choose.addItem(withTitle: workspaceText("Tabs wählen", "Choose tabs"))
        choose.setAccessibilityLabel(choose.item(at: 0)?.title)
        choose.menu?.autoenablesItems = false
        for (index, collection) in FamilyCollection.allCases.enumerated() {
            let item = NSMenuItem(title: collection.rawValue, action: #selector(toggle(_:)), keyEquivalent: "")
            item.target = self
            item.tag = index
            item.state = collections.contains(collection) ? .on : .off
            item.isEnabled = item.state == .off || collections.count > 1
            choose.menu?.addItem(item)
        }
        needsLayout = true
    }

    @objc private func selectSegment() {
        guard collections.indices.contains(segments.selectedSegment) else { return }
        let next = collections[segments.selectedSegment]
        guard next != selected else { return }
        selected = next
        persist()
        activate()
    }

    @objc private func toggle(_ item: NSMenuItem) {
        guard FamilyCollection.allCases.indices.contains(item.tag) else { return }
        let collection = FamilyCollection.allCases[item.tag]
        if collections.contains(collection) {
            guard collections.count > 1 else { return }
            collections.removeAll { $0 == collection }
        } else {
            collections = FamilyCollection.allCases.filter { $0 == collection || collections.contains($0) }
        }
        let previous = selected
        if !collections.contains(selected) { selected = collections[0] }
        persist()
        render()
        if previous != selected { activate() }
    }

    private func persist() {
        preferences?.set(["visible": collections.map(\.rawValue), "active": selected.rawValue], forKey: key)
    }

    @objc private func openOriginal() { onOpenOriginal() }
}
