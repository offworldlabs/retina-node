# Drone dev build (v0.4.9.0-drone1)

A developer build for the two home test nodes. It is the released retina-node
v0.4.9.0 plus one thing: the ability to record blah2's raw IQ to the SD card for
a fixed time, so one drone flight can be reprocessed offline at several CPI
lengths and Doppler-delay windows. It is not for the fleet.

The older "drone dev build" features (Drone view, Processing section, Download
detections) are already in the released software behind developer mode, so
nothing is carried over for them.

## What changes against v0.4.9.0

| Piece | Change |
| --- | --- |
| blah2 images | `v0.9.0` to `v0.9.0-iqcache1`: blah2-arm `main` at `3a741b9`, which is v0.9.0 plus the IQ cache and `blah2_replay`. No other source change. |
| `config/default.yml` | `process.iqCache` on, 48 CPIs (384 MB of RAM in `/dev/shm`). `user.yml` can switch it off. |
| config-merger image | Also carries `iq_recorder.py`, `blah2_iq.py`, `cpi_cases.py` and numpy. |
| New service `iq-recorder` | The record-once saver, port 8091. Same image under a second tag. |
| Everything else | Unchanged: tracker, telemetry, tar1090, adsb2dd, spectrum, state scripts. |

Nothing in owl-os or retina-gui changes. The whole build is a retina-node
docker-compose artifact, which installs to the data partition only.

## Why it cannot interfere with OS updates

The card has two OS slots, a boot partition and a data partition. Mender writes
a new OS into the spare slot directly. The data partition also holds Docker's
images and Mender's state, so the rule is that a recording must never fill it.

1. **Mounts.** The recorder's only writable mount is `/data/iq-recordings`. It has
   no docker socket, no privileges, a read-only root, and read-only views of
   `/dev/shm` and `/data/retina-gui`. It cannot reach the OS slots or `/boot`.
2. **Free-space floors.** It will not start under 12 GB free, will not start a
   recording that would leave under 5 GB, and stops at 5 GB. The code ignores any
   setting lower than these.
3. **Record once.** A recording is at most 15 minutes, then it stops. Nothing on
   the card is overwritten in a loop.
4. **Updates win.** It will not start, and it stops, while `install.lock` or
   `mender-update.status` says an update is running (the same rules retina-gui
   applies, read-only).
5. **Developer mode only.** Without `/data/retina-gui/developer-mode` every
   request gets a 404.
6. **One trade-off to review.** The read-only flags mount is retina-gui's whole
   data folder, which also holds its secret key and SSH keys. Single-file
   mounts are not safe here (docker would create a directory in place of a
   missing flag file). The recorder reads three flag files and serves no files.
7. **Removal.** Installing any normal retina-node release removes the service.
   Recordings stay in `/data/iq-recordings` until deleted; delete them first.

## Building it (no changes to the pipelines' permissions)

1. blah2-arm, Actions, "Release", Run workflow on `main`, version `v0.9.0-iqcache1`.
   Publishes the four blah2 images at that tag.
2. retina-node, Actions, "Release", Run workflow on this branch, version
   `v0.4.9.0-drone1`. Builds the config-merger image (and its `-iqrec` tag) and
   the Mender artifact. A manual run does **not** upload to Mender or make a
   GitHub release; the artifact is attached to the run.
3. Download `retina-node-v0.4.9.0-drone1.mender` from the run, upload it to
   hosted Mender, and create a deployment to the two home test nodes only,
   by device. Never "all devices".

The version strings are also the image pins in `docker-compose.yml`. If either
is changed, change both places.

## Using it

Open `http://<node>:8091/` on the home network (it is not on the retnode.com
tunnel). Set "start in N minutes, record for M minutes" and arm it. For a flight
away from the house, set the delay to cover the drive. `GET /status` returns
the same information as JSON.

A recording is a folder `rec-<UTC time>` holding one `<timestamp ms>.iq` per CPI
(8 MB each at 2 MS/s and 0.5 s, about 0.9 GB a minute), the blah2 config in
force, and `recording.json` (counts, lost CPIs, gain and retune log, stop reason).

## Replaying at other CPI lengths

On the node, as the node user:

```sh
sh run_cpi_case.sh rec-20261216T150000Z A 0.5            # baseline, should match live
sh run_cpi_case.sh rec-20261216T150000Z B 0.25
sh run_cpi_case.sh rec-20261216T150000Z C 0.125
sh run_cpi_case.sh rec-20261216T150000Z D 1.0
sh run_cpi_case.sh rec-20261216T150000Z E 0.5 0.25       # 0.5 s CPIs started every 0.25 s
sh run_cpi_case.sh rec-20261216T150000Z B200 0.25 0.25 -- --doppler 200 --delay-max 30
```

Detections land in `replay-<case>/out/`. The merge width (`nCentroid`) is scaled
so it stays the same in Hz. Replay takes roughly half a second per CPI on a Pi 5.

## What has and has not been tested

Tested here, on a development machine: the recorder against a stand-in cache
file built to blah2's layout (18 tests: record once, exact copies, never overwriting, every refusal
and stop rule, lapped frames, delete confined to recordings, the page); the
re-cut tool (9 tests); the config merge carrying `iqCache`; the artifact
script's manifest step; the replay runner against stand-ins for docker and
`blah2_replay`; the repo's existing 100 tests.

Also run on a development machine against blah2's real cache writer (its own
`IqCache.cpp`, compiled from blah2-arm `3a741b9`) at full size and rate, 48 CPIs
of 1,000,000 samples at about 18 MB/s: blah2's own reader test passes on the
vendored reader; a one-minute recording saved 135 of 135 CPIs, every file bit
for bit; the re-cut pieces matched the original stream; on a real 7.6 GB
filesystem it refused to start, refused a recording that would cross the floor,
ignored an attempt to lower the floors, and stopped at 5 GB; it carried on
across a blah2 restart and stopped when an update began. Results are in the
validation workbook in the handoff folder.

Not tested, because it needs the built images and a node: the images building in
CI, the artifact installing, blah2 `main` running under this compose file, the
recorder against a real cache, `blah2_replay` at CPIs other than 0.5 s, and
memory headroom on a 2 GB node with the cache on. First install should be on one
node, watched, with the other left on the release.
