// Compact native components, measurements taken 1:1 from Agent Authority
// (native/macos Theme.swift / Controllers.swift). One source for all sizes:
// The center stays readable when narrow windows temporarily fold side panels.
import AppKit

enum FamilyLayout {
    // Columns (NSSplitViewController)
    static let sidePanelWidth: CGFloat = 292
    static let mainMin: CGFloat = 670
    static let minWindowWidth: CGFloat = 820
    static let minWindowHeight: CGFloat = 600
    static let headerHeight: CGFloat = 100
    static let headerGap: CGFloat = 12
    static let productNameWidth: CGFloat = 110
    static let wordmarkSize: CGFloat = 28
    static let tabBarHeight: CGFloat = 34

    /// Startup content size of the primary window (Build 4 reference): the requested size,
    /// widened so both side panels fit next to the center, bounded by the usable display area.
    static func startupSize(requested: NSSize, available: NSSize, divider: CGFloat,
                            panelWidth: CGFloat = sidePanelWidth) -> NSSize {
        let bothPanelsWidth = 2 * panelWidth + mainMin + 2 * divider
        return NSSize(width: min(available.width, max(requested.width, bothPanelsWidth)),
                      height: min(available.height, requested.height))
    }
    // Controls
    static let buttonHeight: CGFloat = 28, fieldHeight: CGFloat = 25
    static let rowHeight: CGFloat = 29, rowPitch: CGFloat = 34
    static let pad: CGFloat = 16
}

/// Shared center column. The split view owns its size, the product owns
/// its content. Web content applies the same insets inside its scroll view.
final class FamilyMainFrame: LayoutView {
    static let horizontal = FamilyLayout.pad
    static let vertical: CGFloat = 12

    override init(frame: NSRect) {
        super.init(frame: frame)
        color = Palette.surface
    }

    required init?(coder: NSCoder) { nil }

    func pinContent(_ child: NSView) {
        child.translatesAutoresizingMaskIntoConstraints = false
        addSubview(child)
        NSLayoutConstraint.activate([
            child.leadingAnchor.constraint(equalTo: leadingAnchor, constant: Self.horizontal),
            child.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -Self.horizontal),
            child.topAnchor.constraint(equalTo: topAnchor, constant: Self.vertical),
            child.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -Self.vertical)
        ])
    }
}

/// Center a wrapped message and the actions supplied by the owning product.
final class FamilyMainNotice: SurfaceView {
    let label = wrapping("", size: 13)
    private let actions: [NSButton]

    init(message: String, actions: [NSButton]) {
        self.actions = actions
        super.init(frame: .zero)
        label.alignment = .center
        label.stringValue = message
        addSubview(label)
        for button in actions {
            button.imageHugsTitle = true
            addSubview(button)
        }
    }

    required init?(coder: NSCoder) { nil }

    func update(message: String, failed: Bool, allowsRetry: Bool) {
        label.stringValue = message
        label.textColor = failed ? Palette.risk : Palette.muted
        actions.forEach { $0.isHidden = !allowsRetry }
        needsLayout = true
    }

    override func layout() {
        super.layout()
        let width = min(420, max(0, bounds.width - 2 * FamilyMainFrame.horizontal))
        guard width > 0 else { return }
        let text = NSRect(x: 0, y: 0, width: width, height: .greatestFiniteMagnitude)
        let height = max(18, ceil(label.cell?.cellSize(forBounds: text).height ?? 18))
        let visible = actions.filter { !$0.isHidden }
        let pitch = FamilyLayout.buttonHeight + 10
        let total = height + CGFloat(visible.count) * pitch
        label.frame = NSRect(x: floor((bounds.width - width) / 2), y: max(0, floor((bounds.height - total) / 2)),
                             width: width, height: height)
        for (index, button) in visible.enumerated() {
            let w = min(width, max(120, ceil(button.fittingSize.width) + 24))
            button.frame = NSRect(x: floor((bounds.width - w) / 2), y: label.frame.maxY + 10 + CGFloat(index) * pitch,
                                  width: w, height: FamilyLayout.buttonHeight)
        }
    }
}

final class CompactActionButton: NSButton {
    var selectedBorder: NSColor? { didSet { needsDisplay = true } }
    private var hovering = false
    private var hoverArea: NSTrackingArea?
    fileprivate static let normal = Palette.adaptive("25282e", "dce1e8")
    private static let hover = Palette.adaptive("353940", "c3cad4")
    fileprivate static let outline = Palette.adaptive("808996", "687381")
    private static let focus = Palette.adaptive("edf0f4", "174ea6")

    override func draw(_ dirtyRect: NSRect) {
        let bezel = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 5, yRadius: 5)
        let fill = isEnabled && (hovering || cell?.isHighlighted == true) ? Self.hover : Self.normal
        (isEnabled ? fill : fill.withAlphaComponent(0.45)).setFill()
        bezel.fill()
        let outline = isEnabled ? Self.outline : Self.outline.withAlphaComponent(0.45)
        (selectedBorder?.withAlphaComponent(0.5) ?? outline).setStroke()
        bezel.stroke()
        if image != nil, imagePosition == .imageLeading, !title.isEmpty, let cell {
            let inset = min(8, max(0, (bounds.width - cell.cellSize.width) / 2))
            cell.drawInterior(withFrame: bounds.insetBy(dx: inset, dy: 0), in: self)
        } else {
            super.draw(dirtyRect)
        }
        if isEnabled && window?.firstResponder === self {
            Self.focus.setStroke()
            let ring = NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: 4, yRadius: 4)
            ring.lineWidth = 2; ring.stroke()
        }
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let hoverArea { removeTrackingArea(hoverArea) }
        let area = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .inVisibleRect, .activeInKeyWindow],
                                  owner: self, userInfo: nil)
        addTrackingArea(area); hoverArea = area
    }
    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }
    override func becomeFirstResponder() -> Bool { needsDisplay = true; return super.becomeFirstResponder() }
    override func resignFirstResponder() -> Bool { needsDisplay = true; return super.resignFirstResponder() }
}

/// Compact command shared by the native status, header and inspector surfaces.
func compactButton(_ title: String, target: AnyObject?, action: Selector, symbol: String? = nil) -> NSButton {
    let b = CompactActionButton(title: title, target: target, action: action)
    b.isBordered = false
    b.controlSize = .small
    b.font = .systemFont(ofSize: 12, weight: .medium)
    b.focusRingType = .none
    if let symbol {
        b.image = NSImage(systemSymbolName: symbol, accessibilityDescription: title)
        b.imagePosition = .imageLeading
    }
    b.toolTip = title
    return b
}


/// Equal-width text segments keep AppKit tracking, keyboard and accessibility.
/// Draw only the selection outline in the workspace accent.
final class FamilyActionSegments: NSSegmentedControl {
    override func draw(_ dirtyRect: NSRect) {
        guard segmentCount > 0 else { return }
        let width = bounds.width / CGFloat(segmentCount)
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 12, weight: .medium),
            .foregroundColor: isEnabled ? NSColor.labelColor : NSColor.disabledControlTextColor
        ]
        for index in 0..<segmentCount {
            let frame = NSRect(x: CGFloat(index) * width, y: 0, width: width, height: bounds.height)
            let path = NSBezierPath(roundedRect: frame.insetBy(dx: 2, dy: 0.5), xRadius: 5, yRadius: 5)
            CompactActionButton.normal.setFill()
            path.fill()
            let accent = isSelected(forSegment: index) ? selectedSegmentBezelColor : nil
            (accent?.withAlphaComponent(0.5) ?? CompactActionButton.outline).setStroke()
            path.stroke()
            let text = NSAttributedString(string: label(forSegment: index) ?? "", attributes: attributes)
            let size = text.size()
            text.draw(at: NSPoint(x: frame.midX - size.width / 2, y: frame.midY - size.height / 2))
        }
    }
}
