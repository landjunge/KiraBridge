import AppKit

/// AppKit-only identity block. The host supplies branding, localized text and service actions.
final class FamilyHeaderIdentity: NSView {
    let wordmark: FamilyWordmark
    let versionLabel: FamilyVersionLabel
    let service: FamilyServiceControls

    init(title: NSAttributedString, outline: NSAttributedString? = nil, version: String?, secondaryColor: NSColor, showsStatus: Bool) {
        wordmark = FamilyWordmark(title: title, outline: outline)
        versionLabel = FamilyVersionLabel(version: version, secondaryColor: secondaryColor)
        service = FamilyServiceControls(secondaryColor: secondaryColor, showsStatus: showsStatus)
        super.init(frame: .zero)
        [wordmark, versionLabel, service].forEach { addSubview($0) }
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }

    override var intrinsicContentSize: NSSize {
        let mark = wordmark.intrinsicContentSize
        let width = mark.width + service.intrinsicContentSize.width
        return NSSize(width: max(width, versionLabel.isHidden ? 0 : 136),
                      height: mark.height + (versionLabel.isHidden ? 0 : 15))
    }

    override func layout() {
        super.layout()
        let mark = wordmark.intrinsicContentSize
        wordmark.frame = NSRect(origin: .zero, size: mark)
        versionLabel.frame = NSRect(x: 0, y: wordmark.frame.maxY + 1,
                                    width: max(mark.width, 136), height: 14)
        // Keep the indicator aligned with the lowercase letters of the 28 pt wordmark.
        service.frame = NSRect(origin: NSPoint(x: mark.width, y: 5.5), size: service.intrinsicContentSize)
    }
}

final class FamilyWordmark: NSView {
    private let title: NSAttributedString

    private let outline: NSAttributedString?

    init(title: NSAttributedString, outline: NSAttributedString? = nil) {
        self.outline = outline
        self.title = NSAttributedString(attributedString: title)
        super.init(frame: .zero)
        setAccessibilityElement(true)
        setAccessibilityRole(.staticText)
        setAccessibilityLabel(title.string)
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }
    override var intrinsicContentSize: NSSize {
        let size = title.size()
        return NSSize(width: ceil(size.width), height: ceil(size.height))
    }

    override func draw(_ dirtyRect: NSRect) {
        outline?.draw(at: .zero)
        title.draw(at: .zero)
    }
}
