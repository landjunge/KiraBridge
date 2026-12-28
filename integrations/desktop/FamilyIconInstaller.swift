import AppKit
import CryptoKit

/// Only a deliberate double-click (or the explicit accessibility action) checks GitHub.
final class FamilyInstallIcon: NSImageView {
    static let artworkSize = NSSize(width: 36, height: 36)
    static let frameWidth: CGFloat = 2
    var checkRelease: (() -> Void)?
    var openProduct: (() -> Void)?
    private var pendingOpen: DispatchWorkItem?

    enum State { case missing, installed, update }
    private let statusFrame = CALayer()
    private let syncFrame = CALayer()

    func pulseSync(reduceMotion: Bool) {
        if syncFrame.superlayer == nil {
            syncFrame.name = "syncStatus"
            syncFrame.zPosition = 2
            syncFrame.borderWidth = Self.frameWidth
            syncFrame.borderColor = NSColor.systemGreen.cgColor
            syncFrame.opacity = 0
            layer?.addSublayer(syncFrame)
            positionBorder()
        }
        let pulse = CAKeyframeAnimation(keyPath: "opacity")
        pulse.values = reduceMotion ? [1, 1] : [0, 1, 1, 0]
        if !reduceMotion { pulse.keyTimes = [0, 0.25, 0.55, 1] }
        pulse.duration = 1.2
        syncFrame.add(pulse, forKey: "syncPulse")
    }

    private static let orange = NSColor(srgbRed: 1, green: 0.53, blue: 0.04, alpha: 1).cgColor

    override func layout() {
        super.layout()
        positionBorder()
    }

    private func positionBorder() {
        guard let size = image?.size else { return }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        statusFrame.frame = CGRect(x: bounds.midX - size.width / 2, y: bounds.midY - size.height / 2,
                                   width: size.width, height: size.height)
        syncFrame.frame = statusFrame.frame
        CATransaction.commit()
    }

    func show(_ state: State, reduceMotion: Bool) {
        if statusFrame.superlayer == nil {
            wantsLayer = true
            statusFrame.name = "installationStatus"
            statusFrame.zPosition = 1
            statusFrame.borderWidth = Self.frameWidth
            layer?.addSublayer(statusFrame)
            needsLayout = true
        }
        // Keep the original artwork underneath a fully opaque border. Only
        // the border color animates, so the letters never dim or move.
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        positionBorder()
        if state == .missing { syncFrame.removeAnimation(forKey: "syncPulse") }
        statusFrame.isHidden = state == .installed
        statusFrame.borderColor = state == .update ? Self.orange : NSColor(white: 0.58, alpha: 1).cgColor
        let key = "updatePulse"
        guard state == .update, !reduceMotion else {
            statusFrame.removeAnimation(forKey: key)
            return
        }
        guard statusFrame.animation(forKey: key) == nil else { return }
        let pulse = CABasicAnimation(keyPath: "borderColor")
        pulse.fromValue = Self.orange
        pulse.toValue = NSColor(srgbRed: 1, green: 0.72, blue: 0.33, alpha: 1).cgColor
        pulse.duration = 1.6
        pulse.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        pulse.autoreverses = true
        pulse.repeatCount = .infinity
        statusFrame.add(pulse, forKey: key)
    }

    override func mouseDown(with event: NSEvent) {
        pendingOpen?.cancel()
        pendingOpen = nil
        if event.clickCount == 2 {
            checkRelease?()
        } else if event.clickCount == 1, openProduct != nil {
            // Wait for the system double-click interval so checking for an update
            // never also opens the app or moves focus away from the prompt.
            let request = DispatchWorkItem { [weak self] in
                guard let self, self.window?.isVisible == true else { return }
                self.openProduct?()
            }
            pendingOpen = request
            DispatchQueue.main.asyncAfter(deadline: .now() + NSEvent.doubleClickInterval, execute: request)
        }
    }
    override func accessibilityPerformPress() -> Bool {
        guard let action = openProduct ?? checkRelease else { return false }
        pendingOpen?.cancel()
        pendingOpen = nil
        action()
        return true
    }
}

struct FamilyIconInstaller {
    static let repositories = [
        "kirabridge": "KiraBridge", "kiros": "KirOS", "threaddesk": "ThreadDesk",
        "4allpass": "4AllPass", "tollgate": "TollGate", "agent-authority": "AgentAuthority"
    ]
    let repository: String
    let name: String
    let bundleID: String
    var destination: URL { URL(fileURLWithPath: "/Applications/\(name).app") }

    enum Failure: Error {
        case network, unavailable, invalid, conflict
    }

    // Numeric components with an optional release candidate. A final version
    // sorts after its RCs. Never infer order for unrecognized version schemes.
    struct Version: Comparable {
        let numbers: [Int]
        let rc: Int?
        init?(_ value: String) {
            let pattern = #"^v?([0-9]+)\.([0-9]+)\.([0-9]+)(?:-?rc\.?([0-9]+))?$"#
            let input = value as NSString
            guard let match = try? NSRegularExpression(pattern: pattern).firstMatch(
                in: value, range: NSRange(location: 0, length: input.length)) else { return nil }
            let values = (1...3).compactMap { Int(input.substring(with: match.range(at: $0))) }
            guard values.count == 3 else { return nil }
            numbers = values
            if match.range(at: 4).location == NSNotFound { rc = nil }
            else {
                guard let number = Int(input.substring(with: match.range(at: 4))), number < Int.max else { return nil }
                rc = number
            }
        }
        static func < (lhs: Self, rhs: Self) -> Bool {
            if lhs.numbers != rhs.numbers { return lhs.numbers.lexicographicallyPrecedes(rhs.numbers) }
            return (lhs.rc ?? Int.max) < (rhs.rc ?? Int.max)
        }
    }

    struct Release: Decodable {
        let tag_name: String
        let draft: Bool
        let published_at: String?
        let assets: [Asset]
    }
    struct Asset: Decodable {
        let name: String
        let digest: String?
        let size: Int
        let browser_download_url: URL
    }
    struct Package {
        let tag: String
        let version: Version
        let asset: Asset
        let sha256: String
    }

    func select(_ releases: [Release]) throws -> Package {
        #if arch(arm64)
        let chip = "AppleSilicon", cpu = "aarch64"
        #else
        let chip = "Intel", cpu = "x64"
        #endif
        var best: Package?
        for release in releases where !release.draft && release.published_at != nil {
            let tag = release.tag_name
            guard let version = Version(tag), best.map({ version > $0.version }) ?? true else { continue }
            let number = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
            let stem = name.replacingOccurrences(of: " ", with: "-")
            var filenames = ["\(stem)-\(number)-macOS-\(chip).zip", "\(stem)-macOS-\(chip).dmg",
                             "\(stem)-\(number)-macOS-\(chip).dmg", "\(stem)_\(number)_\(cpu).dmg",
                             "\(stem)-\(chip).zip"]
            // The KiraBridge DMG can contain a bootstrapper. Take only the native desktop bundle.
            if repository == "KiraBridge" {
                filenames = ["KiraBridge-macOS-\(chip).tar.gz"]
                if chip == "Intel" { filenames.append("KiraBridge-macos.tar.gz") }
            }
            guard let asset = filenames.compactMap({ file in release.assets.first { $0.name == file } }).first,
                  asset.browser_download_url.absoluteString ==
                    "https://github.com/landjunge/\(repository)/releases/download/\(tag)/\(asset.name)",
                  let digest = asset.digest, digest.range(of: "^sha256:[a-f0-9]{64}$", options: .regularExpression) != nil,
                  (1...536870912).contains(asset.size) else { continue }
            best = Package(tag: tag, version: version, asset: asset, sha256: String(digest.dropFirst(7)))
        }
        guard let best else { throw Failure.unavailable }
        return best
    }

    func latest() async throws -> Package {
        var releases: [Release] = []
        var page = 1
        while true {
            let url = URL(string: "https://api.github.com/repos/landjunge/\(repository)/releases?per_page=100&page=\(page)")!
            let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
            let (data, response) = try await URLSession.shared.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200, response.url?.host == "api.github.com"
            else { throw Failure.network }
            let rows = try JSONDecoder().decode([Release].self, from: data)
            releases += rows
            if rows.count < 100 { break }
            page += 1
        }
        return try select(releases)
    }

    func version(at app: URL) throws -> Version? {
        guard FileManager.default.fileExists(atPath: app.path) else { return nil }
        guard app.resolvingSymlinksInPath().standardizedFileURL.path == app.standardizedFileURL.path,
              familyProductBundleInstalled(app, expectedID: bundleID),
              let info = NSDictionary(contentsOf: app.appendingPathComponent("Contents/Info.plist")),
              let string = (info["KiraBridgeVersion"] ?? info["CFBundleShortVersionString"]) as? String,
              let version = Version(string) else { throw Failure.conflict }
        return version
    }

    private func run(_ tool: String, _ arguments: [String]) throws {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: tool)
        task.arguments = arguments
        task.standardInput = FileHandle.nullDevice
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        try task.run()
        task.waitUntilExit()
        guard task.terminationStatus == 0 else { throw Failure.invalid }
    }

    private func verify(_ app: URL, package: Package) throws {
        guard try version(at: app) == package.version,
              let info = NSDictionary(contentsOf: app.appendingPathComponent("Contents/Info.plist")),
              let executable = info["CFBundleExecutable"] as? String else { throw Failure.invalid }
        if let minimum = info["LSMinimumSystemVersion"] as? String {
            let os = ProcessInfo.processInfo.operatingSystemVersion
            let current = "\(os.majorVersion).\(os.minorVersion).\(os.patchVersion)"
            guard current.compare(minimum, options: .numeric) != .orderedAscending else { throw Failure.invalid }
        }
        #if arch(arm64)
        let cpu = "arm64"
        #else
        let cpu = "x86_64"
        #endif
        try run("/usr/bin/lipo", [app.appendingPathComponent("Contents/MacOS/" + executable).path, "-verify_arch", cpu])
        try run("/usr/bin/codesign", ["--verify", "--deep", "--strict", app.path])
    }

    func install(_ package: Package) async throws -> URL? {
        let (file, response) = try await URLSession.shared.download(from: package.asset.browser_download_url)
        defer { try? FileManager.default.removeItem(at: file) }
        guard (response as? HTTPURLResponse)?.statusCode == 200, response.url?.scheme == "https"
        else { throw Failure.network }
        return try place(package, archive: file, in: destination.deletingLastPathComponent())
    }

    // Stage on the destination volume. Keep the previous bundle on successful updates.
    func place(_ package: Package, archive: URL, in directory: URL) throws -> URL? {
        let fm = FileManager.default
        let root = directory.resolvingSymlinksInPath()
        let target = root.appendingPathComponent(name + ".app")
        let scratch = root.appendingPathComponent(".family-" + UUID().uuidString)
        try fm.createDirectory(at: scratch, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        var keep = false
        defer { if !keep { try? fm.removeItem(at: scratch) } }
        let source = scratch.appendingPathComponent(package.asset.name)
        try fm.copyItem(at: archive, to: source)
        let data = try Data(contentsOf: source, options: .mappedIfSafe)
        guard data.count == package.asset.size,
              SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == package.sha256
        else { throw Failure.invalid }

        let candidate = scratch.appendingPathComponent(name + ".app")
        if source.pathExtension == "dmg" {
            let mount = scratch.appendingPathComponent("volume")
            try run("/usr/bin/hdiutil", ["attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount.path, source.path])
            // Never recursively clean up a directory still containing a mounted volume.
            keep = true
            let copy = Result { try fm.copyItem(at: mount.appendingPathComponent(name + ".app"), to: candidate) }
            try run("/usr/bin/hdiutil", ["detach", mount.path])
            keep = false
            try copy.get()
        } else {
            let native = source.pathExtension == "gz"
            let path = (native ? "KiraBridge/native/" : "") + name + ".app"
            try run("/usr/bin/tar", ["-xf", source.path, "-C", scratch.path, "--no-same-owner", path])
            if native { try fm.moveItem(at: scratch.appendingPathComponent(path), to: candidate) }
        }
        try verify(candidate, package: package)
        try fm.removeItem(at: source)
        let previous = try version(at: target)
        guard previous.map({ $0 < package.version }) ?? true else { throw Failure.conflict }
        // Atomic swap retains the old files even for the running desktop. Never quit or launch an app.
        let flags = previous == nil ? RENAME_EXCL : RENAME_SWAP
        guard renamex_np(candidate.path, target.path, UInt32(flags)) == 0 else { throw Failure.conflict }
        keep = previous != nil
        do {
            try verify(target, package: package)
        } catch {
            if renamex_np(target.path, candidate.path, UInt32(flags)) == 0 { keep = false }
            throw error
        }
        return keep ? candidate : nil
    }
}
