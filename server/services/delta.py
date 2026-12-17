"""
The delta rules of docs/data-model.md section 4, with no I/O.

`apply_scan` takes the counter state of one track in one library plus what one
device reported, and returns the new state and the play/skip records to write.
"""

from copy import deepcopy
from dataclasses import dataclass


CALC_VERSION = 1

# kind -> (count field, date field) in the upload format
KINDS = {
    "play": ("played_count", "played_date"),
    "skip": ("skipped_count", "skipped_date"),
}


@dataclass(frozen=True)
class Scan:
    """What is true of a whole upload. Timestamps are normalised UTC strings."""

    device_id: str
    collected_at: str
    window_start: str | None
    # True if this upload creates the library's baseline
    is_baseline: bool
    # True if the library has a baseline but has never processed this device
    first_for_device: bool = False
    complete: bool = True


@dataclass(frozen=True)
class Play:
    """One record to write: plays or skips a track gained"""

    kind: str
    epoch: int
    high: int
    delta: int
    occurred_at: str
    time_source: str
    window_start: str | None


def _new_view(count, epoch):
    return {"seen": count, "epoch": epoch, "drop_at": None, "drop_count": None}


def _clear_drop(view):
    view["drop_at"] = None
    view["drop_count"] = None


def _rise(counter, count):
    """Plays above the library's high water mark"""
    delta = max(count - counter["high"], 0)
    counter["high"] += delta
    return delta


def _start_counter(count, date, added_recently, scan):
    """A counter this library has never held a value for"""
    recent_date = bool(date and scan.window_start and date > scan.window_start)

    if scan.is_baseline:
        delta = 0
    elif scan.first_for_device:
        delta = 1 if recent_date else 0
    elif added_recently:
        delta = count
    else:
        delta = 1 if recent_date else 0

    counter = {"high": count, "epoch": 0, "last_date": date}
    return counter, _new_view(count, 0), min(delta, count)


def _advance_counter(counter, view, count, date, pid_changed, added_recently, scan):
    """Apply one row of the counting table to an existing counter and device view"""
    if view is None:
        if scan.first_for_device:
            recent_date = bool(date and scan.window_start and date > scan.window_start)
            delta = 1 if recent_date and count > counter["high"] else 0
            counter["high"] = max(counter["high"], count)
            return _new_view(count, counter["epoch"]), delta
        view = _new_view(-1, counter["epoch"])

    if pid_changed and count < counter["high"]:
        # The track was removed and added again, so its counter restarted
        counter["epoch"] += 1
        counter["high"] = 0 if added_recently else count
        delta = _rise(counter, count)
        return _new_view(count, counter["epoch"]), delta

    if view["epoch"] != counter["epoch"]:
        # Another device applied a reset this one may not have synced yet
        if count >= view["seen"]:
            view["seen"] = count
            _clear_drop(view)
            return view, 0
        delta = _rise(counter, count)
        return _new_view(count, counter["epoch"]), delta

    if count >= view["seen"]:
        delta = _rise(counter, count)
        view["seen"] = count
        _clear_drop(view)
        return view, delta

    # The count fell. Only complete snapshots are evidence of a reset.
    if not scan.complete:
        return view, 0
    if view["drop_at"] is None:
        view["drop_at"] = scan.collected_at
        view["drop_count"] = count
        return view, 0
    if view["drop_at"] >= scan.collected_at:
        # The upload that noticed the drop is being run again
        return view, 0

    counter["epoch"] += 1
    counter["high"] = view["drop_count"]
    delta = _rise(counter, count)
    return _new_view(count, counter["epoch"]), delta


def _date_record(kind, counter, delta, date, previous_date, scan):
    window_start = scan.window_start
    if date and (previous_date is None or date > previous_date):
        occurred_at, time_source = date, KINDS[kind][1]
        if window_start and occurred_at < window_start:
            window_start = previous_date or occurred_at
    else:
        occurred_at, time_source = scan.collected_at, "scan"

    return Play(
        kind=kind,
        epoch=counter["epoch"],
        high=counter["high"],
        delta=delta,
        occurred_at=occurred_at,
        time_source=time_source,
        window_start=window_start,
    )


def apply_scan(state: dict | None, entry: dict, scan: Scan):
    """
    Args:
        state: {"play": counter, "skip": counter, "devices": {...}} or None.
            Not modified. Other keys are carried over.
        entry: the track as uploaded
        scan: facts about the upload

    Returns:
        (state, records). The state is None if there is nothing to store, and
        equals the input if nothing needs writing.
    """
    new_state = deepcopy(state) if state else {"devices": {}}
    device = new_state["devices"].get(scan.device_id) or {}
    previous_pid = device.get("persistent_id")
    pid_changed = previous_pid not in (None, entry["persistent_id"])
    added = entry.get("date_added")
    added_recently = bool(added and scan.window_start and added > scan.window_start)
    records = []

    for kind, (count_field, date_field) in KINDS.items():
        count = entry.get(count_field)
        if count is None:
            continue

        date = entry.get(date_field)
        if date and date > scan.collected_at:
            date = None

        counter = new_state.get(kind)
        if counter is None:
            previous_date = None
            counter, view, delta = _start_counter(count, date, added_recently, scan)
        else:
            previous_date = counter["last_date"]
            view, delta = _advance_counter(
                counter,
                device.get(kind),
                count,
                date,
                pid_changed,
                added_recently,
                scan,
            )
            if date and (previous_date is None or date > previous_date):
                counter["last_date"] = date

        new_state[kind] = counter
        device[kind] = view
        if delta > 0:
            records.append(
                _date_record(kind, counter, delta, date, previous_date, scan)
            )

    if not any(kind in new_state for kind in KINDS):
        return state, records

    device["persistent_id"] = entry["persistent_id"]
    new_state["devices"][scan.device_id] = device
    return new_state, records
