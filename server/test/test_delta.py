"""Table-driven tests of the delta rules (docs/data-model.md section 4)."""

import pytest

from services.delta import Play, Scan, apply_scan


def at(day, hour=21):
    return f"2030-01-{day:02d}T{hour:02d}:00:00Z"


def entry(plays=0, skips=0, pid="P1", added="2029-01-01T00:00:00Z", **dates):
    return {
        "persistent_id": pid,
        "played_count": plays,
        "skipped_count": skips,
        "date_added": added,
        "played_date": dates.get("played"),
        "skipped_date": dates.get("skipped"),
    }


def scan(day, device="mac-a", window=None, **kwargs):
    kwargs.setdefault("is_baseline", False)
    return Scan(
        device_id=device,
        collected_at=at(day),
        window_start=at(day - 1) if window is None else window,
        **kwargs,
    )


def baseline(day=1, device="mac-a", **kwargs):
    return Scan(device, at(day), None, is_baseline=True, **kwargs)


def run(*steps):
    """Apply (entry, scan) steps in order. Returns state and per-step deltas."""
    state, deltas = None, []
    for track, upload in steps:
        state, records = apply_scan(state, track, upload)
        deltas.append(sum(r.delta for r in records if r.kind == "play"))
    return state, deltas


SEQUENCES = {
    "first snapshot is a baseline only": (
        [(entry(11, played=at(1, 9)), baseline())],
        [0],
    ),
    "a rise is one record of the difference": (
        [(entry(11), baseline()), (entry(14), scan(2))],
        [0, 3],
    ),
    "unchanged count records nothing": (
        [(entry(11), baseline()), (entry(11), scan(2))],
        [0, 0],
    ),
    "single fall is only a possible reset": (
        [(entry(10), baseline()), (entry(2), scan(2))],
        [0, 0],
    ),
    "fall that recovers is not a reset": (
        [
            (entry(10), baseline()),
            (entry(2), scan(2)),
            (entry(10), scan(3)),
            (entry(11), scan(4)),
        ],
        [0, 0, 0, 1],
    ),
    "confirmed reset keeps plays made between the two snapshots": (
        [(entry(10), baseline()), (entry(0), scan(2)), (entry(3), scan(3))],
        [0, 0, 3],
    ),
    "confirmed reset then counting continues": (
        [
            (entry(10), baseline()),
            (entry(1), scan(2)),
            (entry(1), scan(3)),
            (entry(2), scan(4)),
        ],
        [0, 0, 0, 1],
    ),
    "re-running the upload that saw the drop does not confirm it": (
        [(entry(10), baseline()), (entry(2), scan(2)), (entry(2), scan(2))],
        [0, 0, 0],
    ),
    "incomplete snapshots are not evidence of a reset": (
        [
            (entry(10), baseline()),
            (entry(0), scan(2, complete=False)),
            (entry(0), scan(3, complete=False)),
            (entry(10), scan(4)),
        ],
        [0, 0, 0, 0],
    ),
    "second mac reporting synced plays is not counted twice": (
        [
            (entry(10), baseline()),
            (entry(10, pid="B1"), scan(2, "mac-b", first_for_device=True)),
            (entry(12), scan(3)),
            (entry(12, pid="B1"), scan(4, "mac-b")),
        ],
        [0, 0, 2, 0],
    ),
    "second mac behind then catching up": (
        [
            (entry(10), baseline()),
            (entry(8, pid="B1"), scan(2, "mac-b", first_for_device=True)),
            (entry(10, pid="B1"), scan(3, "mac-b")),
            (entry(11, pid="B1"), scan(4, "mac-b")),
        ],
        [0, 0, 0, 1],
    ),
    "second mac first upload only records what it sees": (
        [
            (entry(10), baseline()),
            (entry(15, pid="B1"), scan(3, "mac-b", first_for_device=True)),
        ],
        [0, 0],
    ),
    "second mac first upload with a recent play date counts one": (
        [
            (entry(10), baseline()),
            (
                entry(15, pid="B1", played=at(2, 22)),
                scan(3, "mac-b", first_for_device=True),
            ),
        ],
        [0, 1],
    ),
    "old-epoch mac still holding pre-reset counts records nothing": (
        [
            (entry(10), baseline()),
            (entry(10, pid="B1"), scan(2, "mac-b", first_for_device=True)),
            (entry(0), scan(3)),
            (entry(0), scan(4)),
            (entry(10, pid="B1"), scan(5, "mac-b")),
            # it has now synced the reset, plus one new play
            (entry(1, pid="B1"), scan(6, "mac-b")),
            (entry(1), scan(7)),
        ],
        [0, 0, 0, 0, 0, 1, 0],
    ),
    "re-added since the last scan counts all its plays": (
        [(entry(10), baseline()), (entry(4, pid="P2", added=at(1, 22)), scan(2))],
        [0, 4],
    ),
    "re-added earlier only restarts the counter": (
        [
            (entry(10), baseline()),
            (entry(4, pid="P2"), scan(2)),
            (entry(5, pid="P2"), scan(3)),
        ],
        [0, 0, 1],
    ),
    "new track added since the last scan": (
        [(entry(4, added=at(1, 22)), scan(2))],
        [4],
    ),
    "unknown old track played since the last scan counts one": (
        [(entry(40, played=at(1, 22)), scan(2))],
        [1],
    ),
    "unknown old track not played is history": ([(entry(40), scan(2))], [0]),
    "new track never played": ([(entry(0, added=at(1, 22)), scan(2))], [0]),
    "incomplete upload after the baseline is still counted": (
        [(entry(1), baseline()), (entry(2), scan(2, complete=False))],
        [0, 1],
    ),
}


@pytest.mark.parametrize(
    "steps,expected", SEQUENCES.values(), ids=list(SEQUENCES.keys())
)
def test_sequences(steps, expected):
    assert run(*steps)[1] == expected


@pytest.mark.parametrize(
    "steps,expected", SEQUENCES.values(), ids=list(SEQUENCES.keys())
)
def test_running_an_upload_again_changes_nothing(steps, expected):
    state = None
    for track, upload in steps:
        state, _ = apply_scan(state, track, upload)
        again, records = apply_scan(state, track, upload)
        assert again == state
        assert records == []


DATING = {
    "play date inside the window": (
        None,
        at(1, 23),
        (at(1, 23), "played_date", at(1)),
    ),
    "play that reached iCloud late pulls the window back": (
        at(1, 8),
        at(1, 12),
        (at(1, 12), "played_date", at(1, 8)),
    ),
    "late play with no earlier date": (
        None,
        at(1, 12),
        (at(1, 12), "played_date", at(1, 12)),
    ),
    "unchanged play date falls back to the scan": (
        at(1, 8),
        at(1, 8),
        (at(2), "scan", at(1)),
    ),
    "no play date": (None, None, (at(2), "scan", at(1))),
    "play date after the scan is ignored": (None, at(9), (at(2), "scan", at(1))),
}


@pytest.mark.parametrize("before,after,expected", DATING.values(), ids=list(DATING))
def test_dating(before, after, expected):
    state, _ = apply_scan(None, entry(1, played=before), baseline())
    _, records = apply_scan(state, entry(2, played=after), scan(2))

    assert [(r.occurred_at, r.time_source, r.window_start) for r in records] == [
        expected
    ]


def test_skips_are_counted_and_dated_separately():
    state, _ = apply_scan(None, entry(1, 0), baseline())
    _, records = apply_scan(
        state, entry(2, 3, played=at(1, 22), skipped=at(1, 23)), scan(2)
    )

    assert records == [
        Play("play", 0, 2, 1, at(1, 22), "played_date", at(1)),
        Play("skip", 0, 3, 3, at(1, 23), "skipped_date", at(1)),
    ]


def test_record_key_parts_after_a_reset_do_not_collide():
    state, _ = apply_scan(None, entry(3), baseline())
    state, first = apply_scan(state, entry(4), scan(2))
    state, _ = apply_scan(state, entry(0), scan(3))
    state, second = apply_scan(state, entry(3), scan(4))
    state, third = apply_scan(state, entry(4), scan(5))

    assert (first[0].epoch, first[0].high) == (0, 4)
    assert (second[0].epoch, second[0].high) == (1, 3)
    assert (third[0].epoch, third[0].high) == (1, 4)


def test_null_count_is_ignored():
    state, _ = apply_scan(None, entry(5), baseline())
    after, records = apply_scan(state, entry(None, None), scan(2))

    assert records == []
    assert after == state


def test_counter_first_seen_as_null_is_not_treated_as_zero():
    state, _ = apply_scan(None, entry(None, 0), baseline())
    _, records = apply_scan(state, entry(50, 0), scan(2))

    assert records == []


def test_nothing_to_store_for_all_null_counts():
    state, records = apply_scan(None, entry(None, None), baseline())

    assert state is None and records == []
