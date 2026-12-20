import Darwin
import Foundation

/// Resolves the installed Family layout and its existing standalone fallback.
enum FamilyConfiguration {
    enum FileError: String, Error {
        case unavailable = "family_file_unavailable"
        case untrusted = "family_file_untrusted"
        case changed = "family_file_changed"
    }

    static func registrationPath(home: String, familyHome: String?) -> String {
        // The operator migration left a compatibility link. Select only the
        // fixed owner-private directory. The broker still rejects all aliases
        // in the actual registration, policy, app and executable paths.
        let compatibility = home + "/.config/kirabridge"
        let migrated = home + "/KiraBridge/LocalData/config"
        var link = stat(), directory = stat()
        let knownMigration = lstat(compatibility, &link) == 0
            && (link.st_mode & S_IFMT) == S_IFLNK && link.st_uid == getuid()
            && (try? FileManager.default.destinationOfSymbolicLink(atPath: compatibility)) == migrated
            && lstat(migrated, &directory) == 0 && (directory.st_mode & S_IFMT) == S_IFDIR
            && directory.st_uid == getuid() && directory.st_mode & 0o077 == 0
        let legacy = (knownMigration ? migrated : compatibility) + "/family-windows.json"
        let family = familyHome.flatMap { $0.isEmpty ? nil : ($0 as NSString).expandingTildeInPath }
            ?? home + "/Library/Application Support/KiraBridge Family"
        let tool = URL(fileURLWithPath: family, isDirectory: true).appendingPathComponent("KiraBridge")
        let marker = tool.appendingPathComponent("tool.json").path
        let current = tool.appendingPathComponent("config/family-windows.json").path
        let candidates = [marker, home + "/.config/kirabridge",
                          home + "/.local/share/kirabridge", home + "/.local/state/kirabridge"]
        if (familyHome ?? "").isEmpty && candidates.allSatisfy({ path in
            var info = stat()
            return lstat(path, &info) == -1 && errno == ENOENT
        }) { return current }
        guard let data = try? read(marker),
              let manifest = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              manifest["layout_state"] as? String == "active" else { return legacy }
        return tool.appendingPathComponent("config/family-windows.json").path
    }

    static func read(_ path: String, limit: Int = 65_536, privateMode: Bool = false) throws -> Data {
        let fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { throw FileError.unavailable }
        defer { close(fd) }
        var before = stat()
        guard fstat(fd, &before) == 0, (before.st_mode & S_IFMT) == S_IFREG,
              before.st_uid == getuid() || before.st_uid == 0, before.st_mode & 0o022 == 0,
              !privateMode || (before.st_uid == getuid() && before.st_mode & 0o077 == 0),
              before.st_size >= 0, before.st_size <= limit else { throw FileError.untrusted }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
        let data = try file.read(upToCount: Int(before.st_size) + 1) ?? Data()
        var after = stat()
        guard data.count == before.st_size, fstat(fd, &after) == 0, before.st_ino == after.st_ino,
              before.st_size == after.st_size, before.st_mtimespec.tv_sec == after.st_mtimespec.tv_sec,
              before.st_mtimespec.tv_nsec == after.st_mtimespec.tv_nsec else { throw FileError.changed }
        return data
    }
}
