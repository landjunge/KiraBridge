import AppKit

/// Full-window footer. Product controllers supply local context and activity.
/// The last observed Family sync remains visible across workspace changes.
final class FamilyStatusBar: SurfaceView {
    static let height: CGFloat = 26
    let context = NSTextField(labelWithString: "")
    let activity = NSTextField(labelWithString: "")
    let sync = NSTextField(labelWithString: "")
    private var lastSync: (product: String, date: Date)?

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.background
        for field in [context, activity, sync] {
            field.font = .systemFont(ofSize: 11, weight: .medium)
            field.textColor = Palette.muted
            field.lineBreakMode = .byTruncatingTail
            field.maximumNumberOfLines = 1
            addSubview(field)
        }
        activity.alignment = .center
        sync.alignment = .right
        sync.lineBreakMode = .byTruncatingHead
    }

    required init?(coder: NSCoder) { nil }

    func display(context title: String, activity text: String, color: NSColor = Palette.muted) {
        context.stringValue = title
        context.toolTip = title.isEmpty ? nil : title
        activity.stringValue = text
        activity.toolTip = text.isEmpty ? nil : text
        activity.textColor = color
    }

    func recordSync(product: String, at date: Date) {
        guard date >= (lastSync?.date ?? .distantPast) else { return }
        lastSync = (product, date)
        localize()
    }

    func localize() {
        guard let lastSync else { return }
        let time = DateFormatter.localizedString(from: lastSync.date, dateStyle: .none, timeStyle: .medium)
        let stamp = DateFormatter.localizedString(from: lastSync.date, dateStyle: .medium, timeStyle: .medium)
        sync.stringValue = "Sync · " + lastSync.product + " · " + time
        sync.toolTip = workspaceText("Letzter beobachteter Sync", "Last observed sync") + " · " + lastSync.product + " · " + stamp
        sync.setAccessibilityLabel(sync.toolTip)
    }

    override func layout() {
        super.layout()
        let pad = FamilyLayout.pad
        let w = max(0, bounds.width - 2 * pad)
        let side = floor(w * 0.30)
        let y = floor((bounds.height - 16) / 2)
        context.frame = NSRect(x: pad, y: y, width: side, height: 16)
        activity.frame = NSRect(x: pad + side + 8, y: y, width: max(0, w - 2 * side - 16), height: 16)
        sync.frame = NSRect(x: bounds.width - pad - side, y: y, width: side, height: 16)
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        Palette.border.setFill()
        NSRect(x: 0, y: 0, width: bounds.width, height: 1).fill()
    }
}
