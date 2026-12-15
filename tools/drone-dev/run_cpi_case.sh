#!/bin/sh
# Replay one recording at another CPI length, on the node, in small batches.
#
#   run_cpi_case.sh <recording> <case> <cpi> [stride] [-- extra "cpi_cases.py config" options]
#   run_cpi_case.sh rec-20261216T150000Z B 0.25
#   run_cpi_case.sh rec-20261216T150000Z E 0.5 0.25
#   run_cpi_case.sh rec-20261216T150000Z B200 0.25 0.25 -- --doppler 200 --delay-max 30
#
# Run it as the node user (docker group). Detections land in
# /data/iq-recordings/<recording>/replay-<case>/out/*.detection.json.
#
# NOT YET RUN ON A NODE. Written from blah2-arm docs/iq-cache.md; the Python it
# calls is unit-tested, the docker steps are not.
#
# Safety: it works only inside the recording's own folder, re-cuts a batch at a
# time so it never needs a second copy of the recording, deletes each batch and
# its maps when done, and stops if free space is under 6 GB or an update is in
# progress. The replay container is memory-capped so that, if anything is
# killed for memory, it is the replay and not the radar.
set -eu

REC_ROOT="${IQ_RECORD_DIR:-/data/iq-recordings}"
FLAGS="${RETINA_GUI_DATA_DIR:-/data/retina-gui}"
MIN_FREE_KB=$((6 * 1024 * 1024))
BATCH_MB="${BATCH_MB:-320}"
REPLAY_MEM="${REPLAY_MEM:-350m}"

[ $# -ge 3 ] || { sed -n '2,9p' "$0"; exit 2; }
rec=$1; name=$2; cpi=$3; shift 3
stride=$cpi
if [ $# -gt 0 ] && [ "$1" != "--" ]; then stride=$1; shift; fi
[ "${1:-}" = "--" ] && shift

case "$rec" in rec-[0-9]*T[0-9]*Z) ;; *) echo "not a recording name: $rec" >&2; exit 2 ;; esac
case "$name" in *[!A-Za-z0-9_-]*|"") echo "case name: letters, digits, - and _ only" >&2; exit 2 ;; esac
dir="$REC_ROOT/$rec"
[ -f "$dir/recording.json" ] || { echo "no recording at $dir" >&2; exit 1; }

guard() {
    if [ -e "$FLAGS/install.lock" ] || [ -e "$FLAGS/mender-update.status" ]; then
        echo "an update is in progress; stopping" >&2; exit 1
    fi
    free=$(df -Pk "$REC_ROOT" | awk 'NR==2 {print $4}')
    [ "$free" -ge "$MIN_FREE_KB" ] || { echo "under 6 GB free on the data partition; stopping" >&2; exit 1; }
}

blah2_img=$(docker inspect -f '{{.Config.Image}}' blah2)
tool_img=$(docker inspect -f '{{.Config.Image}}' iq-recorder)
tool() { docker run --rm --memory 200m --network none -v "$dir:/rec" "$tool_img" python3 /opt/iq-recorder/cpi_cases.py "$@"; }

guard
tool config /rec/config.yml "/rec/replay-$name/config.yml" --cpi "$cpi" "$@"
total=$(tool count /rec --cpi "$cpi" --stride "$stride")
# windows per batch: BATCH_MB of frames at 16 MB per second of CPI
batch=$(awk -v m="$BATCH_MB" -v c="$cpi" 'BEGIN { n = int(m / (16 * c)); print (n < 1 ? 1 : n) }')
echo "case $name: cpi $cpi s, stride $stride s, $total windows, $batch per batch, blah2 image $blah2_img"

skip=0
while [ "$skip" -lt "$total" ]; do
    guard
    tool recut /rec "/rec/replay-$name/work" --cpi "$cpi" --stride "$stride" --skip "$skip" --max "$batch" > /dev/null
    docker run --rm --memory "$REPLAY_MEM" --cpus 1.5 --network none -v "$dir:/rec" "$blah2_img" bash -c "
        mkdir -p /rec/replay-$name/out &&
        nice -n 10 /opt/blah2/bin/blah2_replay /rec/replay-$name/config.yml /rec/replay-$name/out /rec/replay-$name/work/*.iq >> /rec/replay-$name/replay.log 2>&1;
        rc=\$?; rm -f /rec/replay-$name/work/*.iq /rec/replay-$name/out/*.map.json; exit \$rc" \
        || { echo "replay failed at window $skip (exit $?; 137 means it hit the $REPLAY_MEM memory cap). See $dir/replay-$name/replay.log" >&2; exit 1; }
    skip=$((skip + batch))
    echo "  $((skip < total ? skip : total)) / $total"
done
echo "done: $dir/replay-$name/out"
