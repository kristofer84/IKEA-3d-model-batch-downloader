#!/bin/sh
# Run the whole ikea3d.py pipeline (cats -> list -> download) against an output
# directory. State and .glb files live there, so re-running only fetches what is
# new; nothing is downloaded twice.
#
#   ./run.sh /mnt/readynas/other/ikea-3d-models
#   IKEA_RECHECK=1 ./run.sh ...   # also re-check products IKEA had no model for
set -eu

OUT=${1:?usage: run.sh <out-dir>}
HERE=$(cd "$(dirname "$0")" && pwd)
IMAGE=${IKEA_IMAGE:-ikea-glb:local}

docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build -q -t "$IMAGE" "$HERE"
mkdir -p "$OUT/state"

for stage in cats list download; do
    echo "== $stage"
    docker run --rm --network host --name "ikea-$stage" \
        -v "$HERE":/app:ro -v "$OUT":/out \
        --user "$(id -u):$(id -g)" \
        -e IKEA_STATE=/out/state -e IKEA_OUT=/out \
        -e IKEA_MARKET="${IKEA_MARKET:-se}" -e IKEA_LANG="${IKEA_LANG:-sv}" \
        -e IKEA_WORKERS="${IKEA_WORKERS:-4}" -e IKEA_RATE="${IKEA_RATE:-3}" \
        -e IKEA_RECHECK="${IKEA_RECHECK:-}" \
        "$IMAGE" python /app/ikea3d.py "$stage"
done
