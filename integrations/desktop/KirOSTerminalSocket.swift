import Darwin
import Foundation

/// One bounded host-protocol request per connection to a single native PTY.
final class KirOSTerminalSocket {
    typealias Reply = ([String: Any]) -> Void
    typealias Handler = ([String: Any], TimeInterval, @escaping Reply) -> Void

    private struct SocketIdentity: Equatable {
        let device: dev_t
        let inode: ino_t

        init?(_ path: String) {
            var info = stat()
            guard lstat(path, &info) == 0, info.st_uid == geteuid(),
                  info.st_mode & S_IFMT == S_IFSOCK else { return nil }
            device = info.st_dev
            inode = info.st_ino
        }
    }

    private final class PendingReply {
        let ready = DispatchSemaphore(value: 0)
        private let lock = NSLock()
        private var value: [String: Any]?

        func resolve(_ response: [String: Any]) {
            lock.lock()
            defer { lock.unlock() }
            guard value == nil else { return }
            value = response
            ready.signal()
        }

        func response() -> [String: Any]? {
            lock.lock()
            defer { lock.unlock() }
            return value
        }
    }

    private let path: String
    private let identity: SocketIdentity
    private let source: DispatchSourceRead
    private let lock = NSLock()
    private var closed = false
    private let handle: Handler
    private static let maxFrame = 256 * 1024
    private static let timeout: TimeInterval = 9

    private let bindPeer: Bool
    init(path: String, bindPeer: Bool = false, handle: @escaping Handler) throws {
        self.bindPeer = bindPeer
        let parent = (path as NSString).deletingLastPathComponent
        var directory = stat()
        guard path.hasPrefix("/"), !path.utf8.contains(0), lstat(parent, &directory) == 0,
              directory.st_uid == geteuid(), directory.st_mode & S_IFMT == S_IFDIR,
              directory.st_mode & 0o077 == 0 else { throw POSIXError(.EACCES) }

        let bytes = path.utf8CString
        var address = sockaddr_un()
        guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else {
            throw POSIXError(.ENAMETOOLONG)
        }
        let length = MemoryLayout<sockaddr_un>.offset(of: \.sun_path)! + bytes.count
        address.sun_len = UInt8(length)
        address.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes.map(UInt8.init(bitPattern:))) }

        let listener = socket(AF_UNIX, SOCK_STREAM, 0)
        guard listener >= 0 else { throw Self.socketError() }
        var ownedPath: SocketIdentity?
        var initialized = false
        defer {
            if !initialized {
                Darwin.close(listener)
                Self.remove(path, matching: ownedPath)
            }
        }
        guard Self.configure(listener) else { throw Self.socketError() }
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(listener, $0, socklen_t(length))
            }
        }
        guard bound == 0 else { throw Self.socketError() }
        ownedPath = SocketIdentity(path)
        guard let identity = ownedPath, chmod(path, 0o600) == 0,
              SocketIdentity(path) == identity, listen(listener, 4) == 0 else {
            throw Self.socketError()
        }

        self.path = path
        self.identity = identity
        self.handle = handle
        source = DispatchSource.makeReadSource(
            fileDescriptor: listener,
            queue: DispatchQueue(label: "KirOS.TerminalSocket", qos: .userInitiated)
        )
        source.setEventHandler { [weak self] in self?.acceptOne(listener) }
        source.setCancelHandler {
            Darwin.close(listener)
            Self.remove(path, matching: identity)
        }
        source.activate()
        initialized = true
    }

    deinit { close() }

    func close() {
        lock.lock()
        defer { lock.unlock() }
        guard !closed else { return }
        closed = true
        source.cancel()
    }

    private var ownsSocket: Bool {
        lock.lock()
        defer { lock.unlock() }
        return !closed && SocketIdentity(path) == identity
    }

    private static func remove(_ path: String, matching identity: SocketIdentity?) {
        guard let identity, SocketIdentity(path) == identity else { return }
        _ = unlink(path)
    }

    private static func socketError() -> POSIXError {
        POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
    }

    static func configure(_ fd: Int32) -> Bool {
        let flags = fcntl(fd, F_GETFL)
        var one: Int32 = 1
        return flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0
            && fcntl(fd, F_SETFD, FD_CLOEXEC) == 0
            && setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size)) == 0
    }

    private func acceptOne(_ listener: Int32) {
        guard ownsSocket else { return }
        let fd = accept(listener, nil, nil)
        guard fd >= 0 else { return }
        defer { Darwin.close(fd) }

        var uid: uid_t = 0
        var gid: gid_t = 0
        guard getpeereid(fd, &uid, &gid) == 0, uid == geteuid(), Self.configure(fd) else { return }
        let deadline = ProcessInfo.processInfo.systemUptime + Self.timeout
        guard var received = Self.readRequest(fd, deadline: deadline) else { return }
        if bindPeer {
            var pid: Int32 = 0
            var size = socklen_t(MemoryLayout<Int32>.size)
            guard getsockopt(fd, SOL_LOCAL, LOCAL_PEERPID, &pid, &size) == 0, pid > 1 else { return }
            received["_verifiedPeer"] = pid
        }
        let request = received

        let pending = PendingReply()
        DispatchQueue.main.async { [weak self] in
            guard let self, self.ownsSocket, ProcessInfo.processInfo.systemUptime < deadline else {
                pending.resolve(["error": "session_offline"])
                return
            }
            self.handle(request, deadline, pending.resolve)
        }
        let remaining = max(0, deadline - ProcessInfo.processInfo.systemUptime)
        guard pending.ready.wait(timeout: .now() + remaining) == .success,
              let reply = pending.response(), ownsSocket else { return }
        Self.writeResponse(reply, to: fd, deadline: deadline)
    }

    private static func wait(_ fd: Int32, event: Int16, deadline: TimeInterval) -> Bool {
        var entry = pollfd(fd: fd, events: event, revents: 0)
        while true {
            let remaining = deadline - ProcessInfo.processInfo.systemUptime
            guard remaining > 0 else { return false }
            let ready = poll(&entry, 1, Int32((remaining * 1000).rounded(.up)))
            if ready < 0 && errno == EINTR { continue }
            return ready > 0 && entry.revents & event != 0
        }
    }

    static func readRequest(_ fd: Int32, deadline: TimeInterval) -> [String: Any]? {
        var frame = Data()
        var bytes = [UInt8](repeating: 0, count: 4096)
        while wait(fd, event: Int16(POLLIN), deadline: deadline) {
            let count = bytes.withUnsafeMutableBytes { recv(fd, $0.baseAddress, $0.count, 0) }
            if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard count > 0, frame.count + count <= maxFrame else { return nil }
            let received = bytes.prefix(count)
            if let newline = received.firstIndex(of: 10) {
                guard newline == received.endIndex - 1 else { return nil }
                frame.append(contentsOf: received[..<newline])
                return (try? JSONSerialization.jsonObject(with: frame)) as? [String: Any]
            }
            frame.append(contentsOf: received)
        }
        return nil
    }

    static func writeResponse(_ response: [String: Any], to fd: Int32, deadline: TimeInterval) {
        guard var frame = try? JSONSerialization.data(withJSONObject: response),
              frame.count < maxFrame else { return }
        frame.append(10)
        frame.withUnsafeBytes { bytes in
            var offset = 0
            while offset < bytes.count && wait(fd, event: Int16(POLLOUT), deadline: deadline) {
                let sent = send(fd, bytes.baseAddress?.advanced(by: offset), bytes.count - offset, 0)
                if sent < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard sent > 0 else { return }
                offset += sent
            }
        }
    }
}
