import AppKit
import WebKit

private func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

private func check(_ condition: @autoclosure () -> Bool, _ message: String) {
    if !condition() { fail(message) }
}

@main
struct TestShowboxTabs {
    static func main() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        FamilyLocalization.choose("de")
        ShowboxTabsController.suppressLoading = true
        let suite = "ShowboxTabsFixture-\(UUID().uuidString)"
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }

        // Panel page rule: only the panel page on the panel origin.
        let ok = FamilyShowbox.panelURL(app: "kirabridge", side: .links, language: "en", theme: "light")
        check(FamilyShowbox.isPanelURL(ok), "panel URL not accepted")
        check(ok?.absoluteString.contains("app=kirabridge") == true
              && ok?.absoluteString.contains("seite=links") == true
              && ok?.absoluteString.contains("lang=en") == true
              && ok?.absoluteString.contains("theme=light") == true, "panel query: \(String(describing: ok))")
        for bad in ["http://127.0.0.1:8766/showbox-panel", "http://localhost:8766/", "https://localhost:8766/showbox-panel",
                    "http://localhost:9999/showbox-panel", "http://example.com/showbox-panel", "file:///showbox-panel"] {
            check(!FamilyShowbox.isPanelURL(URL(string: bad)), "must refuse \(bad)")
        }
        check(!FamilyShowbox.isPanelURL(nil), "nil must be refused")
        check(FamilyShowbox.isFamilySource(URL(string: "https://github.com/landjunge/KirOS/pull/59")), "news source")
        for bad in ["http://github.com/landjunge/KirOS", "https://github.com/other/x", "https://u@github.com/landjunge/x"] {
            check(!FamilyShowbox.isFamilySource(URL(string: bad)), "must not open \(bad)")
        }

        let regular = NSViewController()
        regular.view = NSView(frame: NSRect(x: 0, y: 0, width: 292, height: 600))
        let box = ShowboxTabsController(side: .links, content: regular, regularTitleKey: "family.agents", preferences: prefs)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 292, height: 600),
                              styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        let host = window.contentView!
        host.addSubview(box.view)
        box.view.frame = host.bounds
        box.view.layoutSubtreeIfNeeded()

        // First visit starts the story. Returning to the normal view still works.
        check(box.showboxSelected && box.playerLoaded, "intro selected")
        check(box.tabs.regular.title == "Agenten" && box.tabs.showbox.title == "Showbox", "Bridge labels")
        check(box.tabs.regular.frame.width == 128 && box.tabs.showbox.frame.width == 128, "equal button sizes")
        check(box.tabs.showbox.selectedBorder == Palette.brand, "Bridge accent")
        guard let page = box.view.subviews.compactMap({ $0 as? WKWebView }).first else { fail("missing player") }
        box.webViewWebContentProcessDidTerminate(page)
        box.view.layoutSubtreeIfNeeded()
        guard let retry = box.view.subviews.compactMap({ $0 as? NSButton }).first else { fail("missing retry") }
        check(retry.frame.width > 0 && retry.title.contains("Showbox"), "visible retry")
        retry.performClick(nil)
        check(box.playerLoaded && retry.superview == nil && page.superview == nil, "retry replaces failed player")
        box.webViewWebContentProcessDidTerminate(page)
        check(retry.superview == nil, "ignore stale failure")
        box.tabs.regular.performClick(nil)
        check(box.tabsVisible && !box.showboxSelected && !box.playerLoaded, "default state")
        check(!regular.view.isHidden && regular.view.frame.minY == FamilyLayout.tabBarHeight, "content below tab row: \(regular.view.frame)")
        check(abs(regular.view.frame.height - (600 - FamilyLayout.tabBarHeight)) < 1, "content height")

        // Selecting Showbox loads the player for this app and side and hides the content.
        box.tabs.showbox.performClick(nil)
        check(box.showboxSelected && box.playerLoaded && regular.view.isHidden, "showbox selected")
        check(FamilyShowbox.isPanelURL(box.playerURL), "player URL: \(String(describing: box.playerURL))")
        check(box.playerURL?.absoluteString.contains("app=kirabridge") == true
              && box.playerURL?.absoluteString.contains("seite=links") == true, "player app/side")
        check(prefs.bool(forKey: FamilyShowbox.selectedKey(.links, app: "kirabridge")), "selection stored")

        // KirOS panels use their own campaigns: the player reloads for the other app.
        box.setApp("kiros")
        check(box.playerLoaded && box.playerURL?.absoluteString.contains("app=kiros") == true, "kiros app reload")
        check(box.tabs.regular.title == "Teams" && box.tabs.showbox.selectedBorder == Palette.kirosBrand, "KirOS labels")
        box.tabs.regular.performClick(nil)
        check(!box.playerLoaded && box.tabs.regular.selectedBorder == Palette.kirosBrand, "KirOS left regular")
        box.setApp("kirabridge")
        check(box.playerLoaded && box.tabs.regular.title == "Agenten", "restore Bridge left")
        box.setApp("kiros")
        check(!box.playerLoaded && !box.showboxSelected, "restore KirOS left")
        box.setApp("kirabridge")

        // A collapsed (hidden) column unloads the player; showing it again restores it.
        box.view.isHidden = true
        check(!box.playerLoaded, "hidden column must unload the player")
        box.view.isHidden = false
        check(box.playerLoaded, "visible column must restore the player")

        // Back to the regular tab unloads the player.
        box.select(showbox: false)
        check(!box.playerLoaded && !regular.view.isHidden && !prefs.bool(forKey: FamilyShowbox.selectedKey(.links, app: "kirabridge")), "regular tab")

        // Hiding the tabs removes the row, so the content fills the column; state persists.
        box.select(showbox: true)
        box.setTabsVisible(false)
        box.view.layoutSubtreeIfNeeded()
        check(!box.tabsVisible && !box.showboxSelected && !box.playerLoaded, "tabs hidden state")
        check(regular.view.frame.minY == 0 && abs(regular.view.frame.height - 600) < 1 && !regular.view.isHidden,
              "content must close the gap: \(regular.view.frame)")
        check(prefs.object(forKey: FamilyShowbox.enabledKey(.links, app: "kirabridge")) as? Bool == false, "visibility stored")
        let reopened = ShowboxTabsController(side: .links, content: NSViewController(), regularTitleKey: "family.agents", preferences: prefs)
        check(!reopened.tabsVisible && !reopened.showboxSelected, "reopened keeps hidden tabs")
        let other = ShowboxTabsController(side: .rechts, content: NSViewController(), regularTitleKey: "family.details", preferences: prefs)
        check(other.tabsVisible, "sides are independent")
        box.setTabsVisible(true)
        check(box.tabsVisible && !box.showboxSelected, "tabs shown again")

        // A legacy choice remains the fallback for an untouched workspace.
        prefs.set(false, forKey: FamilyShowbox.selectedKey(.rechts))
        let rightContent = NSViewController()
        rightContent.view = NSView()
        let right = ShowboxTabsController(side: .rechts, content: rightContent, regularTitleKey: "family.details",
                                          preferences: prefs, app: "kiros")
        right.view.frame = host.bounds
        right.view.layoutSubtreeIfNeeded()
        check(!right.showboxSelected && right.tabs.regular.title == "Teamdetails", "legacy right selection")
        right.tabs.showbox.performClick(nil)
        check(right.playerURL?.absoluteString.contains("app=kiros&seite=rechts") == true, "right player")
        FamilyLocalization.choose("en")
        right.localize()
        check(right.tabs.regular.title == "Team details" && right.tabs.showbox.accessibilityLabel() == "Right showbox", "English labels")
        right.setApp("kirabridge")
        check(!right.playerLoaded && right.tabs.regular.title == "Details", "separate legacy choice")
        right.setTabsVisible(false)
        right.setApp("kiros")
        check(right.tabsVisible && right.playerLoaded, "restore independent right visibility")
        box.setApp("kiros")
        check(box.tabsVisible && !box.showboxSelected, "KirOS sides independent")
        box.tabs.showbox.performClick(nil)
        check(box.playerLoaded && right.playerLoaded, "both players")
        box.view.isHidden = true
        check(!box.playerLoaded && right.playerLoaded, "collapse affects one side only")
        box.setApp("kirabridge")
        check(!box.playerLoaded && !box.showboxSelected, "hidden switch")
        box.view.isHidden = false
        check(!box.playerLoaded && !regular.view.isHidden, "restore regular on expand")
        let restored = ShowboxTabsController(side: .rechts, content: NSViewController(), regularTitleKey: "family.details",
                                             preferences: prefs, app: "kiros")
        check(restored.showboxSelected && restored.tabsVisible, "KirOS right persisted")
        check(!prefs.bool(forKey: FamilyShowbox.selectedKey(.rechts)), "legacy preference preserved")

        print("Family Showbox tabs: defaults, selection, app switch, hide/unload, gap-free layout, persistence and URL rule passed")
    }
}
