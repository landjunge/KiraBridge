import Foundation
import SQLite3

/// Read only completed sync markers. Old records, retries and failed transfers
/// must not produce activity when the window opens or the Mac wakes.
enum FamilySyncActivity {
    static func completed(home: URL, since: Date, until: Date, installed: Set<String>) -> [String: Date] {
        let start = max(since, until.addingTimeInterval(-6))
        var result: [String: Date] = [:]
        if installed.contains("threaddesk"),
           let time = threadDesk(home.appendingPathComponent(".threaddesk/server-sync-private"), start, until) {
            result["threaddesk"] = time
        }
        if installed.contains("tollgate"),
           let time = tollGate(home.appendingPathComponent(".tollgate/User/provider.db"), start),
           time > start, time <= until {
            result["tollgate"] = time
        }
        return result
    }

    private struct ThreadStatus: Decodable {
        let state: String
        let config_id: String
        let error: String?
        let local_issues: [String]?
    }

    private static func threadDesk(_ directory: URL, _ start: Date, _ end: Date) -> Date? {
        var latest: Date?
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .contentModificationDateKey, .fileSizeKey]
        guard let files = try? FileManager.default.contentsOfDirectory(at: directory,
            includingPropertiesForKeys: Array(keys), options: .skipsHiddenFiles) else { return nil }
        for file in files where file.lastPathComponent.hasSuffix(".status.json") {
            guard let info = try? file.resourceValues(forKeys: keys), info.isRegularFile == true,
                  let date = info.contentModificationDate, date > (latest ?? start), date <= end,
                  let size = info.fileSize, size <= 262144, let data = try? Data(contentsOf: file),
                  let status = try? JSONDecoder().decode(ThreadStatus.self, from: data),
                  !status.config_id.isEmpty, status.error == nil, status.local_issues?.isEmpty != false
            else { continue }
            if status.state == "ready" || status.state == "metadata_only" { latest = date }
        }
        return latest
    }

    private static func tollGate(_ file: URL, _ start: Date) -> Date? {
        // Only inspect a settled, checkpointed database. Never create WAL/SHM
        // files, open a writer or hold a lock on the provider catalog.
        func settled() -> Date? {
            guard let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .contentModificationDateKey]),
                  info.isRegularFile == true,
                  !FileManager.default.fileExists(atPath: file.path + "-wal"),
                  !FileManager.default.fileExists(atPath: file.path + "-journal") else { return nil }
            return info.contentModificationDate
        }
        guard let modified = settled(), modified > start else { return nil }
        var database: OpaquePointer?
        defer { sqlite3_close(database) }
        let flags = SQLITE_OPEN_READONLY | SQLITE_OPEN_URI
        guard sqlite3_open_v2(file.absoluteString + "?mode=ro&immutable=1", &database, flags, nil) == SQLITE_OK
        else { return nil }
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        let query = "SELECT last_ok_at FROM sync_state WHERE id=1 AND consecutive_failures=0"
        guard sqlite3_prepare_v2(database, query, -1, &statement, nil) == SQLITE_OK,
              sqlite3_step(statement) == SQLITE_ROW, let text = sqlite3_column_text(statement, 0),
              settled() == modified else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: String(cString: text))
    }
}
