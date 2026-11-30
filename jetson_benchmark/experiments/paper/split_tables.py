"""Build per-split median and percentile-bootstrap tables from hardware observations."""

import argparse
import csv
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

from material import SPLITS, batches, pair_rows
from report import check_energy
from power import frame_energy


LABEL = {
    "lfw1": "D1 (LFW)",
    "drone9": "Full D2 (DroneFace)",
    "drone11": "D2-1 (easier DroneFace subset)",
}
RESAMPLES = 2000
SEED = 20261127


def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def interval(groups):
    """Resample complete batches or probes, preserving all their observations."""
    values = [np.asarray(g, dtype=float) for g in groups if len(g)]
    if not values:
        return None, None, None, 0
    pooled = np.concatenate(values)
    if not np.isfinite(pooled).all():
        raise ValueError("Nonfinite measurement")
    n = len(values)
    median = float(np.median(pooled))
    if n == 1:
        return median, None, None, len(pooled)
    if np.all(pooled == median):
        return median, median, median, len(pooled)
    rng = np.random.default_rng(SEED)
    simulated = []
    for first in range(0, RESAMPLES, 64):
        draws = rng.integers(n, size=(min(64, RESAMPLES - first), n))
        if n == len(pooled):
            simulated.extend(np.median(pooled[draws], axis=1))
        else:
            simulated.extend(np.median(np.concatenate([values[i] for i in draw])) for draw in draws)
    low, high = np.percentile(simulated, [2.5, 97.5])
    return median, float(low), float(high), len(pooled)


def protocol(db):
    settings = json.loads(db.execute("SELECT settings FROM run_info WHERE id=1").fetchone()[0])
    if db.execute("PRAGMA user_version").fetchone()[0] != 3 or settings[1] != "hardware" or len(settings) < 3:
        raise ValueError("Expected two-board LAN data including in-TA timing")
    stages = (
        ("Scale (ms)", "scale_ns"), ("Mask stage (ms)", "mask_ns"),
        ("Drone shares (ms)", "drone_shares_ns"), ("WD shares (ms)", "peer_shares_ns"),
        ("WD round trip (ms)", "roundtrip_ns"), ("RTT less WD compute (ms)", "transport_ns"),
        ("Reconstruct + decide (ms)", "reconstruct_decide_ns"),
        ("TA mask call (ms)", "mask_call_ns"), ("TA mask handler (ms)", "mask_internal_ms"),
        ("TA decision call (ms)", "decide_call_ns"), ("TA decision handler (ms)", "decide_internal_ms"),
        ("Total online (ms)", "online_ns"), ("Drone sent (bytes)", "drone_sent_bytes"),
        ("WD sent (bytes)", "wd_sent_bytes"),
        ("TEE time (ms)", "tee_calls_ns"), ("Combined internal TA ticks (ms)", "tee_internal_ms"),
        ("Two-way payload (bytes)", "payload_bytes"),
    )
    for split, (_, _, _, target) in SPLITS.items():
        expected = list(batches(target))
        for mode in "LPR":
            groups = db.execute("SELECT first,rows,energy FROM results WHERE split=? AND mode=? ORDER BY first", (split, mode)).fetchall()
            if len(groups) != len(expected):
                raise ValueError(f"Incomplete {split}/{mode}")
            data = {k: [] for _, k in stages}
            energy = []
            for (first, raw, rail), indices in zip(groups, expected):
                rows = json.loads(raw)
                if first != indices.start or [r["number"] for r in rows] != list(indices):
                    raise ValueError("Missing or repeated protocol pairs")
                for r in rows:
                    r["transport_ns"] = r["roundtrip_ns"] - r["peer_compute_ns"]
                    if r["transport_ns"] < 0:
                        raise ValueError("WD processing exceeds its enclosing round trip")
                    r["payload_bytes"] = r["drone_sent_bytes"] + r["wd_sent_bytes"]
                    r["tee_calls_ns"] = r["mask_call_ns"]
                    r["tee_internal_ms"] = r["mask_internal_ms"]
                    if mode == "R":
                        r["tee_calls_ns"] += r["decide_call_ns"]
                        r["tee_internal_ms"] += r["decide_internal_ms"]
                for _, k in stages:
                    vals = [r[k] for r in rows]
                    applies = (not k.startswith(("mask_call", "mask_internal", "tee_")) or mode != "L") and (
                        not k.startswith(("decide_call", "decide_internal")) or mode == "R")
                    if any((x is not None) != applies for x in vals):
                        raise ValueError(f"Invalid timing coverage for {mode}/{k}")
                    if applies:
                        div = 1e6 if k.endswith("_ns") else 1
                        data[k].append([x / div for x in vals])
                j = check_energy(json.loads(rail))
                if j is not None:
                    energy.append([1000 * j / len(rows)])
            for name, k in stages:
                yield split, name, mode, target, interval(data[k])
            yield split, "Drone energy (mJ/pair)", mode, len(groups), interval(energy)


def check_frame(obs, mode):
    m = obs[mode]
    total = m["ms"] / 1000
    a, b = (m["stages"][k] for k in ("prepare", "sface"))
    boundary = a["ms"] / 1000
    if not 0 < boundary < total or not math.isclose(m["ms"], a["ms"] + b["ms"]):
        raise ValueError("Inconsistent extraction stage times")
    samples = [(t, v * i / 1e6) for t, v, i, _ in m["samples"]]
    for start, end, record in ((0, boundary, a), (boundary, total, b), (0, total, m)):
        saved = record["energy"]
        checked = frame_energy(samples, start, end, 100)
        j = saved["module_extraction_j"]
        if (checked["energy_status"] != saved["energy_status"] or checked["power_samples_in_frame"] != saved["power_samples_in_frame"]
                or (j is None) != (checked["module_extraction_j"] is None)
                or (j is not None and not math.isclose(j, checked["module_extraction_j"], rel_tol=1e-7))):
            raise ValueError("Inconsistent SFace power integral")
    if m["energy"]["energy_status"] != "measured":
        raise ValueError("Expected a bracketed total extraction energy trace")
    return {
        "Face preparation (ms)": a["ms"], "SFace forward (ms)": b["ms"], "Total extraction (ms)": m["ms"],
        "Face preparation (J)": a["energy"]["module_extraction_j"], "SFace forward (J)": b["energy"]["module_extraction_j"],
        "Total extraction (J)": m["energy"]["module_extraction_j"],
        "Peak TA heap (MiB)": obs["ta_peak_heap_bytes"] / 2**20 if mode == "tee" else None,
        "Camera call (ms)": obs["camera_begin_call_ns"] / 1e6 if mode == "tee" else None,
        "Private preparation in TA (ms)": obs["internal_prepare_ms"] if mode == "tee" else None,
        "Forward calls (ms)": obs["step_calls_ns"] / 1e6 if mode == "tee" else None,
        "Forward handlers in TA (ms)": obs["internal_steps_ms"] if mode == "tee" else None,
        "TA extraction handlers (ms)": (obs["internal_prepare_ms"] + obs["internal_steps_ms"]) if mode == "tee" else None,
    }


def sface(db):
    for split in SPLITS:
        expected = {row[2] for row in pair_rows(split)}
        seen, values = set(), {}
        for probe, raw in db.execute("SELECT probe,observation FROM attempts WHERE split=? AND status='valid' ORDER BY probe", (split,)):
            obs = json.loads(raw)
            if probe in seen or obs["coordinates"] != 128 or not 0 < obs["ta_heap_at_pixels_bytes"] <= obs["ta_peak_heap_bytes"]:
                raise ValueError(f"Invalid observation for {probe}")
            seen.add(probe)
            for mode in ("linux", "tee"):
                for name, v in check_frame(obs, mode).items():
                    groups = values.setdefault((name, mode), [])
                    if v is not None:
                        groups.append([v])
        if seen != expected:
            raise ValueError(f"{split}: {len(expected - seen)} missing and {len(seen - expected)} extra probes")
        for (name, mode), groups in values.items():
            yield split, name, mode, len(expected), interval(groups)


def write_table(out, study, rows, columns, caption):
    cells = {}
    with (out / (study + "-statistics.csv")).open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("split", "metric", "environment", "median", "ci95_low", "ci95_high", "covered", "eligible"))
        for split, metric, mode, n, (median, lo, hi, count) in rows:
            writer.writerow((split, metric, mode, median, lo, hi, count, n))
            precision = 0 if metric.endswith("(bytes)") else 3
            result = "--" if median is None else f"{median:.{precision}f}"
            if lo is not None:
                result += f" [{lo:.{precision}f}, {hi:.{precision}f}]"
            if count != n and (count or (study == "sface" and metric.endswith("(J)")) or metric == "Drone energy (mJ/pair)"):
                result += f" ({count}/{n})"
            cells.setdefault((split, metric), {})[mode] = result
    # One compact, standalone tabular per split for a two-column manuscript.
    for split in SPLITS:
        lines = [r"\begin{table*}[t]", r"\centering\small",
                 r"\caption{" + LABEL[split] + ". " + caption + "}",
                 r"\begin{tabular}{l" + "r" * len(columns) + "}", r"\hline",
                 "Metric & " + " & ".join(columns.values()) + r" \\", r"\hline"]
        for (s, metric), by_mode in cells.items():
            if split == s:
                lines.append(metric + " & " + " & ".join(by_mode[k] for k in columns) + r" \\")
        lines.extend([r"\hline", r"\end{tabular}", r"\end{table*}"])
        (out / f"{study}-{split}.tex").write_text("\n".join(lines) + "\n")


METHODS = {"L": "Obscura", "P": "Obscura TEE -- masking",
           "R": "Obscura TEE masking--reconstruction"}


def protocol_peaks(path):
    result = {}
    if path is None:
        return result
    replay = json.loads(path.read_text())
    if replay["uuid"] != "672c27e6-0a62-45fa-a2dd-bae30d340fac" or replay["unit"] != "bytes":
        raise ValueError("Expected hardware online-heap replay from the measurement TA")
    for split, (_, _, _, target) in SPLITS.items():
        for mode in "PR":
            samples = replay["samples"][split][mode]
            sizes = [s["batch_size"] for s in samples]
            if sorted(sizes) != sorted({len(g) for g in batches(target)}):
                raise ValueError(f"Incomplete memory replay for {split}/{mode}")
            if any(not (0 < s["heap_at_online_start"] <= s["online_peak_bytes"]
                        and 0 < s["heap_at_online_end"] <= s["online_peak_bytes"]) for s in samples):
                raise ValueError("Invalid online heap peak")
            result[split, mode] = max(s["online_peak_bytes"] for s in samples)
    return result


def write_compact_table(out, study, rows, peaks):
    estimates = {(s, metric, mode): (eligible, stats) for s, metric, mode, eligible, stats in rows}
    verification = study == "protocol"
    if verification:
        modes = METHODS
        metrics = [("Total online (ms)", 2), ("Drone energy (mJ/pair)", 2),
                   ("WD round trip (ms)", 2), ("Two-way payload (bytes)", 0), ("TEE time (ms)", 3)]
        header = r"Method & Total (ms) & Energy (mJ) & RTT (ms) & Payload (B) & Time (ms) & Heap (KiB)"
        groups = r"& \multicolumn{4}{c}{\textbf{Online verification}} & \multicolumn{2}{c}{\textbf{Trusted application}}"
        caption = ("Online Obscura verification on T3. Each pair compares a stored reference template with a probe. "
                   "Each method evaluates the same pairs, with equal numbers of same-person and different-person pairs in each list.")
        note = ("Energy is the drone module input per pair, amortized over each online batch. "
                "RTT includes wireless-device processing. Payload sums both serialized application messages. "
                "TEE time sums host-observed masking and, where applicable, reconstruction calls for each pair. "
                "Heap is the maximum online TA allocator usage in a separate replay at each measured batch size.")
        if not peaks:
            note += " The memory replay was unavailable (n.m.)."
        label = "tab:obscura-verification-splits"
        sizes = {s: f"{spec[3]:,} verification pairs per method" for s, spec in SPLITS.items()}
        heap_unit = 1024
    else:
        modes = {"linux": "Linux CPU", "tee": "OP-TEE"}
        metrics = [("Face preparation (ms)", 2), ("Face preparation (J)", 3),
                   ("SFace forward (ms)", 2), ("SFace forward (J)", 3),
                   ("Total extraction (ms)", 2), ("Total extraction (J)", 3),
                   ("TA extraction handlers (ms)", 0)]
        header = r"Method & Time (ms) & Energy (J) & Time (ms) & Energy (J) & Time (ms) & Energy (J) & Time (ms) & Heap (MiB)"
        groups = (r"& \multicolumn{2}{c}{\textbf{Face preparation}} & \multicolumn{2}{c}{\textbf{SFace forward}} "
                  r"& \multicolumn{2}{c}{\textbf{Full extraction}} & \multicolumn{2}{c}{\textbf{Trusted application}}")
        caption = ("SFace extraction on the T3 drone, from decoded pixels to the embedding. Within each list, "
                   "each distinct probe image is processed once in Linux and once in OP-TEE, even when it occurs "
                   "in several verification pairs. The D2-1 probes are a subset of the full D2 probes.")
        note = ("Energy is measured at the drone module input. Every probe has valid full-extraction energy in both environments. "
                "TA time sums preparation and forward handler durations (1~ms clock). Heap is the largest TA allocator "
                "peak for the list. Fractions give the number of probes with a valid stage energy reading at the "
                "100~ms sampling interval divided by the number of distinct probes in that list.")
        label = "tab:obscura-sface-splits"
        sizes = {s: f"{estimates[s, 'Total extraction (ms)', 'tee'][0]:,} distinct probe images" for s in SPLITS}
        heap_unit = 1024 ** 2
    ncols = len(metrics) + 2
    header = " & ".join(r"\textbf{" + h + "}" for h in header.split(" & "))
    lines = [r"\begin{table*}[t]", r"\centering\footnotesize",
             r"\setlength{\tabcolsep}{3pt}", r"\renewcommand{\arraystretch}{1.10}",
             r"\caption{" + caption + "}", r"\label{" + label + "}",
             r"\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}l" + "r" * (ncols - 1) + "@{}}",
             r"\hline", groups + r" \\", r"\cline{2-" + str(ncols) + "}", header + r" \\"]
    for split in SPLITS:
        lines += [r"\hline", r"\multicolumn{" + str(ncols) + r"}{l}{\textit{" + LABEL[split] + ", " + sizes[split] + r"}} \\"]
        for mode, title in modes.items():
            numbers, intervals = [title], [""]
            for metric, precision in metrics:
                eligible, (median, lo, hi, covered) = estimates[split, metric, mode]
                value = "--" if median is None else f"{median:.{precision}f}"
                ci = "" if lo is None else f"[{lo:.{precision}f}, {hi:.{precision}f}]"
                # The serialized length may be identical in every resampled batch.
                if metric == "Two-way payload (bytes)" and median == lo == hi:
                    ci = ""
                if ("energy" in metric.lower() or metric.endswith("(J)")) and covered < eligible:
                    ci += f" ({covered}/{eligible})"
                numbers.append(value)
                intervals.append(r"{\scriptsize " + ci.strip() + "}" if ci.strip() else "")
            peak = peaks.get((split, mode))
            heap = f"{peak / heap_unit:.2f}" if peak is not None else ("n.m." if verification and mode != "L" else "--")
            lines += [" & ".join(numbers + [heap]) + r" \\[-1pt]", " & ".join(intervals + [""]) + r" \\"]
    lines += [r"\hline", r"\end{tabular*}", r"\par\smallskip",
              r"\begin{minipage}{\linewidth}\footnotesize "
              + r"Times and energies are medians. Brackets give 95\% within-run bootstrap intervals where estimable. " + note
              + r"\end{minipage}", r"\end{table*}", ""]
    if verification:
        def span(mode, metric="Total online (ms)", digits=2):
            values = [estimates[s, metric, mode][1][0] for s in SPLITS]
            if any(v is None for v in values):
                return None
            return f"{min(values):.{digits}f}--{max(values):.{digits}f}"
        paragraph = (r"Across D1, full D2, and D2-1 (Table~\ref{" + label + "}), median online verification took "
                     + span("L") + "~ms with Obscura and " + span("P") + "~ms with trusted masking and probe norm "
                     + "computation. Moving reconstruction into the TA brought total verification to " + span("R")
                     + "~ms, including " + span("R", "TEE time (ms)", 3) + "~ms in online TA calls.")
        energy = span("R", "Drone energy (mJ/pair)")
        if energy is not None:
            paragraph += " The drone consumed " + energy + "~mJ per verification in this setting."
        lines.append(paragraph)
    (out / f"{study}-all-splits.tex").write_text("\n".join(lines) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", choices=("protocol", "sface"))
    p.add_argument("db", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--heap-replay", type=Path, help="Hardware protocol_heap.py output (default: protocol-heap.json beside database)")
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with read_db(args.db) as db:
        if args.study == "protocol":
            rows = list(protocol(db))
            write_table(args.output, args.study, rows, {k: k for k in "LPR"},
                        r"Stored-embedding verification using original Obscura (L), trusted probe masking and norm computation (P), and trusted masking, norm computation and reconstruction (R). Medians with 95\% within-run batch-bootstrap intervals. Round trip includes WD processing. Energy is measured at the drone input and amortized within each online batch. The TA handler clock resolves 1 ms. A zero reading falls within one clock tick.")
            default_replay = args.db.with_name("protocol-heap.json")
            replay = args.heap_replay or (default_replay if default_replay.exists() else None)
            write_compact_table(args.output, args.study, rows, protocol_peaks(replay))
        else:
            rows = list(sface(db))
            write_table(args.output, args.study, rows, {"linux": "Linux CPU", "tee": "OP-TEE"},
                        r"Matched SFace extractions. Medians with 95\% within-run probe-bootstrap intervals. Energy covers the drone module. Parentheses give partial energy coverage. A dash denotes an unavailable measurement.")
            peaks = {(s, "tee"): peak for s, peak in db.execute(
                "SELECT split,max(json_extract(observation,'$.ta_peak_heap_bytes')) "
                "FROM attempts WHERE status='valid' GROUP BY split")}
            write_compact_table(args.output, args.study, rows, peaks)


if __name__ == "__main__":
    main()
