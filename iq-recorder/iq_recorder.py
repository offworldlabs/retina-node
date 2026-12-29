#!/usr/bin/env python3
"""Record-once saver for blah2's raw IQ cache. Developer tooling only.

It copies CPIs out of blah2's shared-memory IQ cache (see blah2-arm
docs/iq-cache.md) into one folder on the data partition, for a fixed length of
time, and then stops. It never loops and never overwrites.

Safety rules, in priority order. They exist so that a recording can never get
in the way of an OS or software update, or fill the partition Docker and Mender
live on:

1. It can only write under RECORD_DIR. The container mounts nothing else
   writable, so this is enforced by the mounts as well as by the code.
2. It refuses to start unless free space is at least MIN_FREE_START_GB and the
   whole recording would still leave MIN_FREE_STOP_GB free.
3. It stops the moment free space falls to MIN_FREE_STOP_GB.
4. A recording is at most MAX_MINUTES long, once, then it stops.
5. It will not start, and it stops, while an update is in progress
   (retina-gui's install.lock or owl-os's mender-update.status).
6. It does nothing unless the node is in developer mode
   (/data/retina-gui/developer-mode).

No third-party web framework: the standard library keeps the image small and
the attack surface boring.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import tarfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import blah2_iq

GB = 1024**3
UPDATE_STATUS_STALE = timedelta(hours=2)  # same rule as retina-gui's DeviceState
# A recording made before the node id was added has no middle part.
NAME_RE = re.compile(r"^rec-(?:[A-Za-z0-9]{1,32}-)?\d{8}T\d{6}Z$")
NODE_RE = re.compile(r"^[A-Za-z0-9]{1,32}$")
NODE_FILE = ".node-id"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    record_dir: str = os.environ.get("RECORD_DIR", "/recordings")
    # Where record_dir is on the node itself, so the page can say where a recording really is.
    host_record_dir: str = os.environ.get("HOST_RECORD_DIR", "/data/iq-recordings")
    flags_dir: str = os.environ.get("FLAGS_DIR", "/flags")
    cache_path: str = os.environ.get("IQ_CACHE_PATH", blah2_iq.DEFAULT_PATH)
    min_free_start_gb: float = _env_float("MIN_FREE_START_GB", 12.0)
    min_free_stop_gb: float = _env_float("MIN_FREE_STOP_GB", 5.0)
    max_minutes: float = _env_float("MAX_MINUTES", 15.0)
    max_delay_minutes: float = _env_float("MAX_DELAY_MINUTES", 120.0)
    stall_seconds: float = _env_float("STALL_SECONDS", 20.0)
    poll_seconds: float = _env_float("POLL_SECONDS", 0.2)
    port: int = int(_env_float("PORT", 8091))

    def __post_init__(self) -> None:
        # The floors are a safety property, not a preference: an environment
        # that tries to lower them below these is ignored.
        self.min_free_stop_gb = max(self.min_free_stop_gb, 5.0)
        self.min_free_start_gb = max(self.min_free_start_gb, self.min_free_stop_gb + 2.0)
        self.max_minutes = min(max(self.max_minutes, 0.1), 30.0)


def free_bytes(path: str) -> int:
    return shutil.disk_usage(path).free


def developer_mode(settings: Settings) -> bool:
    return os.path.exists(os.path.join(settings.flags_dir, "developer-mode"))


def update_in_progress(settings: Settings) -> str | None:
    """Why an update is in progress, or None. Unreadable means in progress (fail safe)."""
    lock = os.path.join(settings.flags_dir, "install.lock")
    if os.path.exists(lock):
        return "a software install started from the node's page is running"
    status = os.path.join(settings.flags_dir, "mender-update.status")
    if not os.path.exists(status):
        return None
    try:
        with open(status) as f:
            data = json.load(f)
        ts = datetime.fromisoformat(data["ts"])
        if datetime.now(ts.tzinfo) - ts > UPDATE_STATUS_STALE:
            return None  # stale: the same crash-recovery rule retina-gui applies
        return f"a system update is in progress ({data.get('state', 'updating')})"
    except Exception:
        return "a system update may be in progress (the status file could not be read)"


def open_cache(settings: Settings) -> blah2_iq.IqCache | None:
    try:
        return blah2_iq.IqCache(settings.cache_path)
    except (FileNotFoundError, blah2_iq.LayoutError, ValueError, OSError):
        return None


def bytes_per_second(cache: blah2_iq.IqCache) -> float:
    return cache.n_samples * 8 / cache.cpi


def preflight(settings: Settings, minutes: float, free=free_bytes) -> list[str]:
    """Reasons a recording of this length must not start now. Empty means go."""
    reasons = []
    if not developer_mode(settings):
        reasons.append("The node is not in developer mode.")
    why = update_in_progress(settings)
    if why:
        reasons.append(f"Not recording because {why}.")
    if not (0 < minutes <= settings.max_minutes):
        reasons.append(f"Length must be between 0 and {settings.max_minutes:g} minutes.")
    cache = open_cache(settings)
    if cache is None:
        reasons.append("blah2's IQ cache is not there. Is process.iqCache enabled and blah2 running?")
        return reasons
    try:
        need = bytes_per_second(cache) * minutes * 60
    finally:
        cache.close()
    try:
        os.makedirs(settings.record_dir, exist_ok=True)
        have = free(settings.record_dir)
    except OSError as e:
        reasons.append(f"The recordings folder is not usable: {e}.")
        return reasons
    if have < settings.min_free_start_gb * GB:
        reasons.append(f"Only {have / GB:.1f} GB free; {settings.min_free_start_gb:g} GB is needed to start.")
    elif have - need < settings.min_free_stop_gb * GB:
        reasons.append(
            f"A {minutes:g} minute recording needs about {need / GB:.1f} GB and would leave less than "
            f"{settings.min_free_stop_gb:g} GB free ({have / GB:.1f} GB free now). Delete old recordings or shorten it."
        )
    return reasons


def max_minutes_now(settings: Settings, free=free_bytes) -> float:
    """The longest recording that would be allowed right now, in minutes (0 if none).

    Free space above the stop floor, at the cache's data rate, capped at
    max_minutes and rounded down to half a minute. A 0.1 GB margin keeps the
    answer inside what preflight will accept a moment later.
    """
    cache = open_cache(settings)
    if cache is None:
        return 0.0
    try:
        rate = bytes_per_second(cache)
    finally:
        cache.close()
    try:
        os.makedirs(settings.record_dir, exist_ok=True)
        have = free(settings.record_dir)
    except OSError:
        return 0.0
    if have < settings.min_free_start_gb * GB:
        return 0.0
    usable = have - (settings.min_free_stop_gb + 0.1) * GB
    minutes = min(settings.max_minutes, usable / rate / 60)
    return max(0.0, int(minutes * 2) / 2)


def remembered_node(settings: Settings) -> str:
    """The node id this recorder was last told, or "" if it has never been told.

    The container cannot see the node's identity file, so the id arrives with a
    start request from the node's web interface and is kept in the recordings
    folder, the one place this service can write. A start from this service's
    own page then uses the same id."""
    try:
        with open(os.path.join(settings.record_dir, NODE_FILE)) as f:
            node = f.read().strip()
    except OSError:
        return ""
    return node if NODE_RE.match(node) else ""


def remember_node(settings: Settings, node: str) -> None:
    """Best effort: a recording is not refused because this could not be kept."""
    if not NODE_RE.match(node) or node == remembered_node(settings):
        return
    try:
        os.makedirs(settings.record_dir, exist_ok=True)
        tmp = os.path.join(settings.record_dir, NODE_FILE + ".tmp")
        with open(tmp, "w") as f:
            f.write(node + "\n")
        os.replace(tmp, os.path.join(settings.record_dir, NODE_FILE))
    except OSError:
        pass


def recording_name(node: str, when: float) -> str:
    """rec-<node id>-<UTC time>, so two nodes started in the same second differ.
    Without a node id it is the older rec-<UTC time>."""
    stamp = datetime.fromtimestamp(when, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"rec-{node}-{stamp}" if NODE_RE.match(node or "") else f"rec-{stamp}"


def host_path(settings: Settings, folder: str | None) -> str | None:
    """A recording folder as its path on the node, not inside the container."""
    return os.path.join(settings.host_record_dir, os.path.basename(folder)) if folder else None


@dataclass
class Status:
    phase: str = "idle"  # idle, armed, recording, done
    message: str = "Nothing recorded since this service started."
    folder: str | None = None
    starts_at: float | None = None
    started_at: float | None = None
    ends_at: float | None = None
    minutes: float = 0.0
    frames_saved: int = 0
    frames_lost: int = 0
    bytes_saved: int = 0
    stop_reason: str | None = None
    node: str = ""  # node id that goes in the recording's name
    refusals: list[str] = field(default_factory=list)


class Recorder:
    def __init__(self, settings: Settings, free=free_bytes, clock=time.time, sleep=time.sleep):
        self.s = settings
        self._free, self._clock, self._sleep = free, clock, sleep
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = Status()

    def snapshot(self) -> Status:
        with self._lock:
            return Status(**{**self.status.__dict__, "refusals": list(self.status.refusals)})

    def _set(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self.status, k, v)

    def arm(self, delay_minutes: float, minutes: float, node: str = "") -> list[str]:
        """Schedule one recording. Returns the reasons it was refused, if any.

        node is the node id to put in the recording's name. One that is not a
        plain id is ignored, and the last one given is used when none is."""
        with self._lock:
            if self.status.phase in ("armed", "recording"):
                return ["A recording is already armed or running."]
        if not (0 <= delay_minutes <= self.s.max_delay_minutes):
            return [f"Delay must be between 0 and {self.s.max_delay_minutes:g} minutes."]
        reasons = preflight(self.s, minutes, self._free)
        if reasons:
            self._set(refusals=reasons)
            return reasons
        if NODE_RE.match(node or ""):
            remember_node(self.s, node)
        else:
            node = remembered_node(self.s)
        self._cancel.clear()
        now = self._clock()
        with self._lock:
            self.status = Status(phase="armed", message="Waiting to start.", starts_at=now + delay_minutes * 60,
                                 minutes=minutes, node=node)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return []

    def cancel(self) -> None:
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    # -- the one recording ----------------------------------------------------

    def _run(self) -> None:
        st = self.snapshot()
        while self._clock() < st.starts_at:
            if self._cancel.is_set():
                self._set(phase="done", stop_reason="cancelled before it started", message="Cancelled.")
                return
            self._sleep(min(self.s.poll_seconds, max(0.0, st.starts_at - self._clock())))
        # Conditions can change during the delay, so everything is checked again.
        reasons = preflight(self.s, st.minutes, self._free)
        if reasons:
            self._set(phase="done", stop_reason="refused at start time", refusals=reasons,
                      message="Did not start: " + " ".join(reasons))
            return
        cache = open_cache(self.s)
        if cache is None:
            self._set(phase="done", stop_reason="cache missing", message="Did not start: the IQ cache went away.")
            return
        name = recording_name(st.node, self._clock())
        folder = os.path.join(self.s.record_dir, name)
        try:
            os.makedirs(folder, exist_ok=False)
            self._record(cache, folder, st.minutes)
        except OSError as e:
            self._finish(folder, cache, f"stopped on a write error: {e}")
        finally:
            cache.close()

    def _record(self, cache: blah2_iq.IqCache, folder: str, minutes: float) -> None:
        start = self._clock()
        self._set(phase="recording", folder=folder, started_at=start, ends_at=start + minutes * 60,
                  message="Recording.")
        with open(os.path.join(folder, "config.yml"), "w") as f:
            f.write(cache.config_text)
        self._manifest(folder, cache, final=False)
        last_id = cache.n_written - 1  # only frames written from now on
        last_progress = start
        while True:
            now = self._clock()
            reason = self._stop_reason(now, start + minutes * 60, last_progress)
            if reason:
                self._finish(folder, cache, reason)
                return
            try:
                if cache.refresh():
                    last_id = cache.n_written - 1  # blah2 restarted: a new run
                frames = [f for f in cache.index() if f.cpi_id > last_id]
            except (FileNotFoundError, blah2_iq.LayoutError, ValueError, OSError):
                frames = []
            for frame in frames:
                if frame.cpi_id > last_id + 1:
                    self._bump(lost=frame.cpi_id - last_id - 1)  # lapped before we got to them
                last_id = frame.cpi_id
                path = os.path.join(folder, f"{frame.timestamp}.iq")
                try:
                    out = open(path, "xb")  # noqa: SIM115 - exclusive: a saved CPI is never overwritten
                except FileExistsError:
                    self._bump(lost=1)  # two CPIs with one timestamp: keep the first, count the second
                    continue
                with out:
                    ok = cache.save(frame.timestamp, out) is not None
                    out.flush()
                    os.fsync(out.fileno())
                if ok:
                    self._bump(saved=1, nbytes=os.path.getsize(path))
                    last_progress = self._clock()
                else:
                    os.remove(path)  # blah2 overwrote it mid-copy: the file is not trustworthy
                    self._bump(lost=1)
                if self._free(self.s.record_dir) <= self.s.min_free_stop_gb * GB or self._cancel.is_set():
                    break
            if not frames:
                self._sleep(self.s.poll_seconds)

    def _stop_reason(self, now: float, end: float, last_progress: float) -> str | None:
        if self._cancel.is_set():
            return "cancelled"
        why = update_in_progress(self.s)
        if why:
            return f"stopped because {why}"
        if not developer_mode(self.s):
            return "stopped because developer mode was turned off"
        if self._free(self.s.record_dir) <= self.s.min_free_stop_gb * GB:
            return f"stopped at the free-space floor ({self.s.min_free_stop_gb:g} GB)"
        if now >= end:
            return "finished: full length recorded"
        if now - last_progress > self.s.stall_seconds:
            return f"stopped: no new data from blah2 for {self.s.stall_seconds:g} s"
        return None

    def _bump(self, saved: int = 0, lost: int = 0, nbytes: int = 0) -> None:
        with self._lock:
            self.status.frames_saved += saved
            self.status.frames_lost += lost
            self.status.bytes_saved += nbytes

    def _manifest(self, folder: str, cache: blah2_iq.IqCache, final: bool, reason: str | None = None) -> None:
        st = self.snapshot()
        try:
            tuning = cache.tuning()
        except Exception:
            tuning = []
        data = {
            "complete": final,
            "stop_reason": reason,
            "started_utc": datetime.fromtimestamp(st.started_at, timezone.utc).isoformat() if st.started_at else None,
            "ended_utc": datetime.fromtimestamp(self._clock(), timezone.utc).isoformat() if final else None,
            "node_id": st.node or None,
            "requested_minutes": st.minutes,
            "frames_saved": st.frames_saved,
            "frames_lost": st.frames_lost,
            "bytes_saved": st.bytes_saved,
            "fs": cache.fs,
            "cpi": cache.cpi,
            "n_samples": cache.n_samples,
            "blah2_image": cache.image_tag,
            "frame_format": "int16 little-endian, 4 per sample: ref I, ref Q, surv I, surv Q. File name is the CPI timestamp in ms.",
            "tuning": tuning,
        }
        tmp = os.path.join(folder, "recording.json.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(folder, "recording.json"))

    def _finish(self, folder: str, cache: blah2_iq.IqCache, reason: str) -> None:
        self._set(phase="done", stop_reason=reason)
        try:
            self._manifest(folder, cache, final=True, reason=reason)
        except OSError:
            pass
        st = self.snapshot()
        self._set(message=f"Stopped ({reason}). Saved {st.frames_saved} CPIs, {st.bytes_saved / GB:.2f} GB, "
                          f"{st.frames_lost} lost.")


# -- recordings on disk ---------------------------------------------------------


def list_recordings(settings: Settings) -> list[dict]:
    out = []
    try:
        names = sorted(os.listdir(settings.record_dir))
    except OSError:
        return out
    for name in names:
        folder = os.path.join(settings.record_dir, name)
        if not NAME_RE.match(name) or not os.path.isdir(folder):
            continue
        size = sum(e.stat().st_size for e in os.scandir(folder) if e.is_file())
        info = {}
        try:
            with open(os.path.join(folder, "recording.json")) as f:
                info = json.load(f)
        except Exception:
            pass
        out.append({"name": name, "bytes": size, "frames": info.get("frames_saved"),
                    "complete": info.get("complete", False), "stop_reason": info.get("stop_reason")})
    return out


def recording_folder(settings: Settings, name: str, busy_folder: str | None) -> tuple[str | None, str | None]:
    """A finished recording's folder from its name: (folder, None) or (None, why not)."""
    if not NAME_RE.match(name):
        return None, "Not a recording name."
    folder = os.path.join(settings.record_dir, name)
    if os.path.realpath(folder) != os.path.join(os.path.realpath(settings.record_dir), name):
        return None, "Not inside the recordings folder."
    if busy_folder and os.path.realpath(busy_folder) == os.path.realpath(folder):
        return None, "That recording is still running."
    if not os.path.isdir(folder):
        return None, "No such recording."
    return folder, None


def delete_recording(settings: Settings, name: str, busy_folder: str | None) -> str | None:
    """Delete one recording folder. Returns an error, or None when done."""
    folder, err = recording_folder(settings, name, busy_folder)
    if err:
        return err
    shutil.rmtree(folder)
    return None


# A recording is downloaded as one plain tar file, written straight to the
# browser: nothing is copied on the node first (the container cannot write
# anywhere but the recordings folder, and a copy would need the space twice).
TAR_BLOCK, TAR_RECORD = 512, tarfile.RECORDSIZE


def tar_members(folder: str) -> list[tuple[str, int]]:
    """(file name, size) for each file of a recording, in name order."""
    return sorted((e.name, e.stat().st_size) for e in os.scandir(folder) if e.is_file())


def tar_size(members: list[tuple[str, int]]) -> int:
    """Exact size of the tar write_tar produces, so the browser can show progress and notice a cut-off."""
    body = sum(TAR_BLOCK + -(-size // TAR_BLOCK) * TAR_BLOCK for _name, size in members)
    return -(-(body + 2 * TAR_BLOCK) // TAR_RECORD) * TAR_RECORD


def write_tar(folder: str, members: list[tuple[str, int]], out) -> None:
    """Write the recording to `out` as <name>/<file>. Sizes are fixed up front; a file that changed is an error."""
    base = os.path.basename(folder)
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
        for name, size in members:
            path = os.path.join(folder, name)
            info = tarfile.TarInfo(f"{base}/{name}")
            info.size, info.mtime, info.mode = size, int(os.stat(path).st_mtime), 0o644
            with open(path, "rb") as f:
                tar.addfile(info, f)


# -- the page -------------------------------------------------------------------

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Raw signal recorder</title>{refresh}<style>
body{{font:15px system-ui,sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#1b2530}}
h1{{font-size:20px}} .box{{border:1px solid #c7d1da;border-radius:8px;padding:14px 16px;margin:14px 0}}
.warn{{border-left:4px solid #b5762a}} table{{border-collapse:collapse;width:100%}} td,th{{text-align:left;padding:5px 10px 5px 0;border-bottom:1px solid #e2e8ee}}
input[type=number]{{width:80px;font:inherit}} button,a.btn{{font:inherit;padding:5px 12px;border-radius:6px;border:1px solid #1b2530;background:#fff;cursor:pointer;color:inherit;text-decoration:none;display:inline-block}}
.muted{{color:#5c6b7a;font-size:13px}} .big{{font-size:18px;padding:12px 22px;background:#1b2530;color:#fff;border-radius:8px}}
.big:disabled{{background:#c7d1da;border-color:#c7d1da;cursor:default}} code{{background:#eef2f5;padding:1px 5px;border-radius:4px}}</style></head><body>
<h1>Raw signal recorder <span class="muted">developer tool</span></h1>
<div class="box"><b>Status:</b> {phase}. {message}{progress}{saved}</div>
{refusals}
<div class="box"><form method="post" action="start"><input type="hidden" name="delay" value="0"><input type="hidden" name="minutes" value="max">
<button class="big" {big_disabled}>Start recording</button></form>
<p><b>{can_record}</b></p>
<p class="muted">{free:.1f} GB free on the data partition, about {rate} GB per minute. It always leaves {stop_floor:g} GB free and needs {start_floor:g} GB free to start. It stops by itself. Nothing is overwritten. It will not start, and it stops, if an update begins.</p>
<form method="post" action="cancel"><button {cancel_disabled}>Stop / cancel</button></form>
<form method="post" action="start" style="margin-top:16px;padding-top:12px;border-top:1px solid #e2e8ee"><b>Or start later:</b>
start in <input type="number" name="delay" value="3" min="0" max="{max_delay:g}" step="0.5"> minutes,
record for <input type="number" name="minutes" value="{default_minutes:g}" min="0.5" max="{max_minutes:g}" step="0.5"> minutes
<button {start_disabled}>Arm one recording</button></form></div>
<div class="box"><b>Recordings</b>{recordings}</div>
</body></html>"""


def render(rec: Recorder) -> str:
    s, st = rec.s, rec.snapshot()
    now = time.time()
    progress = ""
    if st.phase == "armed" and st.starts_at:
        progress = f" Starts in {max(0, st.starts_at - now) / 60:.1f} min, then records {st.minutes:g} min."
    if st.phase == "recording" and st.ends_at:
        progress = (f" {max(0, st.ends_at - now) / 60:.1f} min left. Saved {st.frames_saved} CPIs, "
                    f"{st.bytes_saved / GB:.2f} GB, {st.frames_lost} lost.")
    refusals = ""
    if st.refusals:
        refusals = '<div class="box warn"><b>Not started:</b><ul>' + "".join(
            f"<li>{html.escape(r)}</li>" for r in st.refusals) + "</ul></div>"
    try:
        free = rec._free(s.record_dir) / GB
    except OSError:
        free = 0.0
    cache = open_cache(s)
    rate = "?"
    if cache is not None:
        rate = f"{bytes_per_second(cache) * 60 / GB:.2f}"
        cache.close()
    limit = max_minutes_now(s, rec._free)
    if cache is None:
        can_record = "Cannot record: blah2's signal cache is not there."
    elif limit <= 0:
        can_record = f"Cannot record: {free:.1f} GB free, and {s.min_free_start_gb:g} GB is needed. Delete a recording below."
    elif limit >= s.max_minutes:
        can_record = f"Will record for {limit:g} minutes (the limit), then stop."
    else:
        can_record = f"Will record for {limit:g} minutes, which is all the free space allows, then stop."
    saved = ""
    if st.folder and st.phase in ("recording", "done"):
        verb = "Saving to" if st.phase == "recording" else "Saved in"
        saved = (f"<br><b>{verb}:</b> <code>{html.escape(host_path(s, st.folder))}</code> "
                 f'<span class="muted">one file per CPI, named &lt;time in ms&gt;.iq, plus recording.json and config.yml</span>')
    rows = ""
    for r in list_recordings(s):
        state = "complete" if r["complete"] else "incomplete"
        rows += (f"<tr><td><code>{html.escape(os.path.join(s.host_record_dir, r['name']))}</code></td><td>{r['bytes'] / GB:.2f} GB</td><td>{r['frames'] or 0} CPIs</td>"
                 f"<td>{state}: {html.escape(str(r['stop_reason'] or 'no end recorded'))}</td>"
                 f'<td><a class="btn" href="download?name={html.escape(r["name"])}">Download</a></td>'
                 f'<td><form method="post" action="delete"><input type="hidden" name="name" value="{html.escape(r["name"])}">'
                 "<button>Delete</button></form></td></tr>")
    recordings = f"<table>{rows}</table>" if rows else ' <span class="muted">none</span>'
    busy = st.phase in ("armed", "recording")
    return PAGE.format(phase=st.phase, message=html.escape(st.message), progress=html.escape(progress),
                       refresh='<meta http-equiv="refresh" content="5">' if busy else "", saved=saved,
                       can_record=html.escape(can_record), big_disabled="disabled" if busy or limit <= 0 else "",
                       default_minutes=min(8.0, limit) if limit > 0 else 8.0,
                       refusals=refusals, free=free, start_floor=s.min_free_start_gb, stop_floor=s.min_free_stop_gb,
                       rate=rate, max_delay=s.max_delay_minutes, max_minutes=s.max_minutes,
                       start_disabled="disabled" if busy else "", cancel_disabled="" if busy else "disabled",
                       recordings=recordings)


def make_handler(rec: Recorder):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # quiet
            pass

        def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _gate(self) -> bool:
            if developer_mode(rec.s):
                return True
            self._send(404, "Not found", "text/plain")
            return False

        def do_GET(self) -> None:  # noqa: N802
            if not self._gate():
                return
            if self.path in ("/", "/index.html"):
                self._send(200, render(rec))
            elif self.path == "/status":
                st = rec.snapshot()
                self._send(200, json.dumps({**st.__dict__, "saved_in": host_path(rec.s, st.folder),
                                            "max_minutes_now": max_minutes_now(rec.s, rec._free),
                                            "recordings": list_recordings(rec.s)}), "application/json")
            elif urlsplit(self.path).path == "/download":
                self._download(parse_qs(urlsplit(self.path).query).get("name", [""])[0])
            else:
                self._send(404, "Not found", "text/plain")

        def _download(self, name: str) -> None:
            st = rec.snapshot()
            folder, err = recording_folder(rec.s, name, st.folder if st.phase == "recording" else None)
            if err:
                self._send(409 if "still running" in err else 404, err, "text/plain")
                return
            members = tar_members(folder)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-tar")
            self.send_header("Content-Disposition", f'attachment; filename="{name}.tar"')
            self.send_header("Content-Length", str(tar_size(members)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.close_connection = True
            try:
                write_tar(folder, members, self.wfile)
            except OSError:
                pass  # the browser went away, or the recording was deleted mid-download

        def do_POST(self) -> None:  # noqa: N802
            if not self._gate():
                return
            # A page on another site must not be able to start or delete recordings.
            origin = self.headers.get("Origin")
            if origin and origin.split("://", 1)[-1] != self.headers.get("Host", ""):
                self._send(403, "Cross-site request refused", "text/plain")
                return
            length = min(int(self.headers.get("Content-Length") or 0), 4096)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode(errors="replace")).items()}
            if self.path == "/start":
                try:
                    delay = float(form.get("delay", "0"))
                    asked = form.get("minutes", "0")
                    # "max": as long as the free space allows right now, up to the limit
                    minutes = max_minutes_now(rec.s, rec._free) if asked == "max" else float(asked)
                except ValueError:
                    delay, minutes = -1.0, -1.0
                reasons = rec.arm(delay, minutes, form.get("node", ""))
                if reasons:
                    rec._set(refusals=reasons)
            elif self.path == "/cancel":
                rec.cancel()
            elif self.path == "/delete":
                st = rec.snapshot()
                err = delete_recording(rec.s, form.get("name", ""), st.folder if st.phase == "recording" else None)
                if err:
                    rec._set(refusals=[err])
                elif st.phase == "done" and st.folder and os.path.basename(st.folder) == form.get("name"):
                    # do not keep announcing a recording that is no longer there
                    rec._set(phase="idle", message="Last recording deleted.", folder=None)
            else:
                self._send(404, "Not found", "text/plain")
                return
            self.send_response(303)
            self.send_header("Location", "./")
            self.end_headers()

    return Handler


def main() -> None:
    settings = Settings()
    rec = Recorder(settings)
    server = ThreadingHTTPServer(("0.0.0.0", settings.port), make_handler(rec))
    print(f"iq-recorder listening on {settings.port}, recordings in {settings.record_dir}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
