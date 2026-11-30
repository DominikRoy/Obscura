"""Measure the online TA allocator high-water mark in a separate hardware replay."""

import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import struct

from material import SPLITS, batches, make_row, seal_group
from compare import GROUP_NEXT, GROUP_SETUP, TIMED_DECIDE, TIMED_MASK, seal_reply, server, verify_masked_probe
from run import PROVISION, Session

HEAP_START, HEAP_READ = 31, 32
UUID = "672c27e6-0a62-45fa-a2dd-bae30d340fac"
# Public input for the dedicated measurement UUID.
KEY = hashlib.sha256(b"Obscura public protocol heap fixture v1").digest()


def measure(bridge, profile, mode, count):
    x, q = [1] * 128, [2] * 128
    records = [make_row(x, mode) for _ in range(count)]
    box = seal_group(KEY, mode, profile, [private for _, private in records])
    with contextlib.closing(Session(False, library=bridge)) as ta:
        ta.call(GROUP_SETUP, box)
        live, setup_peak = struct.unpack("<2Q", ta.call(HEAP_START, out_len=16))
        for (slot, masked_x, s0, s1, corr, _, auth), _ in records:
            ta.call(GROUP_NEXT)
            output = ta.call(TIMED_MASK, struct.pack("<128q", *q), 1088 if mode == "P" else 1080)
            packet = output[:1072]
            masked = verify_masked_probe(packet, slot, auth[:32], profile)
            if mode == "P":
                if struct.unpack_from("<Q", output, 1072)[0] != sum(v * v for v in q):
                    raise ValueError("Incorrect squared norm in calibration")
            else:
                local = server(0, s0, masked_x).getFirstRoundMessage(masked)
                peer = server(1, s1, masked_x, corr).getFirstRoundMessage(masked)
                reply = seal_reply(peer, slot, packet[1040:], auth)
                result = ta.call(TIMED_DECIDE, struct.pack("<2Q", *local) + reply, 9)
                if result[0] != 1:
                    raise ValueError("Incorrect decision in calibration")
        end_live, peak = struct.unpack("<2Q", ta.call(HEAP_READ, out_len=16))
        # malloc_reset_stats clears max_allocated even when allocations remain live.
        peak = max(live, end_live, peak)
        if not 0 < count * (1072 if mode == "P" else 1128) <= live <= peak:
            raise ValueError("Inconsistent TA allocator statistics")
        return dict(batch_size=count, heap_at_online_start=live, heap_at_online_end=end_live,
                    online_peak_bytes=peak, setup_peak_bytes=setup_peak)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--bridge", type=Path, default=Path(__file__).resolve().parent / "build/heap-probe/bridge.so")
    args = p.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    with contextlib.closing(Session(False, library=args.bridge)) as ta:
        try:
            ta.call(PROVISION, KEY)
        except RuntimeError as exc:
            if str(exc) != f"TA command {PROVISION} failed: 0xffff0003":
                raise
    result = dict(uuid=UUID, unit="bytes", window="after group setup through final online command", samples={})
    for split, (_, _, profile, target) in SPLITS.items():
        result["samples"][split] = {}
        sizes = sorted({len(group) for group in batches(target)})
        for mode in "PR":
            samples = [measure(args.bridge, profile, mode, size) for size in sizes]
            result["samples"][split][mode] = samples
            print(split, mode, max(s["online_peak_bytes"] for s in samples), flush=True)
    with args.output.open("x") as f:
        json.dump(result, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
