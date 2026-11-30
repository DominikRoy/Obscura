#!/usr/bin/env bash
# Exercise the real two-process driver with a native TA shim and fresh test material.
set -eu -o pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/jetson_benchmark/experiments"
umask 077
trial=$(mktemp -d)
peer_pid=
cleanup() {
    if [[ -n $peer_pid ]]; then
        kill "$peer_pid" 2>/dev/null || true
        wait "$peer_pid" 2>/dev/null || true
    fi
    rm -rf -- "$trial"
}
trap cleanup EXIT
./build.sh native
python paper/check_groups.py
python setup_slot.py keygen "$trial/dealer.key"
python ../../obscura-protocol/dealer.py jetson "$trial/dealer.key" "$trial/roles" --limit-per-split 3
python -u paper/two_board.py wd "$trial/roles/wd.pkl" --state "$trial/spent.sqlite" > "$trial/wd.log" 2>&1 &
peer_pid=$!
for ((attempt=0; attempt<100; attempt++)); do
    if grep -q 'WD ready' "$trial/wd.log"; then break; fi
    if ! kill -0 "$peer_pid" 2>/dev/null; then cat "$trial/wd.log" >&2; exit 1; fi
    sleep 0.1
done
if ! grep -q 'WD ready' "$trial/wd.log"; then cat "$trial/wd.log" >&2; exit 1; fi
python paper/two_board.py drone "$trial/roles/drone.pkl" "$trial/results" --native-key "$trial/dealer.key"
wait "$peer_pid"
peer_pid=
python - "$trial/results/lan-groups.sqlite" <<'PY'
import json
import sqlite3
import sys
with sqlite3.connect(sys.argv[1]) as db:
    groups = {(s, m): json.loads(rows) for s, m, rows in db.execute("SELECT split,mode,rows FROM results")}
expected = {(s, m) for s in ("lfw1", "drone9", "drone11") for m in "LPR"}
if set(groups) != expected or any([r["number"] for r in rows] != [1, 2, 3] for rows in groups.values()):
    raise ValueError("Expected three audited pairs for each dataset and method")
print("27 native two-party verifications passed")
PY
