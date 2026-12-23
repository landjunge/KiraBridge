import AppKit
import UniformTypeIdentifiers
@preconcurrency import WebKit

/// Only the authenticated log window can offer a user-selected plain text file.
/// Neither a path nor an overwrite instruction is accepted from web content.
@MainActor
final class ProtocolExport: NSObject, WKScriptMessageHandlerWithReply {
    private weak var view: WKWebView?
    private static let address = URL(string: "http://127.0.0.1:8766/protocol")!

    private var initialDirectory: URL?

    static func install(on view: WKWebView, initialDirectory: URL? = nil) {
        let handler = ProtocolExport()
        handler.view = view
        handler.initialDirectory = initialDirectory
        view.configuration.userContentController.addScriptMessageHandler(
            handler, contentWorld: .page, name: "saveProtocol")
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard let view, message.webView === view, message.frameInfo.isMainFrame,
              message.frameInfo.request.url == Self.address, view.url == Self.address,
              let window = view.window, window.isKeyWindow, window.attachedSheet == nil,
              let text = message.body as? String, !text.isEmpty, text.utf8.count <= 16 * 1024 * 1024
        else { replyHandler(nil, "unavailable"); return }

        let panel = NSSavePanel()
        if let initialDirectory { panel.directoryURL = initialDirectory }
        panel.allowedContentTypes = [.plainText]
        panel.nameFieldStringValue = "KiraBridge-" + String(Int(Date().timeIntervalSince1970)) + ".txt"
        panel.message = workspaceText("Gefiltertes Protokoll speichern. Es kann vertrauliche Eingaben enthalten.",
                                      "Save filtered log. It may contain sensitive input.")
        panel.beginSheetModal(for: window) { [weak view] response in
            guard response == .OK, let url = panel.url else { replyHandler("cancelled", nil); return }
            guard view?.url == Self.address, window.isVisible else { replyHandler(nil, "closed"); return }
            do {
                try Data(text.utf8).write(to: url, options: .atomic)
                replyHandler("saved", nil)
            } catch {
                replyHandler(nil, "write")
            }
        }
    }
}
