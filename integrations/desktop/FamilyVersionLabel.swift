import AppKit

/// The displayed release always belongs to the host. A newer release changes
/// the color and accessibility help without replacing the current version.
final class FamilyVersionLabel: NSTextField {
    private var normalColor = NSColor.secondaryLabelColor

    convenience init(version: String?, secondaryColor: NSColor) {
        self.init(labelWithString: version ?? "")
        normalColor = secondaryColor
        font = .systemFont(ofSize: 11)
        lineBreakMode = .byTruncatingTail
        isHidden = version == nil
        setAccessibilityIdentifier("family.product.version")
        setUpdateHint(nil)
    }

    func setUpdateHint(_ hint: String?) {
        textColor = hint == nil ? normalColor : .systemOrange
        toolTip = hint.map { stringValue + " · " + $0 } ?? stringValue
        setAccessibilityHelp(toolTip)
    }
}
