import Darwin
import Foundation

enum IslandCommand {
    enum Failure: String, LocalizedError {
        case unavailable = "The command could not start."
        case timedOut = "The command timed out."
        case tooMuchOutput = "The command returned too much data."
        case readFailed = "The command output could not be read."

        var errorDescription: String? { rawValue }
    }

    static func run(
        _ executable: String, _ arguments: [String], _ environment: [String: String],
        includeErrors: Bool = false, timeout: DispatchTimeInterval = .seconds(5), outputLimit: Int = 4 * 1024 * 1024
    ) throws(Failure) -> (status: Int32, data: Data) {
        let process = Process()
        let output = Pipe()
        let exited = DispatchSemaphore(value: 0)
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.environment = environment
        process.standardInput = FileHandle.nullDevice
        process.standardError = includeErrors ? output : FileHandle.nullDevice
        process.standardOutput = output
        process.terminationHandler = { _ in exited.signal() }
        let deadline = DispatchTime.now() + timeout
        do { try process.run() } catch { throw .unavailable }
        let pid = process.processIdentifier
        let signalTarget = getpgid(pid) == pid ? -pid : pid
        defer {
            if process.isRunning {
                // Wake a waiting shell's traps by terminating its private child group.
                kill(signalTarget, SIGTERM)
                if exited.wait(timeout: .now() + .milliseconds(500)) == .timedOut, process.isRunning {
                    kill(signalTarget, SIGKILL)
                }
            }
        }
        try? output.fileHandleForWriting.close()
        let fd = output.fileHandleForReading.fileDescriptor
        // A child or descendant may keep stdout open after the main process stops.
        guard fcntl(fd, F_SETFL, O_NONBLOCK) != -1 else { throw .readFailed }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 16 * 1024)
        while true {
            let now = DispatchTime.now().uptimeNanoseconds
            guard now < deadline.uptimeNanoseconds else { throw .timedOut }
            let remaining = (deadline.uptimeNanoseconds - now + 999_999) / 1_000_000
            var ready = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let polled = poll(&ready, 1, Int32(clamping: remaining))
            if polled == 0 { throw .timedOut }
            if polled < 0 {
                if errno == EINTR { continue }
                throw .readFailed
            }
            let count = read(fd, &buffer, buffer.count)
            if count == 0 { break }
            if count < 0 {
                if errno == EINTR || errno == EAGAIN { continue }
                throw .readFailed
            }
            guard count <= outputLimit - data.count else { throw .tooMuchOutput }
            data.append(buffer, count: count)
        }
        guard exited.wait(timeout: deadline) == .success else { throw .timedOut }
        return (process.terminationStatus, data)
    }
}
