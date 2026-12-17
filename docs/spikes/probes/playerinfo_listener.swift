// Listens for Music's distributed notifications. Read-only; exits by itself.
// Usage: playerinfo_listener [seconds] [--check-id] [--show-values] [--library-change]
//   --check-id     on each event, compare the payload PersistentID with what
//                  AppleScript reports for the current track (prints true/false)
//   --show-values  also print payload values. These are personal listening data:
//                  keep the output local and never paste it into the repo.
//   --library-change  also log the library change notification (the string
//                  behind ITLibraryDidChangeNotification); needs no framework
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let args = Array(CommandLine.arguments.dropFirst())
let seconds = args.compactMap { Double($0) }.first ?? 600
let checkID = args.contains("--check-id")
let showValues = args.contains("--show-values")

func currentTrackID() -> String? {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    p.arguments = ["-e", "tell application \"Music\" to get persistent ID of current track"]
    let out = Pipe()
    p.standardOutput = out
    p.standardError = Pipe()
    guard (try? p.run()) != nil else { return nil }
    let data = out.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    guard p.terminationStatus == 0 else { return nil }
    return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
}

// The payload ID is expected to be a signed 64-bit number; AppleScript uses hex.
func hexID(_ value: Any?) -> String? {
    guard let n = value as? NSNumber else { return nil }
    return String(format: "%016llX", UInt64(bitPattern: n.int64Value))
}

let center = DistributedNotificationCenter.default()
var events = 0
let observers = ["com.apple.Music.playerInfo", "com.apple.iTunes.playerInfo"].map { name in
    center.addObserver(forName: Notification.Name(name), object: nil, queue: .main) { note in
        events += 1
        let info = note.userInfo ?? [:]
        let keys = info.keys.map { "\($0)" }.sorted()
        print("\(ISO8601DateFormatter().string(from: Date())) \(note.name.rawValue)")
        print("  keys: \(keys.joined(separator: ", "))")
        print("  state: \(info["Player State"] ?? "none")")
        let id = hexID(info["PersistentID"])
        let type = info["PersistentID"].map { "\(Swift.type(of: $0))" } ?? "missing"
        print("  PersistentID: \(id == nil ? "not numeric or missing" : "numeric") (\(type))")
        if checkID, let id {
            print("  matches_applescript_current_track: \(currentTrackID().map { "\($0 == id)" } ?? "unavailable")")
        }
        if showValues {
            for key in keys { print("    \(key) = \(info[AnyHashable(key)] ?? "")") }
        }
    }
}

var changes = 0
let changeObserver = args.contains("--library-change")
    ? center.addObserver(
        forName: Notification.Name("com.apple.AMPLibraryAgent.libraryChanged"), object: nil, queue: .main
    ) { _ in
        changes += 1
        print("\(ISO8601DateFormatter().string(from: Date())) library_changed")
    }
    : nil

print("listening for \(Int(seconds))s")
RunLoop.main.run(until: Date(timeIntervalSinceNow: seconds))
observers.forEach { center.removeObserver($0) }
if let changeObserver { center.removeObserver(changeObserver) }
print("done, events=\(events) library_changes=\(changes)")
