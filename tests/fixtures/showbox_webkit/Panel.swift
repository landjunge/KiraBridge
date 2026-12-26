import AppKit
import WebKit

final class ShowboxPanelProbe: NSObject, WKNavigationDelegate {
    private(set) var output: String?
    private(set) var failure: String?
    private var webView: WKWebView?
    private var deadline = Date()

    func start(_ webView: WKWebView, url: URL) {
        self.webView = webView
        deadline = Date().addingTimeInterval(25)
        webView.navigationDelegate = self
        webView.load(URLRequest(url: url))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        observe(webView)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        failure = error.localizedDescription
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        failure = error.localizedDescription
    }

    private func observe(_ webView: WKWebView) {
        let script = """
        (() => {
          const panel = document.querySelector(".showbox");
          if (!panel || panel.dataset.showboxState !== "ready") {
            document.querySelector("[data-sf-tab=program]")?.click();
            return null;
          }
          const family = document.querySelector(".showbox-family");
          if (!family) return null;
          for (const tab of ["films", "help", "news"]) family.querySelector(`[data-sf-tab=${tab}]`).click();
          const helpCount = family.querySelectorAll(".sf-list button").length;
          const newsCount = family.querySelectorAll(".sf-news a").length;
          if (!helpCount || !newsCount) return null;
          return JSON.stringify({
            film: Boolean(family.querySelector(".sf-stage canvas")),
            helpCount,
            newsCount,
            state: panel.dataset.showboxState,
            app: panel.dataset.showboxApp,
            side: panel.dataset.showboxSeite,
            buttonCount: panel.querySelectorAll("button").length,
            accessibleButtons: [...panel.querySelectorAll("button")].map(button => button.getAttribute("aria-label"))
          });
        })()
        """
        webView.evaluateJavaScript(script) { [weak self] value, error in
            guard let self else { return }
            if let error {
                self.failure = error.localizedDescription
                return
            }
            if let text = value as? String,
               let data = text.data(using: .utf8),
               let row = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               row["state"] as? String == "ready" {
                self.output = text
                return
            }
            if Date() >= self.deadline {
                self.failure = "Showbox did not reach ready state before the bounded probe deadline"
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
                self.observe(webView)
            }
        }
    }
}

@main
struct ShowboxPanelFixture {
    static func main() {
        guard CommandLine.arguments.count == 2,
              let url = URL(string: CommandLine.arguments[1]) else {
            FileHandle.standardError.write(Data("expected one local panel URL\n".utf8))
            exit(2)
        }
        NSApplication.shared.setActivationPolicy(.prohibited)
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 720, height: 520),
            styleMask: [.titled],
            backing: .buffered,
            defer: false
        )
        let webView = WKWebView(frame: window.contentView?.bounds ?? .zero, configuration: configuration)
        window.contentView = webView
        let probe = ShowboxPanelProbe()
        probe.start(webView, url: url)

        let deadline = Date().addingTimeInterval(30)
        while probe.output == nil && probe.failure == nil && Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        }
        window.close()
        if let output = probe.output {
            print(output)
            exit(0)
        }
        FileHandle.standardError.write(Data((probe.failure ?? "Showbox probe timed out") .utf8))
        FileHandle.standardError.write(Data("\n".utf8))
        exit(1)
    }
}
