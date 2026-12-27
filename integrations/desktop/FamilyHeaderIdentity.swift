import AppKit

/// AppKit-only identity block. The host supplies branding, localized text and service actions.
final class FamilyHeaderIdentity: NSView {
    let wordmark: FamilyWordmark
    let versionLabel: NSTextField
    let statusDot = StatusIndicator(frame: .zero)
    let restartButton = NSButton()
    var onRestart: (() -> Void)? {
        didSet {
            restartButton.isHidden = onRestart == nil
            invalidateIntrinsicContentSize()
            needsLayout = true
        }
    }

    init(title: NSAttributedString, version: String?, secondaryColor: NSColor, showsStatus: Bool) {
        wordmark = FamilyWordmark(title: title)
        versionLabel = NSTextField(labelWithString: version ?? "")
        super.init(frame: .zero)
        versionLabel.font = .systemFont(ofSize: 11)
        versionLabel.textColor = secondaryColor
        versionLabel.lineBreakMode = .byTruncatingTail
        versionLabel.isHidden = version == nil
        versionLabel.toolTip = version
        versionLabel.setAccessibilityIdentifier("family.product.version")
        statusDot.setAccessibilityElement(true)
        statusDot.setAccessibilityRole(.staticText)
        statusDot.wantsLayer = true
        restartButton.image = NSImage(systemSymbolName: "arrow.clockwise", accessibilityDescription: nil)
        restartButton.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 14, weight: .semibold)
        restartButton.imagePosition = .imageOnly
        restartButton.contentTintColor = secondaryColor
        restartButton.isBordered = false
        restartButton.target = self
        restartButton.action = #selector(restartService)
        statusDot.isHidden = !showsStatus
        restartButton.isHidden = true
        [wordmark, versionLabel, statusDot, restartButton].forEach { addSubview($0) }
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }

    private var indicatorWidth: CGFloat { statusDot.isHidden ? 0 : 6.5 + 14.5 }
    override var intrinsicContentSize: NSSize {
        let mark = wordmark.intrinsicContentSize
        let controls = indicatorWidth + (restartButton.isHidden ? 0 : 1.5 + 26)
        return NSSize(width: max(mark.width + controls, versionLabel.isHidden ? 0 : 136),
                      height: mark.height + (versionLabel.isHidden ? 0 : 15))
    }

    override func layout() {
        super.layout()
        let mark = wordmark.intrinsicContentSize
        wordmark.frame = NSRect(origin: .zero, size: mark)
        versionLabel.frame = NSRect(x: 0, y: wordmark.frame.maxY + 1,
                                    width: max(mark.width, 136), height: 14)
        // Align both controls with the lowercase letters of the 28 pt wordmark.
        statusDot.frame = NSRect(x: mark.width + 6.5, y: 12, width: 14.5, height: 15)
        restartButton.frame = NSRect(x: mark.width + indicatorWidth + 1.5,
                                     y: statusDot.frame.midY - 14, width: 26, height: 28)
    }

    func setRestartTitle(_ title: String) {
        restartButton.toolTip = title
        restartButton.setAccessibilityLabel(title)
    }

    @objc private func restartService() { onRestart?() }

    func setStatus(label: String, color: NSColor, pulsing: Bool) {
        statusDot.color = color
        statusDot.toolTip = label
        statusDot.setAccessibilityLabel(label)
        let pulseKey = "serviceActivity"
        if !pulsing || NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            statusDot.layer?.removeAnimation(forKey: pulseKey)
        } else if statusDot.layer?.animation(forKey: pulseKey) == nil {
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1
            pulse.toValue = 0.45
            pulse.duration = 0.85
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            statusDot.layer?.add(pulse, forKey: pulseKey)
        }
    }

    final class StatusIndicator: NSView {
        var color = NSColor.clear { didSet { needsDisplay = true } }
        override func draw(_ dirtyRect: NSRect) {
            color.setFill()
            bounds.fill()
        }
    }
}

final class FamilyWordmark: NSView {
    private let title: NSAttributedString

    init(title: NSAttributedString) {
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

    override func draw(_ dirtyRect: NSRect) { title.draw(at: .zero) }
}
