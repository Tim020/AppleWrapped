import time

import pytest

from db import keys
from services.ingest import ConflictError
from services.processor import Processor
from test.fixtures import Listener, at, track


@pytest.fixture
def listener(store):
    return Listener(store)


def test_baseline_then_plays_and_skips(listener):
    listener.upload(at(1), [track(1, played_count=11, skipped_count=1)])
    assert listener.records() == []

    listener.upload(
        at(2),
        [track(1, played_count=14, skipped_count=2, played_date=at(2, 9))],
    )

    [play] = listener.records()
    assert (play["delta"], play["count"], play["high"]) == (3, 3, 14)
    assert (play["occurred_at"], play["time_source"]) == (at(2, 9), "played_date")
    assert (play["window_start"], play["window_end"]) == (at(1), at(2))
    assert listener.counts("skip") == [1]


def test_identical_resend_does_not_double_count(listener):
    listener.upload(at(1), [track(1, played_count=1)])
    later = [track(1, played_count=3), track(2, played_count=0)]
    first = listener.upload(at(2), later)
    second = listener.upload(at(2), later)

    assert first == second == "processed"
    assert listener.counts() == [2]
    assert len(listener.tracks()) == 2


def test_track_order_does_not_make_a_resend_conflict(listener):
    tracks = [track(1), track(2)]

    assert listener.accept(at(1), tracks) == listener.accept(at(1), tracks[::-1])


def test_different_content_for_the_same_time_conflicts(listener):
    listener.accept(at(1), [track(1, played_count=1)])

    with pytest.raises(ConflictError):
        listener.accept(at(1), [track(1, played_count=2)])


@pytest.mark.parametrize(
    "method,collection",
    [
        ("insert_many", "records"),
        ("save_many", "state"),
        # after all records and state, before the header is marked processed
        ("replace", "accounts"),
    ],
)
def test_processing_resumes_after_a_failure(listener, monkeypatch, method, collection):
    listener.upload(at(1), [track(1, played_count=1)])
    key = listener.accept(
        at(2), [track(1, played_count=4), track(2, date_added=at(1, 22))]
    )
    real = getattr(listener.store, method)

    def interrupted(target, *args, **kwargs):
        if target == collection:
            raise ConnectionError("interrupted")
        return real(target, *args, **kwargs)

    monkeypatch.setattr(listener.store, method, interrupted)
    with pytest.raises(ConnectionError):
        listener.ingest.process(key)
    monkeypatch.setattr(listener.store, method, real)

    assert listener.ingest.process(key) == "processed"
    assert listener.counts() == [3]
    assert len(listener.tracks()) == 2


def test_late_upload_is_stored_without_records(listener):
    listener.upload(at(1), [track(1, played_count=1)])
    listener.upload(at(3), [track(1, played_count=2)])

    assert listener.upload(at(2), [track(1, played_count=9)]) == "late"
    assert listener.counts() == [1]


def test_processor_drains_in_collection_order(listener):
    listener.accept(at(3), [track(1, played_count=6)])
    listener.accept(at(1), [track(1, played_count=1)])
    listener.accept(at(2), [track(1, played_count=3)])

    assert Processor(listener.ingest).drain()

    assert listener.counts() == [2, 3]
    assert not [u for _, u in listener.ingest.pending() if u == listener.user_id]


def test_processor_thread_resumes_pending_uploads(listener):
    key = listener.accept(at(1), [track(1)])
    processor = Processor(listener.ingest)
    processor.start()
    try:
        for _ in range(100):
            if listener.store.get("uploads", key)[0]["status"] == "processed":
                break
            time.sleep(0.1)
    finally:
        processor.stop()

    assert listener.store.get("uploads", key)[0]["status"] == "processed"


def test_reset_is_confirmed_by_a_second_snapshot(listener):
    for day, count in ((1, 10), (2, 0), (3, 2), (4, 3)):
        listener.upload(at(day), [track(1, played_count=count)])

    assert sorted(listener.counts()) == [1, 2]


def test_metadata_edit_keeps_the_track(listener):
    listener.upload(at(1), [track(1, played_count=1)])
    listener.upload(at(2), [track(1, played_count=2, name="Paper Lanterns")])

    [only] = listener.tracks()
    assert only["name"] == "Paper Lanterns"
    assert only["metadata_at"] == at(2)


def test_readded_track_is_matched_by_metadata(listener):
    listener.upload(at(1), [track(1, played_count=10)])
    listener.upload(
        at(2),
        [track(1, persistent_id="ABCDEF", played_count=2, date_added=at(1, 22))],
    )

    assert len(listener.tracks()) == 1
    assert listener.counts() == [2]


def test_identical_copies_are_separate_tracks(listener):
    copies = [track(1, persistent_id=pid, played_count=1) for pid in ("AAAA", "BBBB")]
    listener.upload(at(1), copies)
    listener.upload(at(2), copies)

    assert len(listener.tracks()) == 2
    assert listener.records() == []


def test_copy_returning_after_its_replacement_becomes_its_own_track(listener):
    original = track(1, persistent_id="AAAA", played_count=5)
    replacement = track(1, persistent_id="BBBB", played_count=5)
    listener.upload(at(1), [original])
    listener.upload(at(2), [replacement])
    listener.upload(at(3), [original, replacement])
    listener.upload(at(4), [original, replacement])

    assert len(listener.tracks()) == 2
    assert listener.records() == []


def test_second_mac_does_not_count_synced_plays_twice(listener):
    _, second = listener.add_device()
    listener.upload(at(1), [track(1, played_count=10)])
    listener.upload(at(2), [track(1, persistent_id="B1", played_count=10)], second)
    listener.upload(at(3), [track(1, played_count=12)])
    listener.upload(at(4), [track(1, persistent_id="B1", played_count=12)], second)

    assert listener.counts() == [2]
    assert len(listener.tracks()) == 1


def test_separate_library_has_its_own_baseline_but_shares_tracks(listener):
    _, other = listener.add_device(new_library=True)
    listener.upload(at(1), [track(1, played_count=10)])
    listener.upload(at(2), [track(1, persistent_id="B1", played_count=30)], other)

    assert listener.records() == []
    assert len(listener.tracks()) == 1


def test_raw_chunks_expire_after_six_months(listener, monkeypatch):
    import services.ingest

    monkeypatch.setattr(services.ingest, "CHUNK_TRACKS", 2)
    key = listener.accept(at(1), [track(n) for n in range(1, 6)])
    header = listener.store.get("uploads", key)[0]
    assert header["chunks"] == 3

    from couchbase.options import GetOptions
    from couchbase.transcoder import RawBinaryTranscoder

    chunk = listener.store.collection("uploads").get(
        keys.raw_chunk(listener.user_id, listener.device_id, "apple_music", at(1), 2),
        GetOptions(with_expiry=True, transcoder=RawBinaryTranscoder()),
    )
    days = (chunk.expiry_time.timestamp() - time.time()) / 86400
    assert 182.9 < days < 183.1
    assert listener.ingest.process(key) == "processed"
    assert len(listener.tracks()) == 5
