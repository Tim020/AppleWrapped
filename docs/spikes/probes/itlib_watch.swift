// Watches one track through iTunesLibrary.framework. Read-only.
// Usage: itlib_watch <16-hex persistent ID> [seconds]
// Prints only whether the play count / last played date changed since start.
import Foundation
import iTunesLibrary

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments
guard args.count >= 2, let wanted = UInt64(args[1], radix: 16) else {
    print("usage: itlib_watch <persistent ID> [seconds]")
    exit(2)
}
let seconds = args.count > 2 ? Double(args[2]) ?? 600 : 600

let lib: ITLibrary
do {
    lib = try ITLibrary(apiVersion: "1.0")
} catch {
    let e = error as NSError
    print("init_ok=false domain=\(e.domain) code=\(e.code)")
    exit(1)
}

func read() -> (plays: Int, last: Date?)? {
    lib.allMediaItems
        .first { $0.persistentID.uint64Value == wanted }
        .map { (Int($0.playCount), $0.lastPlayedDate) }
}

guard let first = read() else {
    print("track_found=false")
    exit(1)
}

func report(_ reason: String) {
    let ok = lib.reloadData()
    let now = read()
    let time = ISO8601DateFormatter().string(from: Date())
    print("\(time) \(reason) reload_ok=\(ok) play_count_changed=\(now?.plays != first.plays) last_played_changed=\(now?.last != first.last)")
}

let changes = DistributedNotificationCenter.default().addObserver(
    forName: .ITLibraryDidChange, object: nil, queue: .main
) { _ in report("change_notification") }
let timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in report("timer") }

print("watching for \(Int(seconds))s")
RunLoop.main.run(until: Date(timeIntervalSinceNow: seconds))
timer.invalidate()
DistributedNotificationCenter.default().removeObserver(changes)
