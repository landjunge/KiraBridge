import AppKit

/// The host positions one row across the window. Products own their controls,
/// targets and selection, including while another product occupies the row.
final class FamilyActionBar: SurfaceView {
    private(set) var controls: NSStackView?

    func show(_ group: NSStackView) {
        guard controls !== group else { return }
        controls?.removeFromSuperview()
        controls = group
        group.translatesAutoresizingMaskIntoConstraints = false
        addSubview(group)
        NSLayoutConstraint.activate([
            group.centerXAnchor.constraint(equalTo: centerXAnchor),
            group.centerYAnchor.constraint(equalTo: centerYAnchor),
            group.widthAnchor.constraint(lessThanOrEqualTo: widthAnchor, constant: -24)
        ])
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        Palette.border.setFill()
        NSRect(x: 0, y: bounds.maxY - 1, width: bounds.width, height: 1).fill()
    }
}
