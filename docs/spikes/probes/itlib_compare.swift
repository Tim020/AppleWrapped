// Compares iTunesLibrary.framework with a dump_scripting.js dump.
// Prints only booleans and percentages: no values, names, IDs or totals.
import Foundation
import iTunesLibrary

struct Dump: Decodable {
    let id: [String]
    let plays: [Int?]
    let skips: [Int?]
    let played: [Double?]
}

func pct(_ n: Int, _ d: Int) -> String {
    d == 0 ? "n/a" : String(format: "%.2f%%", 100 * Double(n) / Double(d))
}

guard CommandLine.arguments.count == 2,
      let data = FileManager.default.contents(atPath: CommandLine.arguments[1]),
      let dump = try? JSONDecoder().decode(Dump.self, from: data) else {
    print("usage: itlib_compare <dump.json>")
    exit(2)
}

let start = Date()
let lib: ITLibrary
do {
    lib = try ITLibrary(apiVersion: "1.0")
} catch {
    let e = error as NSError
    print("init_ok=false domain=\(e.domain) code=\(e.code)")
    exit(1)
}
let items = lib.allMediaItems
print("init_ok=true")
print(String(format: "load_seconds=%.1f", Date().timeIntervalSince(start)))

var byID: [String: ITLibMediaItem] = [:]
for item in items {
    byID[String(format: "%016llX", item.persistentID.uint64Value)] = item
}

var joined = 0, plays = 0, skips = 0, dates = 0, dated = 0, datesMissing = 0
for (i, id) in dump.id.enumerated() {
    guard let item = byID[id] else { continue }
    joined += 1
    if item.playCount == (dump.plays[i] ?? 0) { plays += 1 }
    if Int(item.skipCount) == (dump.skips[i] ?? 0) { skips += 1 }
    switch (item.lastPlayedDate, dump.played[i]) {
    case (nil, nil): break
    case let (a?, b?):
        dated += 1
        if abs(a.timeIntervalSince1970 - b) <= 2 { dates += 1 }
    default: datesMissing += 1
    }
}

print("scripting_ids_all_16_hex=\(dump.id.allSatisfy { $0.count == 16 })")
print("item_count_equal=\(items.count == dump.id.count)")
print("scripting_ids_found_in_framework=\(pct(joined, dump.id.count))")
print("framework_items_found_in_scripting=\(pct(joined, items.count))")
print("play_count_match=\(pct(plays, joined))")
print("skip_count_match=\(pct(skips, joined))")
print("last_played_within_2s=\(pct(dates, dated))")
print("last_played_present_in_only_one=\(pct(datesMissing, joined))")
print("any_artwork_available=\(items.contains { $0.hasArtworkAvailable })")
print("artwork_available=\(pct(items.filter { $0.hasArtworkAvailable }.count, items.count))")
// Artwork bytes are loaded for a small sample only.
let sample = items.filter { $0.hasArtworkAvailable }.prefix(20)
print("sample_artwork_has_bytes=\(pct(sample.filter { $0.artwork?.imageData != nil }.count, sample.count))")
print("any_cloud_item=\(items.contains { $0.isCloud })")
