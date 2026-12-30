// Compile with atlas_visual_fixture.swift and -D ATLAS_DESKTOP_FLOW.
// The panel never receives a goal, plan, expected answer, target file path or command.
import AppKit

private enum FlowError: Error { case invalidInput, staleControl, failedTool, missingFile }

@MainActor final class DesktopFlow {
    private let files = FileManager.default
    private var workspace: URL?
    private var current: URL?
    private(set) var state = "source"
    private var source = ""
    private let inputs = ["Poster.png", "Map.png", "Stock.tsv", "Backup.zip"]
    private let pages: [String: (String, [String])] = [
        "source": ("Choose a working copy", ["Poster", "Map", "Stock", "Backup"]),
        "member": ("Restore a regional ledger", ["North", "South", "East", "West"]),
        "orientation": ("Correct the orientation", ["Clockwise", "Inverted", "Mirror", "Vertical"]),
        "crop": ("Crop around the centre", ["Square", "Banner", "Portrait", "Card"]),
        "format": ("Choose an image format", ["Portable", "Bitmap", "Tagged", "Photo"]),
        "column": ("Extract a column", ["Code", "Region", "Units", "Product"]),
        "order": ("Sort the values", ["Alphabet", "Reverse", "Distinct", "Numeric"]),
        "selection": ("Keep three rows or filter duplicates", ["First", "Last", "Repeated", "Single"]),
        "delivery": ("Deliver a local copy", ["Save", "Archive", "Compress", "Encode"]),
    ]

    var controls: [(String, String)] {
        (pages[state]?.1 ?? []).map { (state + "-" + $0.lowercased(), $0) }
    }

    func header(in view: NSView, y: CGFloat) {
        let title = NSTextField(labelWithString: pages[state]?.0 ?? "")
        title.font = .systemFont(ofSize: 20, weight: .semibold)
        var detail = "Two images, a stock list and a regional backup"
        var x: CGFloat = 18
        if let file = current {
            detail = source + "   /   " + file.lastPathComponent
            if let image = NSImage(contentsOf: file), ["png", "bmp", "tiff", "jpg"].contains(file.pathExtension) {
                let preview = NSImageView(frame: NSRect(x: 18, y: y+4, width: 82, height: 74))
                preview.image = image
                preview.imageScaling = .scaleProportionallyUpOrDown
                view.addSubview(preview)
                x = 114
            } else if let text = try? String(contentsOf: file, encoding: .utf8) {
                detail = source + "   /   " + text.prefix(34).replacingOccurrences(of: "\n", with: " · ")
            }
        }
        let subtitle = NSTextField(labelWithString: detail)
        subtitle.font = .systemFont(ofSize: 14)
        subtitle.textColor = .secondaryLabelColor
        title.frame = NSRect(x: x, y: y+41, width: view.bounds.width-x-14, height: 29)
        subtitle.frame = NSRect(x: x, y: y+14, width: view.bounds.width-x-14, height: 22)
        view.addSubview(title)
        view.addSubview(subtitle)
    }

    func clean() throws {
        if let root = workspace { try files.removeItem(at: root) }
        workspace = nil
        current = nil
    }

    func start(_ request: [String: Any]) throws -> URL {
        try clean()
        guard let data = request["inputs"] as? [String: String], Set(data.keys) == Set(inputs)
        else { throw FlowError.invalidInput }
        let folder = files.temporaryDirectory.appendingPathComponent("AtlasDesktop-" + UUID().uuidString)
        try files.createDirectory(at: folder, withIntermediateDirectories: false,
                                  attributes: [.posixPermissions: 0o700])
        workspace = folder
        try files.createDirectory(at: folder.appendingPathComponent("out"), withIntermediateDirectories: false)
        for name in inputs {
            guard let value = data[name], value.count <= 400000, let bytes = Data(base64Encoded: value),
                  !bytes.isEmpty else { throw FlowError.invalidInput }
            try bytes.write(to: folder.appendingPathComponent(name), options: .withoutOverwriting)
        }
        state = "source"
        source = ""
        return folder
    }

    // Arguments are constants or private paths. Do not inherit profiles, working directory,
    // input queue or stdout, which carries the JSON protocol.
    private func run(_ exe: String, _ args: [String], _ output: URL, pipe: Bool = false) throws {
        guard let root = workspace, !files.fileExists(atPath: output.path) else { throw FlowError.invalidInput }
        let job = Process()
        job.executableURL = URL(fileURLWithPath: exe)
        job.arguments = args
        job.currentDirectoryURL = root
        job.environment = ["PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": root.path, "TMPDIR": root.path]
        job.standardInput = FileHandle.nullDevice
        job.standardError = FileHandle.nullDevice
        var target: FileHandle?
        if pipe {
            try Data().write(to: output, options: .withoutOverwriting)
            target = try FileHandle(forWritingTo: output)
        }
        defer { try? target?.close() }
        job.standardOutput = target ?? FileHandle.nullDevice
        try job.run()
        job.waitUntilExit()
        guard job.terminationReason == .exit, job.terminationStatus == 0 else { throw FlowError.failedTool }
        guard files.fileExists(atPath: output.path) else { throw FlowError.missingFile }
    }

    func apply(_ identifier: String) throws -> String {
        guard let root = workspace, let index = controls.firstIndex(where: { $0.0 == identifier })
        else { throw FlowError.staleControl }
        let label = controls[index].1
        if state == "source" {
            let input = root.appendingPathComponent(inputs[index])
            let copy = root.appendingPathComponent("Working." + input.pathExtension)
            try run("/bin/cp", [input.path, copy.path], copy)
            source = input.lastPathComponent
            current = copy
            state = ["orientation", "orientation", "column", "member"][index]
            return label
        }
        guard let input = current else { throw FlowError.missingFile }
        let file = input.path
        let output: URL
        switch state {
        case "member":
            output = root.appendingPathComponent("Restored.tsv")
            try run("/usr/bin/unzip", ["-p", file, label + ".tsv"], output, pipe: true)
            source = label + ".tsv"
            state = "column"
        case "orientation":
            output = root.appendingPathComponent("Oriented.png")
            let args = [["-r", "90"], ["-r", "180"], ["-f", "horizontal"], ["-f", "vertical"]][index]
            try run("/usr/bin/sips", args + [file, "--out", output.path], output)
            state = "crop"
        case "crop":
            output = root.appendingPathComponent("Cropped.png")
            let size = [["96", "96"], ["72", "144"], ["128", "80"], ["96", "128"]][index]
            try run("/usr/bin/sips", ["-c"] + size + [file, "--out", output.path], output)
            state = "format"
        case "format":
            let format = ["png", "bmp", "tiff", "jpeg"][index]
            output = root.appendingPathComponent("Image." + format)
            try run("/usr/bin/sips", ["-s", "format", format, file, "--out", output.path], output)
            state = "delivery"
        case "column":
            output = root.appendingPathComponent("Values.txt")
            try run("/usr/bin/cut", ["-d", "\t", "-f", String(index+1), file], output, pipe: true)
            state = "order"
        case "order":
            output = root.appendingPathComponent("Sorted.txt")
            let flags: [String] = [[], ["-r"], ["-u"], ["-n"]][index]
            try run("/usr/bin/sort", flags + [file], output, pipe: true)
            state = "selection"
        case "selection":
            output = root.appendingPathComponent("Report.txt")
            let tool = ["head", "tail", "uniq", "uniq"][index]
            let flags = [["-n", "3"], ["-n", "3"], ["-d"], ["-u"]][index]
            try run("/usr/bin/" + tool, flags + [file], output, pipe: true)
            state = "delivery"
        case "delivery":
            let suffix = ["", ".zip", ".gz", ".b64"][index]
            output = root.appendingPathComponent("out").appendingPathComponent(input.lastPathComponent + suffix)
            switch label {
            case "Save": try run("/bin/cp", [file, output.path], output)
            case "Archive": try run("/usr/bin/ditto", ["-c", "-k", file, output.path], output)
            case "Compress": try run("/usr/bin/gzip", ["-n", "-c", file], output, pipe: true)
            case "Encode": try run("/usr/bin/base64", ["-i", file], output, pipe: true)
            default: throw FlowError.staleControl
            }
            state = "done"
        default: throw FlowError.staleControl
        }
        current = output
        return label
    }
}
