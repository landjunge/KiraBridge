// Build alongside the desktop SystemBridge sources. Run from the KiraBridge checkout.
// One isolated window, one request/reply per line. No disk images, browser profile or
// global mouse events. A fresh ephemeral WebKit context is used for each homepage.
import AppKit
import QuartzCore
import Vision
import WebKit

private typealias Row = [String: Any]
private struct Failure: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

#if ATLAS_WEB_FLOW
private typealias Site = OfflineFlow
#else
private enum Site: String {
    case github, kleinanzeigen, lapstore, telegram
    var host: String {
        switch self {
        case .telegram: return "telegram.org"
        case .github: return "docs.github.com"
        case .kleinanzeigen: return "www.kleinanzeigen.de"
        case .lapstore: return "www.lapstore.de"
        }
    }
    var resource: String { self == .github ? "/en" : "/" }
    var url: URL { URL(string: "https://\(host)\(resource)")! }
    // A fixed visual search strip, independent of the page's DOM/layout measurements.
    var strip: CGFloat {
        switch self {
        case .telegram: return 100
        case .github: return 144
        case .kleinanzeigen: return 148
        case .lapstore: return 160
        }
    }
    var styleHosts: String {
        switch self {
        case .telegram: return #"telegram\.org"#
        case .github: return #"docs\.github\.com"#
        case .kleinanzeigen: return #"[a-z0-9-]+\.kleinanzeigen\.de"#
        case .lapstore: return #"[a-z0-9-]+\.lapstore\.de"#
        }
    }
}

#endif

private final class Panel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

private func ownWindow(_ id: CGWindowID) throws -> Row? {
    guard id != kCGNullWindowID,
          let rows = CGWindowListCopyWindowInfo(.optionIncludingWindow, id) as? [Row] else {
        throw Failure("Window Server unavailable")
    }
    guard let row = rows.first else { return nil }
    guard rows.count == 1, (row[kCGWindowNumber as String] as? NSNumber)?.uint32Value == id,
          (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == getpid() else {
        throw Failure("Window identity changed")
    }
    return row
}

private func visibleWindow(_ id: CGWindowID) throws -> Row {
    guard let row = try ownWindow(id), row[kCGWindowIsOnscreen as String] as? Bool == true else {
        throw Failure("Panel not visible")
    }
    return row
}

private func bounds(_ id: CGWindowID) throws -> CGRect {
    guard let raw = try visibleWindow(id)[kCGWindowBounds as String] as? Row,
          let frame = CGRect(dictionaryRepresentation: raw as CFDictionary),
          !frame.isEmpty else { throw Failure("Missing window bounds") }
    return frame
}

private func visual(_ id: CGWindowID, strip: CGFloat) throws -> Row {
    let start = CACurrentMediaTime()
    let frame = try bounds(id)
    let top = CGRect(origin: frame.origin, size: CGSize(width: frame.width, height: strip))
    guard let image = CGWindowListCreateImage(top, .optionIncludingWindow, id,
                                              [.boundsIgnoreFraming, .bestResolution]),
          image.width > 0, image.height > 0,
          abs(CGFloat(image.width) / CGFloat(image.height) - top.width / strip) < 0.1 else {
        throw Failure("Cannot capture the panel header")
    }
    let captured = CACurrentMediaTime()
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US", "de-DE"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    var words: [Row] = []
    for observation in request.results ?? [] {
        guard let candidate = observation.topCandidates(1).first else { continue }
        // Vision can combine adjacent menu items into a single line.
        let text = candidate.string
        text.enumerateSubstrings(in: text.startIndex..., options: .byWords) { word, range, _, _ in
            guard let word, word.count <= 64,
                  let box = try? candidate.boundingBox(for: range)?.boundingBox else { return }
            let center = [top.minX + box.midX * top.width, top.minY + (1 - box.midY) * strip]
            words.append(["text": word, "center": center])
        }
    }
    guard try bounds(id) == frame else { throw Failure("Frame changed during OCR") }
    return ["words": words, "capture_ms": (captured - start) * 1000,
            "ocr_ms": (CACurrentMediaTime() - captured) * 1000]
}

#if !ATLAS_WEB_FLOW
// The page's scripts are disabled. This listener runs from document start in a private
// content world. Only a trusted click event can produce a selection, never a prediction
// from the preflight or a link followed by a network request.
private let guardScript = #"""
(() => {
  const root = 'header,nav,[role=banner],[role=navigation],[role=search],#header,#site-header,.header-main,.main-navigation,.tl_page_head,.header_wrap,.navbar,.top-bar,.topbar,#site-navigation'
  const excluded = 'main,article,aside,footer,[role=main],[data-adid],[data-product-id],.product-list,[role=dialog],dialog,[aria-modal=true]'
  const control = 'a[href],button,summary,[role=menuitem],[role=link],[role=button]'
  const clean = text => (text || '').replace(/\s+/g,' ').trim().slice(0,100)
  const name = e => clean(e.getAttribute('aria-label')) || clean(e.innerText) || clean(e.title)
  const visible = e => {
    const b = e.getBoundingClientRect(), s = getComputedStyle(e)
    return b.width > 1 && b.height > 1 && s.display !== 'none' && s.visibility === 'visible' && Number(s.opacity) > 0
  }
  const header = e => {
    if (!e || !e.closest(root) || e.closest(excluded)) return false
    const b = e.getBoundingClientRect()
    return b.top >= -1 && b.bottom <= STRIP && b.right > 0 && b.left < innerWidth
  }
  const blocked = () => {
    if (/captcha|sign in to|anmeldung erforderlich|access denied|just a moment|security check|verify you|sicherheitsüberprüfung/i.test(document.title)) return true
    const gate = 'input[type=password],input[autocomplete=one-time-code],iframe[src*="captcha" i],.g-recaptcha,.h-captcha,#challenge-stage,[id*="captcha" i]'
    return Array.from(document.querySelectorAll(gate)).some(visible)
  }
  const allowed = e => {
    if (!header(e) || !visible(e) || e.closest('[inert],[disabled],[aria-disabled=true],[download]')) return false
    // Event target only. The guard prevents submission and delegate denies navigation.
    if (e.closest('form,[role=search],[role=form]')) {
      return location.host === 'www.kleinanzeigen.de' && e.matches('button') && name(e) === 'Finden'
    }
    const label = name(e)
    if (!label || /login|log[ -]?in|sign[ -]?(up|in|out)|register|anmeld|einlog|konto|account|registr|consent|cookie|accept|agree|einwill|zustimm|akzeptier|ablehn|privacy|datenschutz|cart|basket|warenkorb|checkout|bestell|kauf|buy|shop now|subscribe|start free|try free|abo|bezahl|verkauf|post ad|inserier|logout|abmeld|submit|send/i.test([label,e.id,e.getAttribute('href') || ''].join(' '))) return false
    if (e.matches('a[href]') && (e.protocol !== 'https:' || e.origin !== location.origin)) return false
    return true
  }
  const empty = () => ({selected:'', html:'', clicks:0, trusted:false})
  let armed = null, result = empty()
  function intercept(event) {
    event.preventDefault()
    event.stopImmediatePropagation()
    if (event.type !== 'click' || !armed) return
    const hit = event.target.closest?.(control)
    result.clicks++
    result.trusted = event.isTrusted
    if (event.isTrusted && hit === armed && !blocked() && allowed(hit)) {
      result.selected = name(hit)
      result.html = (hit.id || '').slice(0,100)
    }
  }
  for (const type of ['pointerdown','pointerup','mousedown','mouseup','click','auxclick','dblclick','submit','contextmenu','dragstart']) {
    window.addEventListener(type, intercept, {capture:true, passive:false})
  }
  window.__atlas = {
    header, blocked, allowed, painted:false,
    paint() {
      this.painted = false
      document.fonts.ready.then(() => requestAnimationFrame(() => requestAnimationFrame(() => { this.painted = true })))
      return true
    },
    arm(x,y) {
      armed = null
      result = empty()
      const element = document.elementFromPoint(x,y)?.closest(control)
      if (!element || blocked() || !allowed(element)) return false
      armed = element
      return true
    },
    finish() { armed = null; return result },
    count() { return result.clicks }
  }
})()
"""#

#endif

@MainActor private final class WebFixture: NSObject, WKNavigationDelegate, WKUIDelegate {
    private let world = WKContentWorld.world(name: "org.kirabridge.atlas.fixture")
    private var panel: Panel?
    private var web: WKWebView?
    private var site: Site?
    private var id = kCGNullWindowID
    private var attempts = 0
    private var finished = false
    private var failed = false
    private var diagnostic = ""

    private func wait(_ seconds: Double, until complete: () -> Bool) throws {
        let deadline = CACurrentMediaTime() + seconds
        while !complete() {
            if CACurrentMediaTime() >= deadline { throw Failure("WebKit timed out") }
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.01))
        }
    }

    private func evaluate(_ source: String) throws -> Any {
        guard let web else { throw Failure("No WebView") }
        var result: Result<Any, Error>?
        web.evaluateJavaScript(source, in: nil, in: world) { result = $0 }
        try wait(5) { result != nil }
        guard case let .success(value) = result else { throw Failure("Isolated WebKit query failed") }
        return value
    }

    #if !ATLAS_WEB_FLOW
    // WebKit's compiled rule store needs a directory. Use a private, throwaway store,
    // never the user's default rules. No script, trackers, subframes or outside hosts.
    private func rules(_ site: Site) throws -> WKContentRuleList {
        let fm = FileManager.default
        let temp = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: temp, withIntermediateDirectories: false,
                               attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: temp) }
        let store = WKContentRuleListStore(url: temp)!
        let entries: [Row] = [
            ["trigger": ["url-filter": ".*"], "action": ["type": "block"]],
            ["trigger": ["url-filter": "^https://" + site.host.replacingOccurrences(of: ".", with: "\\.") + site.resource + "$",
                         "resource-type": ["document"]], "action": ["type": "ignore-previous-rules"]],
            ["trigger": ["url-filter": "^https://" + site.styleHosts + "/",
                         "resource-type": ["style-sheet", "font"]], "action": ["type": "ignore-previous-rules"]]
        ]
        let source = String(decoding: try JSONSerialization.data(withJSONObject: entries), as: UTF8.self)
        var list: WKContentRuleList?
        var done = false
        store.compileContentRuleList(forIdentifier: "Atlas", encodedContentRuleList: source) { value, _ in
            list = value
            done = true
        }
        try wait(5) { done }
        guard let list else { throw Failure("Could not restrict WebKit resource loading") }
        return list
    }

    #endif

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        // WebKit can reissue a main-document policy check for the identical URL.
        let allow = view === web && !finished && attempts < 3 && action.navigationType == .other &&
            action.targetFrame?.isMainFrame == true && action.request.url == site?.url &&
            action.request.httpMethod == "GET" && !action.shouldPerformDownload
        if allow { attempts += 1 }
        else if view === web && !finished && action.targetFrame?.isMainFrame == true {
            diagnostic = "Unexpected main-frame navigation"
        }
        decisionHandler(allow ? .allow : .cancel)
    }

    func webView(_ view: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        #if ATLAS_WEB_FLOW
        let allow = view === web && !finished && response.isForMainFrame && response.response.url == site?.url
        #else
        let allow = view === web && response.isForMainFrame && response.response.url == site?.url &&
            (response.response as? HTTPURLResponse)?.statusCode == 200 && response.response.mimeType == "text/html"
        #endif
        if !allow && view === web && response.isForMainFrame {
            diagnostic = "HTTP \((response.response as? HTTPURLResponse)?.statusCode ?? 0)"
            failed = true
        }
        decisionHandler(allow ? .allow : .cancel)
    }

    func webView(_ view: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        completionHandler(challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust
                          ? .performDefaultHandling : .cancelAuthenticationChallenge, nil)
    }

    func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }
    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        if view === web { finished = true }
    }
    func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if view === web {
            if diagnostic.isEmpty { diagnostic = "WebKit \((error as NSError).code)" }
            failed = true
        }
    }
    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if view === web {
            if diagnostic.isEmpty { diagnostic = "WebKit \((error as NSError).code)" }
            failed = true
        }
    }
    func webViewWebContentProcessDidTerminate(_ view: WKWebView) {
        if view === web { failed = true }
    }

    private func ready() throws -> (Panel, WKWebView, Site) {
        guard let panel, let web, let site, web.window === panel, finished, !failed,
              web.url == site.url, !web.isLoading, panel.isVisible, !NSApp.isActive,
              !panel.isKeyWindow, !panel.isMainWindow, panel.windowNumber == Int(id) else {
            throw Failure("Need a stable, inactive panel and its initial page")
        }
        _ = try visibleWindow(id)
        return (panel, web, site)
    }

    private func frame(_ layout: Int) throws -> CGRect {
        #if ATLAS_WEB_FLOW
        return try OfflineFlow.frame(layout)
        #else
        let designs: [(CGFloat,CGFloat,CGFloat,CGFloat)] = [
            (0.08,0.12,1200,720), (0.8,0.78,1280,762), (0.48,0.32,1360,806), (0.22,0.88,1240,742)
        ]
        guard designs.indices.contains(layout), let screen = NSScreen.screens.first else {
            throw Failure("Invalid layout or no display")
        }
        let area = screen.visibleFrame
        guard area.width >= 1200, area.height >= 720 else { throw Failure("Display too small") }
        let (x,y,w,h) = designs[layout]
        let width = min(w, area.width), height = min(h, area.height)
        return CGRect(x: (area.minX + x * (area.width - width)).rounded(),
                      y: (area.minY + y * (area.height - height)).rounded(),
                      width: width, height: height)
        #endif
    }

    private func paint(_ target: CGRect) throws {
        let (panel, web, _) = try ready()
        #if ATLAS_WEB_FLOW
        // WebKit throttles requestAnimationFrame while the entire panel is covered.
        // Re-expose only this non-key, mouse-transparent fixture. Never switch apps.
        if !panel.occlusionState.contains(.visible) { panel.orderFrontRegardless() }
        #endif
        panel.setFrame(target, display: true, animate: false)
        web.frame = CGRect(origin: .zero, size: target.size)
        panel.contentView?.layoutSubtreeIfNeeded()
        _ = try evaluate("window.__atlas.paint()")
        let deadline = CACurrentMediaTime() + 6
        repeat {
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.035))
            if try evaluate("window.__atlas.painted && document.readyState === 'complete'") as? Bool == true {
                guard try evaluate("!window.__atlas.blocked()") as? Bool == true else {
                    failed = true
                    throw Failure("Login or verification challenge")
                }
                panel.display()
                CATransaction.flush()
                RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.075))
                _ = try ready()
                guard panel.frame == target, try bounds(id).size == target.size else {
                    throw Failure("Unexpected panel size")
                }
                return
            }
        } while CACurrentMediaTime() < deadline
        throw Failure("Page did not paint")
    }

    private func unload() {
        web?.stopLoading()
        web?.navigationDelegate = nil
        web?.uiDelegate = nil
        web?.removeFromSuperview()
        web = nil
        site = nil
        finished = false
    }

    private func load(_ selected: Site) throws -> Row {
        unload()
        let target = try frame(0)
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.defaultWebpagePreferences.allowsContentJavaScript = false
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.mediaTypesRequiringUserActionForPlayback = .all
        #if ATLAS_WEB_FLOW
        let source = OfflineFlow.script
        #else
        config.userContentController.add(try rules(selected))
        let source = guardScript.replacingOccurrences(of: "STRIP", with: String(Int(selected.strip)))
        #endif
        config.userContentController.addUserScript(WKUserScript(source: source, injectionTime: .atDocumentStart,
                                                              forMainFrameOnly: true, in: world))
        if panel == nil {
            let win = Panel(contentRect: target, styleMask: [.borderless, .nonactivatingPanel],
                            backing: .buffered, defer: false)
            win.ignoresMouseEvents = true
            win.isRestorable = false
            win.isReleasedWhenClosed = false
            win.hidesOnDeactivate = false
            win.hasShadow = false
            win.animationBehavior = .none
            win.tabbingMode = .disallowed
            win.appearance = NSAppearance(named: .aqua)
            win.backgroundColor = .white
            panel = win
        }
        guard let panel, let content = panel.contentView else { throw Failure("No panel") }
        panel.setFrame(target, display: true, animate: false)
        let view = WKWebView(frame: content.bounds, configuration: config)
        view.autoresizingMask = [.width, .height]
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = false
        view.allowsLinkPreview = false
        content.addSubview(view)
        web = view
        site = selected
        if !panel.isVisible { panel.orderFrontRegardless() }
        guard let number = CGWindowID(exactly: panel.windowNumber), number != kCGNullWindowID,
              id == kCGNullWindowID || number == id else { throw Failure("New window identity") }
        id = number
        attempts = 0
        failed = false
        diagnostic = ""
        #if ATLAS_WEB_FLOW
        guard view.loadHTMLString(OfflineFlow.html, baseURL: nil) != nil else {
            throw Failure("Cannot load local WebKit fixture")
        }
        #else
        var request = URLRequest(url: selected.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 18)
        request.httpShouldHandleCookies = false
        guard view.load(request) != nil else { throw Failure("Cannot load homepage") }
        #endif
        try wait(22) { finished || failed }
        guard finished && !failed else { throw Failure("Homepage unavailable or redirected " + diagnostic) }
        try paint(target)
        return ["ok": true]
    }

    private func dom() throws -> Row {
        let path = "src/kirabridge/browser/overlay.js"
        let overlay = try String(contentsOfFile: path, encoding: .utf8)
        // Scope the source overlay's scan *before* extracting any text. Its isolated
        // document wrapper and observers are restored immediately after the snapshot.
        let script = """
        (() => {
          const guard = window.__atlas
          if (guard.blocked()) return null
          const original = document.querySelectorAll
          const ids = document.getElementById
          const nested = Element.prototype.querySelectorAll
          document.querySelectorAll = function(selector) {
            if (selector !== '*') return original.call(this, selector)
            const possible = original.call(this, 'input[type=search],input[type=text],button,a[href],summary,[role=link],[role=button],[role=menuitem],[role=searchbox],[role=tab]')
            return Array.from(possible).filter(guard.header)
          }
          document.getElementById = function(id) {
            const node = ids.call(this,id)
            return guard.header(node) ? node : null
          }
          Element.prototype.querySelectorAll = function(selector) {
            return Array.from(nested.call(this, selector)).filter(guard.header)
          }
          try {
            const install = (
              \(overlay)
            )
            install({start:1,show:false})
            const overlay = window.__kiraBridge
            const rows = overlay.surface().map(row => ({...row, rahmen:true, ziel:'', gruppe:'', menu:!!guard.allowed(overlay.find(row.kennung))}))
            return {rows,view:overlay.geometry()}
          } finally {
            window.__kiraBridge?.stop()
            delete document.querySelectorAll
            delete document.getElementById
            Element.prototype.querySelectorAll = nested
          }
        })()
        """
        guard let result = try evaluate(script) as? Row else { throw Failure("No safe header data") }
        return result
    }

    private func click(_ center: Any?) throws -> Row {
        let (panel, web, site) = try ready()
        guard let coords = center as? [NSNumber], coords.count == 2,
              coords.allSatisfy({ CFGetTypeID($0) != CFBooleanGetTypeID() && $0.doubleValue.isFinite })
        else { throw Failure("Invalid center") }
        let frame = try bounds(id)
        let x = coords[0].doubleValue - frame.minX, y = coords[1].doubleValue - frame.minY
        guard x >= 0, x < frame.width, y >= 0, y < site.strip,
              try evaluate("window.__atlas.arm(\(x),\(y))") as? Bool == true else {
            throw Failure("No permitted public menu control at this point")
        }
        guard try bounds(id) == frame else { throw Failure("Frame moved") }
        let point = CGPoint(x: x, y: frame.height - y)
        func event(_ type: NSEvent.EventType) throws -> NSEvent {
            guard let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                                                 timestamp: ProcessInfo.processInfo.systemUptime,
                                                 windowNumber: panel.windowNumber, context: nil,
                                                 eventNumber: 1, clickCount: 1, pressure: 1)
            else { throw Failure("Cannot construct local event") }
            return event
        }
        let down = try event(.leftMouseDown), up = try event(.leftMouseUp)
        web.mouseDown(with: down)
        web.mouseUp(with: up)
        let deadline = CACurrentMediaTime() + 1
        repeat {
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.02))
            if try evaluate("window.__atlas.count()") as? Int == 1 { break }
        } while CACurrentMediaTime() < deadline
        guard let result = try evaluate("window.__atlas.finish()") as? Row,
              try bounds(id) == frame else { throw Failure("Unstable click observation") }
        _ = try ready()
        return result
    }

    func close() throws -> Row {
        autoreleasepool {
            unload()
            panel?.orderOut(nil)
            panel?.close()
            panel = nil
        }
        for _ in 0..<40 {
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.025))
            if try id == kCGNullWindowID || ownWindow(id) == nil { return ["closed": true] }
        }
        throw Failure("Panel still registered")
    }

    func handle(_ input: Row) throws -> Row {
        guard let op = input["op"] as? String else { throw Failure("Missing op") }
        if op == "close" { return try close() }
        #if ATLAS_WEB_FLOW
        if op == "reset" {
            let layout = try SystemBridge.integer(input, "layout")
            let target = try frame(layout)
            guard let fixture = input["fixture"] as? Row else { throw Failure("Missing fixture") }
            if web == nil || failed { _ = try load(.local) }
            panel?.orderFrontRegardless()
            let data = try JSONSerialization.data(withJSONObject: fixture, options: [.sortedKeys])
            let json = String(decoding: data, as: UTF8.self)
            guard try evaluate("window.__atlas.start(\(json), \(layout))") as? Bool == true else {
                throw Failure("Invalid fixture")
            }
            try paint(target)
            return ["ok": true]
        }
        #else
        if op == "load" {
            guard let key = input["site"] as? String, let selected = Site(rawValue: key) else {
                throw Failure("Unknown public site")
            }
            do { return try load(selected) }
            catch { unload(); throw error }
        }
        #endif
        let (_, _, site) = try ready()
        switch op {
        #if ATLAS_WEB_FLOW
        case "result":
            guard let record = try evaluate("window.__atlas.readback()") as? Row else {
                throw Failure("Cannot read back the record")
            }
            return record
        #else
        case "reset":
            try paint(frame(SystemBridge.integer(input, "layout")))
            return ["ok": true]
        #endif
        case "windows":
            let rows = try SystemBridge.windowRows([visibleWindow(id)], titles: false)
            guard rows.count == 1 else { throw Failure("Window service missing panel") }
            return ["windows": rows, "displays": try SystemBridge.displays(), "truncated": false]
        case "dom": return try dom()
        case "visual": return try visual(id, strip: site.strip)
        case "click":
            let reply = try click(input["center"])
            #if ATLAS_WEB_FLOW
            guard let panel else { throw Failure("Missing panel") }
            try paint(panel.frame)
            #endif
            return reply
        default: throw Failure("Unknown operation")
        }
    }
}

@main private struct PublicWebFixture {
    @MainActor static func main() {
        guard NSApplication.shared.setActivationPolicy(.accessory), !NSApp.isActive else {
            print("{\"error\":\"Need inactive accessory process\"}")
            return
        }
        let fixture = WebFixture()
        while let line = readLine() {
            let done = autoreleasepool { () -> Bool in
                let response: Row
                do {
                    guard let input = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? Row else {
                        throw Failure("Expected object")
                    }
                    response = try fixture.handle(input)
                } catch {
                    response = ["error": (error as? Failure)?.message ?? "Fixture operation failed"]
                }
                let data = (try? JSONSerialization.data(withJSONObject: response, options: [.sortedKeys]))
                    ?? Data("{\"error\":\"Invalid response\"}".utf8)
                FileHandle.standardOutput.write(data + Data([10]))
                return response["closed"] as? Bool == true
            }
            if done { return }
        }
        _ = try? fixture.close()
    }
}
