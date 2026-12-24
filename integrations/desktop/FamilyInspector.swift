// Details for the selected process and entry points to the existing console.
// In the KirOS tab the same column previews KirOS's work results.
import AppKit

final class InspectorViewController: NSViewController {
    var onTerminals: (() -> Void)?
    var onSettings: (() -> Void)?
    private var agent: AgentInfo?
    private var context: AgentContext?
    private var stale = false
    private let staleNotice = wrapping("")
    private var heading: NSTextField!, subtitle: NSTextField!
    private var keys: [NSTextField] = [], values: [NSTextField] = []
    private var advanced: NSButton!, settings: NSButton!
    private let kiros = KirOSPreviewView(frame: .zero)
    private(set) var showsKirOS = false

    override func loadView() {
        let root = LayoutView(); root.color = Palette.surface; view = root
        heading = label("family.details", size: 18, weight: .semibold)
        subtitle = wrapping(L("inspector.none"))
        root.addSubview(heading); root.addSubview(subtitle); root.addSubview(staleNotice)
        for _ in 0..<8 {
            let k = NSTextField(labelWithString: ""), v = NSTextField(labelWithString: "")
            k.font = .systemFont(ofSize: 11); k.textColor = Palette.muted
            v.font = .systemFont(ofSize: 12); v.textColor = Palette.accent
            v.lineBreakMode = .byTruncatingTail
            root.addSubview(k); root.addSubview(v); keys.append(k); values.append(v)
        }
        advanced = compactButton(L("inspector.terminals"), target: self, action: #selector(terminalsPressed), symbol: "terminal")
        root.addSubview(advanced)
        settings = compactButton(L("inspector.settings"), target: self, action: #selector(settingsPressed), symbol: "gearshape")
        root.addSubview(settings)
        kiros.isHidden = true
        root.addSubview(kiros)
        root.arrange = { [weak self] r in self?.arrange(r) }
        render()
    }

    /// The KirOS tab shows the work results of the KirOS session instead of agent details.
    func showKirOS(_ folder: URL?, team: KirOSTeam?, member: KirOSMember?, visible: Bool) {
        guard isViewLoaded else { return }
        showsKirOS = visible
        for view in view.subviews where view !== kiros { view.isHidden = visible }
        if !visible { staleNotice.isHidden = !stale || agent == nil }
        kiros.isHidden = !visible
        if visible { kiros.show(folder: folder, team: team, member: member) } else { kiros.stop() }
        view.needsLayout = true
    }

    private func arrange(_ r: NSRect) {
        kiros.frame = r
        let pad = FamilyLayout.pad, w = max(0, r.width - 2 * pad)
        heading.frame = NSRect(x: pad, y: 16, width: w, height: 24)
        subtitle.frame = NSRect(x: pad, y: 46, width: w, height: 18)
        staleNotice.frame = NSRect(x: pad, y: 69, width: w, height: 34)
        var y: CGFloat = staleNotice.isHidden ? 76 : 107
        let keyWidth = min(w * 0.56, max(80, keys.map(\.fittingSize.width).max() ?? 0))
        for i in keys.indices {
            keys[i].frame = NSRect(x: pad, y: y, width: keyWidth, height: 17)
            values[i].frame = NSRect(x: pad + keyWidth + 8, y: y, width: max(0, w - keyWidth - 8), height: 17)
            if !keys[i].stringValue.isEmpty { y += FamilyLayout.rowHeight }
        }
        let h = FamilyLayout.buttonHeight
        advanced.frame = NSRect(x: pad, y: max(y + h + 8, r.height - h - pad), width: w, height: h)
        settings.frame = NSRect(x: pad, y: advanced.frame.minY - h - 8, width: w, height: h)
    }

    func show(_ agent: AgentInfo?, context: AgentContext? = nil, stale: Bool) {
        self.agent = agent
        self.context = context
        self.stale = stale
        render()
    }

    private func render() {
        guard isViewLoaded else { return }
        let a = agent
        subtitle.stringValue = a?.name ?? L("inspector.none")
        staleNotice.stringValue = L("center.stale")
        staleNotice.isHidden = !stale || a == nil || showsKirOS
        var rows: [(String, String)] = a.map {
            [("inspector.state", $0.stateText), ("inspector.model", $0.model.isEmpty ? "—" : $0.model),
             ("inspector.kind", $0.kindText), ("inspector.version", $0.version.isEmpty ? "—" : $0.version)]
        } ?? []
        if a != nil, let c = context {
            rows += [("inspector.effort", c.effort),
                     ("inspector.role", c.role.isEmpty ? "" : L("inspector.role." + c.role)),
                     ("inspector.session", c.session), ("inspector.host", c.host)].filter { !$0.1.isEmpty }
        }
        for i in keys.indices {
            keys[i].stringValue = i < rows.count ? L(rows[i].0) : ""
            values[i].stringValue = i < rows.count ? rows[i].1 : ""
            values[i].toolTip = i < rows.count ? rows[i].1 : nil
        }
        // Only a selected agent has settings and rights to show.
        settings.isHidden = a == nil || showsKirOS
        view.needsLayout = true
    }
    @objc private func terminalsPressed() { onTerminals?() }
    @objc private func settingsPressed() { onSettings?() }
    func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("family.details")
        kiros.localize()
        advanced.title = L("inspector.terminals")
        settings.title = L("inspector.settings")
        settings.toolTip = settings.title
        advanced.toolTip = advanced.title
        advanced.image?.accessibilityDescription = advanced.title
        render()
    }
}
