#!/usr/bin/env bash
# Regenerate the manuscript tables from the published observations on a workstation.
set -eu -o pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-"$root/results/paper"}
mkdir -p "$out"
out=$(cd "$out" && pwd)
archive="$root/measurements"
jetson="$root/jetson"
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
(cd "$archive" && sha256sum -c SHA256SUMS)
for name in lan-groups sface-splits; do
    gzip -dc "$archive/$name.sqlite.gz" > "$temp/$name.sqlite"
done
python "$jetson/report.py" "$temp/lan-groups.sqlite" "$out/summary.csv"
python "$jetson/tables.py" protocol "$temp/lan-groups.sqlite" "$out" --heap-replay "$archive/protocol-heap.json"
python "$jetson/tables.py" sface "$temp/sface-splits.sqlite" "$out"
(cd "$out" && sha256sum -c "$archive/expected-statistics.sha256")
echo "LaTeX: $out/protocol-all-splits.tex and $out/sface-all-splits.tex"
