import AppKit

/// The fixed-width message area never shifts the centered product icons.
final class FamilyHeaderNotice: NSTextField {
    convenience init(headerMessage: String) {
        self.init(labelWithString: headerMessage)
        font = .systemFont(ofSize: 11)
        textColor = Palette.muted
        lineBreakMode = .byTruncatingTail
        alignment = .right
    }

    func present(_ text: String) {
        stringValue = text
        toolTip = text.isEmpty ? nil : text
        if !text.isEmpty, let window {
            NSAccessibility.post(element: window, notification: .announcementRequested,
                                 userInfo: [.announcement: text, .priority: NSAccessibilityPriorityLevel.medium.rawValue])
        }
    }
}
