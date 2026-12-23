#!/usr/bin/env bash
# Opens the real widget in Plasma 6 without a screen and saves pictures of it, for machines that
# have Docker but not Plasma, such as a cloud session. The quotas on it are sample data.
#
#   bash scripts/widget-preview.sh [--light] [X,Y ...]
#
# Each X,Y is a click on the virtual screen and saves one more picture. Take the numbers from the
# pictures of the previous run.
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
output="$root/tmp/widget-preview"
image=kodexbar-widget-preview

if ! docker info >/dev/null 2>&1; then
    # The Docker service script of a cloud machine stops at a ulimit that it may not raise.
    nohup dockerd >/tmp/dockerd.log 2>&1 &
    for _ in {1..30}; do
        docker info >/dev/null 2>&1 && break
        sleep 1
    done
fi

docker build --quiet --tag "$image" "$root/scripts/widget-preview" >/dev/null
mkdir -p "$output"
rm -f "$output"/*.png
status=0
docker run --rm --init --network none --volume "$root:/repo:ro" --volume "$output:/output" \
    "$image" bash /repo/scripts/widget-preview/capture.sh "$@" || status=$?
find "$output" -name '*.png' | sort
exit "$status"
