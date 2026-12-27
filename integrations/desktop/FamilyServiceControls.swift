import AppKit

/// Presentation only. The host owns the restart confirmation and the service operation.
final class FamilyServiceControls: NSView {
    let statusDot = StatusIndicator(frame: .zero)
    let serverDot = StatusIndicator(frame: .zero)
    let macLabel = NSTextField(labelWithString: workspaceText("Lokal", "Local"))
    let serverLabel = NSTextField(labelWithString: "Server")
    let restartButton = NSButton()
    var onRestart: (() -> Void)? {
        didSet {
            restartButton.isHidden = onRestart == nil
            invalidateIntrinsicContentSize()
            needsLayout = true
        }
    }

    init(secondaryColor: NSColor, showsStatus: Bool) {
        super.init(frame: .zero)
        for dot in [statusDot, serverDot] {
            dot.setAccessibilityElement(true)
            dot.setAccessibilityRole(.staticText)
            dot.wantsLayer = true
            dot.isHidden = !showsStatus
            addSubview(dot)
        }
        for label in [macLabel, serverLabel] {
            label.font = .systemFont(ofSize: 10)
            label.textColor = secondaryColor
            label.alignment = .center
            label.isHidden = !showsStatus
            label.setAccessibilityElement(false)
            addSubview(label)
        }
        restartButton.image = NSImage(systemSymbolName: "arrow.clockwise", accessibilityDescription: nil)
        restartButton.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 14, weight: .semibold)
        restartButton.imagePosition = .imageOnly
        restartButton.contentTintColor = secondaryColor
        restartButton.isBordered = false
        restartButton.target = self
        restartButton.action = #selector(restartService)
        restartButton.isHidden = true
        addSubview(restartButton)
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }

    private var indicatorWidth: CGFloat { statusDot.isHidden ? 0 : 74 }
    override var intrinsicContentSize: NSSize {
        NSSize(width: indicatorWidth + (restartButton.isHidden ? 0 : 1.5 + 26), height: 41)
    }

    override func layout() {
        super.layout()
        statusDot.frame = NSRect(x: 6.5, y: 6.5, width: 14.5, height: 15)
        serverDot.frame = statusDot.frame.offsetBy(dx: 39, dy: 0)
        macLabel.frame = NSRect(x: statusDot.frame.midX - 17, y: 28, width: 34, height: 13)
        serverLabel.frame = NSRect(x: serverDot.frame.midX - 20, y: 28, width: 40, height: 13)
        restartButton.frame = NSRect(x: indicatorWidth + 1.5, y: 0, width: 26, height: 28)
    }

    func setRestartTitle(_ title: String) {
        restartButton.toolTip = title
        restartButton.setAccessibilityLabel(title)
    }

    @objc private func restartService() { onRestart?() }

    func setStatus(label: String, color: NSColor, pulsePeriod: TimeInterval?) {
        update(statusDot, caption: macLabel, label: label, color: color, pulsePeriod: pulsePeriod)
    }

    func setServerStatus(label: String, color: NSColor, pulsePeriod: TimeInterval?) {
        update(serverDot, caption: serverLabel, label: label, color: color, pulsePeriod: pulsePeriod)
    }

    private func update(_ statusDot: StatusIndicator, caption: NSTextField, label: String,
                        color: NSColor, pulsePeriod: TimeInterval?) {
        caption.toolTip = label
        statusDot.color = color
        statusDot.toolTip = label
        statusDot.setAccessibilityLabel(label)
        let pulseKey = "serviceActivity"
        guard let period = pulsePeriod, !statusDot.isHidden,
              !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else {
            statusDot.layer?.removeAnimation(forKey: pulseKey)
            return
        }
        // Keep the phase across identical service snapshots.
        if statusDot.layer?.animation(forKey: pulseKey)?.duration != period / 2 {
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1
            pulse.toValue = 0.45
            pulse.duration = period / 2
            pulse.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            statusDot.layer?.add(pulse, forKey: pulseKey)
        }
    }

    final class StatusIndicator: NSView {
        var color = NSColor.clear { didSet { needsDisplay = true } }
        override func draw(_ dirtyRect: NSRect) {
            color.setFill()
            NSBezierPath(ovalIn: bounds).fill()
        }
    }
}
