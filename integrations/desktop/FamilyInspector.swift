// Details for the selected process and entry points to the existing console.
import AppKit

final class InspectorViewController: NSViewController {
    var onPermissions: (() -> Void)?
    var onTerminals: (() -> Void)?
    private var agent: AgentInfo?
    private var context: AgentContext?
    private var stale = false
    private let staleNotice = wrapping("")
    private var heading: NSTextField!, subtitle: NSTextField!
    private var keys: [NSTextField] = [], values: [NSTextField] = []
    private var permissions: NSButton!, advanced: NSButton!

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
        permissions = compactButton(L("inspector.permissions"), target: self, action: #selector(permissionsPressed), symbol: "lock.shield")
        advanced = compactButton(L("inspector.terminals"), target: self, action: #selector(terminalsPressed), symbol: "terminal")
        root.addSubview(permissions); root.addSubview(advanced)
        root.arrange = { [weak self] r in self?.arrange(r) }
        render()
    }

    private func arrange(_ r: NSRect) {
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
        advanced.frame = NSRect(x: pad, y: max(y, r.height - h - pad), width: w, height: h)
        permissions.frame = NSRect(x: pad, y: max(y, r.height - 2 * h - pad - 8), width: w, height: h)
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
        staleNotice.isHidden = !stale || a == nil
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
        view.needsLayout = true
    }
    func focusActions() { view.window?.makeFirstResponder(permissions) }
    @objc private func permissionsPressed() { onPermissions?() }
    @objc private func terminalsPressed() { onTerminals?() }
    func localize() {
        guard isViewLoaded else { return }
        heading.stringValue = L("family.details")
        permissions.title = L("inspector.permissions"); advanced.title = L("inspector.terminals")
        for button in [permissions!, advanced!] {
            button.toolTip = button.title
            button.image?.accessibilityDescription = button.title
        }
        render()
    }
}
