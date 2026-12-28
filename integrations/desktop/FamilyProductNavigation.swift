import AppKit

/// The ThreadDesk icon shares the name button’s route. Changing workspace must not change the host's version or icon.
final class FamilyProductNavigation: NSStackView {
    private let ids = FamilyProducts.ids
    private let activeProductID: String
    private var selection: String
    private var installed = Set<String>()
    private var buttons: [CompactActionButton] = []
    var onOpen: ((String) -> Void)?
    var onOpenKirOS: (() -> Bool)? { didSet { localize() } }
    var onDetail: ((String) -> Void)?
    var requiredWidth: CGFloat {
        CGFloat(ids.count) * FamilyLayout.productNameWidth + CGFloat(ids.count - 1) * spacing
    }

    init(activeProductID: String = FamilyHostProduct.id) {
        self.activeProductID = activeProductID
        selection = activeProductID
        super.init(frame: .zero)
        orientation = .horizontal
        distribution = .fillEqually
        spacing = ProductHeaderView.targetSpacing
        for index in ids.indices {
            let name = CompactActionButton(title: FamilyProducts.names[index], target: self, action: #selector(openProduct(_:)))
            name.tag = index
            name.isBordered = false
            name.font = .systemFont(ofSize: 12, weight: .medium)
            name.focusRingType = .none
            name.cell?.lineBreakMode = .byTruncatingTail
            addArrangedSubview(name)
            name.heightAnchor.constraint(equalToConstant: FamilyLayout.fieldHeight).isActive = true
            buttons.append(name)
        }
        localize()
    }

    required init?(coder: NSCoder) { nil }

    func updateInstallations(_ ids: Set<String>) {
        guard installed != ids else { return }
        installed = ids
        localize()
    }

    func localize() {
        setAccessibilityLabel(L("family.products"))
        for index in ids.indices {
            let id = ids[index]
            let text = id == "kiros" ? L(onOpenKirOS == nil ? "family.kirosPending" : "family.kirosOpen")
                : FamilyProducts.names[index] + " · " + L(installed.contains(id) ? "family.installed" : "family.notInstalled")
            buttons[index].toolTip = text
            buttons[index].setAccessibilityHelp(text)
        }
        selectProduct(selection)
    }

    func selectProduct(_ id: String) {
        selection = id
        let accent = id == "kiros" ? Palette.kirosBrand : (FamilyWorkArea(rawValue: id)?.accent ?? Palette.brand)
        for index in ids.indices {
            let active = ids[index] == id
            buttons[index].selectedBorder = active ? accent : nil
            buttons[index].setAccessibilityValue(active ? L("family.selected") : nil)
        }
    }

    @objc private func openProduct(_ button: NSButton) {
        guard ids.indices.contains(button.tag) else { return }
        let id = ids[button.tag]
        if id == "kiros" {
            if onOpenKirOS?() == true { return }
            if id == activeProductID, let onOpen {
                onOpen(id)
                return
            }
            onDetail?(L("family.kirosPending"))
        } else {
            onOpen?(id)
        }
    }
}
