#!/usr/bin/env bash
# Soil-zone test on the agrohydrology example: the unchanged example (base) and three soil zones (zoned), side by side.
# Usage: bash notes/soil-zones-test/rerun.sh   (then, when both jobs are COMPLETED: python notes/soil-zones-test/analyze.py)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
EX="$HERE/../../cases/example-agrohydrology"
AX=~/miniforge3/envs/axqua-env/bin/axqua
RUN="$HERE/run"
rm -rf "$RUN" && mkdir -p "$RUN"
cp -r "$EX" "$RUN/base" && cp -r "$EX" "$RUN/zoned"
cp "$HERE/soil-zones.csv" "$HERE/soil-zones.gpkg" "$RUN/zoned/user-sources/hydrology/"
cp "$HERE/example-agrohydrology.axq-case" "$RUN/zoned/"
for c in base zoned; do
  (cd "$RUN/$c" && $AX submit example-agrohydrology.axq-case --kind preprocessing --workspace case \
     && $AX submit example-agrohydrology.axq-case --kind hydrology --workspace case --np 7)
done
$AX list | head -6
