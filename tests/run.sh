#!/usr/bin/env bash
# Start server.py first. Keep browser and GPU checks sequential and report every failure.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
OUT=${1:-data/test-shots}
BASE=${PLANNER_URL:-http://localhost:8317/}
BASE=${BASE%%\?*}
NODE=.venv/Lib/site-packages/nodejs_wheel/node.exe
PY=.venv/Scripts/python.exe
export PYTHONUTF8=1
failures=()
check() {
  local name=$1
  shift
  if "$@"; then
    printf 'PASS %s\n' "$name"
  else
    printf 'FAIL %s\n' "$name" >&2
    failures+=("$name")
  fi
}

REF=$("$PY" -c "from pyproj import Transformer as T;print(*T.from_crs(4326,3414,always_xy=True).transform(103.7060,1.3386))") || exit 1
read -r east north <<< "${REF%$'\r'}"
check engine "$NODE" tests/engine.test.mjs "$east" "$north"
for t in phy window sharpen; do check "$t" "$NODE" "tests/$t.test.mjs"; done
check scout "$PY" tests/scout.py
check channel-api "$PY" tests/gnuradio_api.py
check map-http "$PY" tests/window.py http
check passes env PLANNER_URL="$BASE" "$PY" tests/passes.py
[ -d data/foliage ] && check foliage "$PY" tests/foliage_check.py score
export PLANNER_URL="${BASE}?region=boonlay"
check draft "$PY" tests/draft.py "$OUT"
for part in bands flow; do check "ui-$part" "$PY" tests/ui.py "$OUT" "$part"; done
check antenna "$PY" tests/antenna.py real
check phy-ui "$PY" tests/phy_ui.py
export PLANNER_URL="$BASE"
check retrace "$PY" tests/retrace.py
check island "$PY" tests/island.py
check reference "$PY" tests/ray_truth.py
check rays "$PY" tests/rays.py vhf BC
for f in 145.5 2437 5800; do check "bias-$f" "$PY" tests/ray_bias.py "$f"; done
if (( ${#failures[@]} )); then
  printf 'Failed checks: %s\n' "${failures[*]}" >&2
  exit 1
fi
