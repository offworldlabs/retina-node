"""Tests for the record-once IQ saver. Run: python3 -m pytest iq-recorder/test -q"""

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import blah2_iq  # noqa: E402
import iq_recorder as R  # noqa: E402
from fake_cache import FakeCache  # noqa: E402

GB = R.GB


class Node:
    """A pretend node: a cache being written, a flags folder, a recordings folder, and a free-space dial."""

    def __init__(self, tmp, n_slots=8, n_samples=1000, cpi=0.5):
        self.flags = tmp / "flags"
        self.flags.mkdir()
        (self.flags / "developer-mode").touch()
        self.cache = FakeCache(str(tmp / "blah2-iq"), n_slots=n_slots, n_samples=n_samples, cpi=cpi)
        self.free = 20 * GB
        self.settings = R.Settings(record_dir=str(tmp / "rec"), flags_dir=str(self.flags),
                                   cache_path=str(tmp / "blah2-iq"), poll_seconds=0.005, stall_seconds=1.0)
        self.rec = R.Recorder(self.settings, free=lambda _p: self.free)
        self._stop = threading.Event()
        self._writer = None

    def write_frames(self, every=0.01):
        def run():
            while not self._stop.is_set():
                self.cache.write_frame()
                time.sleep(every)
        self._writer = threading.Thread(target=run, daemon=True)
        self._writer.start()

    def close(self):
        self._stop.set()
        if self._writer:
            self._writer.join(2)
        self.rec.cancel()
        self.rec.join(2)
        self.cache.close()


@pytest.fixture
def node(tmp_path):
    n = Node(tmp_path)
    yield n
    n.close()


def frames_in(folder):
    return sorted(f for f in os.listdir(folder) if f.endswith(".iq"))


def manifest(folder):
    with open(os.path.join(folder, "recording.json")) as f:
        return json.load(f)


def test_fake_cache_matches_the_reader(node):
    for _ in range(5):
        node.cache.write_frame()
    with blah2_iq.IqCache(node.settings.cache_path) as c:
        assert (c.fs, c.cpi, c.n_samples, c.n_slots, c.image_tag) == (2000000, 0.5, 1000, 8, "blah2:test")
        ids = [f.cpi_id for f in c.index()]
        assert ids == [0, 1, 2, 3, 4]
        assert bytes(c.read(c.index()[2].timestamp).tobytes()) == FakeCache.pattern(2, 1000)
        assert c.tuning()[0]["fc"] == 503000000


def test_settings_cannot_lower_the_floors():
    s = R.Settings(min_free_start_gb=1, min_free_stop_gb=0.1, max_minutes=600)
    assert s.min_free_stop_gb == 5.0 and s.min_free_start_gb == 7.0 and s.max_minutes == 30.0


def test_records_once_for_the_set_time_then_stops(node):
    node.write_frames()
    assert node.rec.arm(0, 0.01) == []  # 0.6 s
    node.rec.join(5)
    st = node.rec.snapshot()
    assert st.phase == "done" and st.stop_reason == "finished: full length recorded"
    files = frames_in(st.folder)
    assert 20 <= len(files) <= 70 and st.frames_saved == len(files) and st.frames_lost == 0
    m = manifest(st.folder)
    assert m["complete"] and m["frames_saved"] == len(files) and m["cpi"] == 0.5 and m["blah2_image"] == "blah2:test"
    assert Path(st.folder, "config.yml").read_text() == "capture:\n  fs: 2000000\n"
    # it stops: more frames arriving afterwards are not saved
    time.sleep(0.2)
    assert frames_in(st.folder) == files


def test_saved_frames_are_exact_copies_and_only_new_ones(node):
    for _ in range(6):
        node.cache.write_frame()  # backlog before the recording starts
    node.write_frames()
    assert node.rec.arm(0, 0.005) == []
    node.rec.join(5)
    folder = node.rec.snapshot().folder
    files = frames_in(folder)
    assert files
    for name in files:
        cpi_id = (int(name[:-3]) - 1_700_000_000_000) // 500
        assert cpi_id >= 5, "a frame from before the start was saved"
        assert Path(folder, name).read_bytes() == FakeCache.pattern(cpi_id, 1000)


def test_refuses_outside_developer_mode(node):
    os.remove(node.flags / "developer-mode")
    assert any("developer mode" in r for r in node.rec.arm(0, 1))
    assert not os.path.exists(node.settings.record_dir) or os.listdir(node.settings.record_dir) == []


@pytest.mark.parametrize("free_gb,minutes,expect", [(11.9, 1, "needed to start"), (13, 14, "would leave less than")])
def test_refuses_when_space_is_short(tmp_path, free_gb, minutes, expect):
    n = Node(tmp_path, n_samples=1_000_000)  # the real frame size: 8 MB per 0.5 s, 0.96 GB a minute
    try:
        n.cache.write_frame()
        n.free = free_gb * GB
        reasons = n.rec.arm(0, minutes)
        assert len(reasons) == 1 and expect in reasons[0]
        assert n.rec.snapshot().phase == "idle"
    finally:
        n.close()


def test_real_rate_is_about_a_gigabyte_a_minute(tmp_path):
    n = Node(tmp_path, n_samples=1_000_000)
    try:
        with blah2_iq.IqCache(n.settings.cache_path) as c:
            assert R.bytes_per_second(c) == 16_000_000
        n.free = 19 * GB
        assert R.preflight(n.settings, 10, lambda _p: n.free) == []   # 8.9 GiB, leaves 10.1
        assert R.preflight(n.settings, 15, lambda _p: n.free) == []   # 13.4 GiB, leaves 5.6
        n.free = 18 * GB
        assert R.preflight(n.settings, 15, lambda _p: n.free) != []   # would leave 4.6, under the floor
    finally:
        n.close()


def test_stops_at_the_free_space_floor(node):
    node.write_frames()
    assert node.rec.arm(0, 1) == []
    time.sleep(0.25)
    node.free = 5 * GB  # another writer filled the partition
    node.rec.join(5)
    st = node.rec.snapshot()
    assert st.phase == "done" and "free-space floor" in st.stop_reason
    assert manifest(st.folder)["complete"]


@pytest.mark.parametrize("flag", ["install.lock", "mender-update.status"])
def test_will_not_start_and_stops_for_an_update(node, flag):
    node.write_frames()
    body = json.dumps({"state": "downloading", "ts": datetime.now(timezone.utc).isoformat()})
    (node.flags / flag).write_text(body)
    assert any("update" in r or "install" in r for r in node.rec.arm(0, 1))
    os.remove(node.flags / flag)
    assert node.rec.arm(0, 1) == []
    time.sleep(0.2)
    (node.flags / flag).write_text(body)
    node.rec.join(5)
    st = node.rec.snapshot()
    assert st.phase == "done" and ("update" in st.stop_reason or "install" in st.stop_reason)
    assert st.frames_saved > 0


def test_update_status_rules_match_retina_gui(node):
    f = node.flags / "mender-update.status"
    f.write_text(json.dumps({"state": "x", "ts": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()}))
    assert R.update_in_progress(node.settings) is None          # stale, as in retina-gui
    f.write_text("not json")
    assert "may be in progress" in R.update_in_progress(node.settings)  # unreadable: fail safe
    f.write_text(json.dumps({"state": "x"}))
    assert R.update_in_progress(node.settings) is not None      # no timestamp: fail safe


def test_delay_then_recheck_and_cancel(node):
    node.write_frames()
    assert node.rec.arm(0.01, 0.005) == []
    assert node.rec.snapshot().phase == "armed"
    assert node.rec.arm(0, 1) == ["A recording is already armed or running."]
    os.remove(node.flags / "developer-mode")  # changes during the delay
    node.rec.join(5)
    st = node.rec.snapshot()
    assert st.phase == "done" and st.stop_reason == "refused at start time" and st.folder is None
    (node.flags / "developer-mode").touch()
    assert node.rec.arm(1, 1) == []
    node.rec.cancel()
    node.rec.join(5)
    assert node.rec.snapshot().stop_reason == "cancelled before it started"


def test_stops_when_blah2_goes_quiet(node):
    node.cache.write_frame()
    assert node.rec.arm(0, 1) == []
    node.rec.join(5)
    assert "no new data" in node.rec.snapshot().stop_reason


def test_lapped_frames_are_counted_not_saved_wrong(tmp_path):
    n = Node(tmp_path, n_slots=4)
    try:
        n.settings.poll_seconds = 0.05
        n.write_frames(every=0.002)  # far faster than the saver looks: it must lose some
        assert n.rec.arm(0, 0.01) == []
        n.rec.join(5)
        st = n.rec.snapshot()
        assert st.frames_lost > 0
        for name in frames_in(st.folder):
            cpi_id = (int(name[:-3]) - 1_700_000_000_000) // 500
            assert Path(st.folder, name).read_bytes() == FakeCache.pattern(cpi_id, 1000)
    finally:
        n.close()


def test_a_saved_cpi_is_never_overwritten(node):
    """blah2 restarts and, in this stand-in, reuses timestamps. The first copy must survive."""
    node.cache.write_frame()
    assert node.rec.arm(0, 0.02) == []
    time.sleep(0.1)
    first = node.cache.write_frame(timestamp=42)
    time.sleep(0.15)
    node.cache.write_frame(timestamp=42)   # a different CPI claiming the same time
    time.sleep(0.15)
    node.rec.cancel()
    node.rec.join(5)
    st = node.rec.snapshot()
    assert Path(st.folder, "42.iq").read_bytes() == FakeCache.pattern(first, 1000)
    assert st.frames_lost == 1 and st.frames_saved == 1


@pytest.mark.parametrize("free_gb,expect", [(19, 15.0), (15, 11.0), (12.0, 7.5), (11.9, 0.0), (40, 15.0)])
def test_how_long_it_can_record_follows_free_space(tmp_path, free_gb, expect):
    """Real frame size: 16 MB a second. Always leaves the 5 GB floor, capped at 15 minutes."""
    n = Node(tmp_path, n_samples=1_000_000)
    try:
        n.free = free_gb * GB
        limit = R.max_minutes_now(n.settings, lambda _p: n.free)
        assert limit == expect
        if limit:
            assert R.preflight(n.settings, limit, lambda _p: n.free) == [], "the offered length must be accepted"
    finally:
        n.close()


def test_no_cache_means_no_recording_time(node):
    node.settings.cache_path = node.settings.cache_path + ".missing"
    assert R.max_minutes_now(node.settings, lambda _p: 20 * GB) == 0.0


def test_one_button_records_the_maximum_and_says_where(node):
    node.write_frames()
    node.settings.max_minutes = 0.5           # tiny frames: space is never the limit, the cap is
    node.settings.host_record_dir = "/data/iq-recordings"
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(node.rec))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "Start recording</button>" in page and "Will record for 0.5 minutes (the limit)" in page
        assert 'http-equiv="refresh"' not in page
        urllib.request.urlopen(urllib.request.Request(base + "/start", data=b"delay=0&minutes=max", method="POST"))
        time.sleep(0.3)
        st = json.loads(urllib.request.urlopen(base + "/status").read())
        assert st["phase"] == "recording" and st["minutes"] == 0.5
        name = os.path.basename(st["folder"])
        assert st["saved_in"] == f"/data/iq-recordings/{name}"
        page = urllib.request.urlopen(base + "/").read().decode()
        assert f"Saving to:</b> <code>/data/iq-recordings/{name}</code>" in page and 'http-equiv="refresh"' in page
        node.rec.cancel()
        node.rec.join(5)
        page = urllib.request.urlopen(base + "/").read().decode()
        assert f"Saved in:</b> <code>/data/iq-recordings/{name}</code>" in page
        assert page.count(f"/data/iq-recordings/{name}") == 2      # status box and the recordings list
    finally:
        server.shutdown()


def test_delete_only_touches_recordings(node, tmp_path):
    node.write_frames()
    assert node.rec.arm(0, 0.004) == []
    node.rec.join(5)
    name = os.path.basename(node.rec.snapshot().folder)
    outside = tmp_path / "keep.txt"
    outside.write_text("x")
    for bad in ["..", "../flags", "rec-20260101T000000Z/..", "/etc", "", name + "/"]:
        assert R.delete_recording(node.settings, bad, None) is not None
    assert outside.exists() and (node.flags / "developer-mode").exists()
    assert [r["name"] for r in R.list_recordings(node.settings)] == [name]
    assert R.delete_recording(node.settings, name, node.rec.snapshot().folder) == "That recording is still running."
    assert R.delete_recording(node.settings, name, None) is None
    assert R.list_recordings(node.settings) == []


def test_page_and_posts(node):
    node.write_frames()
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(node.rec))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "Raw signal recorder" in page and "Arm one recording" in page and "Start recording</button>" in page
        assert "Or start later" in page and "<details" not in page  # the delayed start is always in view
        req = urllib.request.Request(base + "/start", data=b"delay=0&minutes=0.005", method="POST",
                                     headers={"Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403 and node.rec.snapshot().phase == "idle"
        urllib.request.urlopen(urllib.request.Request(base + "/start", data=b"delay=0&minutes=0.005", method="POST"))
        node.rec.join(5)
        status = json.loads(urllib.request.urlopen(base + "/status").read())
        assert status["phase"] == "done" and status["recordings"][0]["complete"]
        os.remove(node.flags / "developer-mode")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/")
        assert e.value.code == 404
    finally:
        server.shutdown()


def test_download_is_the_whole_recording_as_one_tar(node, tmp_path):
    import io
    import tarfile
    node.write_frames()
    assert node.rec.arm(0, 0.004) == []
    node.rec.join(5)
    folder = node.rec.snapshot().folder
    name = os.path.basename(folder)
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(node.rec))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert f'href="download?name={name}"' in urllib.request.urlopen(base + "/").read().decode()
        resp = urllib.request.urlopen(f"{base}/download?name={name}")
        data = resp.read()
        # the promised length is exact, so a cut-off download is noticed
        assert int(resp.headers["Content-Length"]) == len(data)
        assert resp.headers["Content-Disposition"] == f'attachment; filename="{name}.tar"'
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            got = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        want = {f"{name}/{f}": Path(folder, f).read_bytes() for f in os.listdir(folder)}
        assert got == want and len(got) >= 3
        for bad in ["..", "../flags", "rec-20260101T000000Z", ""]:
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(f"{base}/download?name={bad}")
            assert e.value.code == 404
        os.remove(node.flags / "developer-mode")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{base}/download?name={name}")
        assert e.value.code == 404
    finally:
        server.shutdown()


@pytest.mark.parametrize("sizes", [[], [0], [1], [511, 512, 513], [8_000_000] * 3 + [1234, 77]])
def test_tar_size_is_exact(tmp_path, sizes):
    import io
    folder = tmp_path / "rec-20260101T000000Z"
    folder.mkdir()
    for i, n in enumerate(sizes):
        (folder / f"{i}.iq").write_bytes(b"x" * n)
    members = R.tar_members(str(folder))
    out = io.BytesIO()
    R.write_tar(str(folder), members, out)
    assert R.tar_size(members) == len(out.getvalue())


def test_a_recording_in_progress_cannot_be_downloaded(node):
    node.write_frames()
    assert node.rec.arm(0, 1) == []
    for _ in range(200):
        if node.rec.snapshot().phase == "recording":
            break
        time.sleep(0.01)
    st = node.rec.snapshot()
    assert R.recording_folder(node.settings, os.path.basename(st.folder), st.folder) == (None, "That recording is still running.")


def test_deleting_the_last_recording_clears_its_announcement(node):
    node.write_frames()
    assert node.rec.arm(0, 0.004) == []
    node.rec.join(5)
    name = os.path.basename(node.rec.snapshot().folder)
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(node.rec))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/delete", data=f"name={name}".encode(), method="POST"))
        status = json.loads(urllib.request.urlopen(base + "/status").read())
        assert status["phase"] == "idle" and status["saved_in"] is None and status["recordings"] == []
        assert "Saved in" not in urllib.request.urlopen(base + "/").read().decode()
    finally:
        server.shutdown()


# -- the node id in a recording's name ------------------------------------------------

def test_a_recording_is_named_for_its_node(node):
    """Two nodes started in the same second used to make the same name."""
    node.write_frames()
    assert node.rec.arm(0, 0.005, "reta1b2c3d4") == []
    node.rec.join(5)
    st = node.rec.snapshot()
    name = os.path.basename(st.folder)
    assert re.fullmatch(r"rec-reta1b2c3d4-\d{8}T\d{6}Z", name) and R.NAME_RE.match(name)
    assert manifest(st.folder)["node_id"] == "reta1b2c3d4"
    assert [r["name"] for r in R.list_recordings(node.rec.s)] == [name]
    assert R.recording_folder(node.rec.s, name, None)[0] == st.folder
    assert R.recording_name("reta1b2c3d4", 0) != R.recording_name("ret9z8y7x6w", 0)


def test_the_node_id_is_remembered_for_a_start_without_one(node):
    """This service's own page cannot know the id, so it reuses the last one given."""
    node.write_frames()
    assert node.rec.arm(0, 0.005, "reta1b2c3d4") == []
    node.rec.join(5)
    assert R.remembered_node(node.rec.s) == "reta1b2c3d4"
    time.sleep(1.1)  # names are to the second
    assert node.rec.arm(0, 0.005) == []
    node.rec.join(5)
    assert os.path.basename(node.rec.snapshot().folder).startswith("rec-reta1b2c3d4-")
    # the file that remembers it is not listed as a recording
    assert all(r["name"].startswith("rec-") for r in R.list_recordings(node.rec.s))


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a b", "x" * 33, "né", "a-b", "a.b"])
def test_a_node_id_that_is_not_a_plain_id_is_ignored(node, bad):
    """It becomes part of a folder name, so nothing but letters and digits gets in."""
    node.write_frames()
    assert node.rec.arm(0, 0.005, bad) == []
    node.rec.join(5)
    name = os.path.basename(node.rec.snapshot().folder)
    assert re.fullmatch(r"rec-\d{8}T\d{6}Z", name)
    assert R.remembered_node(node.rec.s) == ""
    assert manifest(node.rec.snapshot().folder)["node_id"] is None


def test_recordings_made_before_the_node_id_still_work(node, tmp_path):
    old = Path(node.rec.s.record_dir, "rec-20260101T000000Z")
    old.mkdir(parents=True)
    (old / "recording.json").write_text('{"complete": true}')
    assert [r["name"] for r in R.list_recordings(node.rec.s)] == ["rec-20260101T000000Z"]
    assert R.recording_folder(node.rec.s, "rec-20260101T000000Z", None)[0] == str(old)
    assert R.delete_recording(node.rec.s, "rec-20260101T000000Z", None) is None and not old.exists()
    for bad in ["rec--20260101T000000Z", "rec-a/b-20260101T000000Z", "rec-..-20260101T000000Z", "rec-" + "x" * 33 + "-20260101T000000Z"]:
        assert not R.NAME_RE.match(bad)


def test_the_start_post_carries_the_node_id(node):
    node.write_frames()
    server = ThreadingHTTPServer(("127.0.0.1", 0), R.make_handler(node.rec))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        urllib.request.urlopen(urllib.request.Request(base + "/start", data=b"delay=0&minutes=0.005&node=reta1b2c3d4", method="POST"))
        node.rec.join(5)
        status = json.loads(urllib.request.urlopen(base + "/status").read())
        assert status["node"] == "reta1b2c3d4" and status["recordings"][0]["name"].startswith("rec-reta1b2c3d4-")
        name = status["recordings"][0]["name"]
        resp = urllib.request.urlopen(base + "/download?name=" + name)
        assert resp.headers["Content-Disposition"] == f'attachment; filename="{name}.tar"'
    finally:
        server.shutdown()
