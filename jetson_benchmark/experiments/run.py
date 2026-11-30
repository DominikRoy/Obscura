"""One frame, one experiment session. Hardware is the default and never falls back."""

import argparse
import contextlib
import ctypes as ct
import hashlib
import json
import struct
import sys
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH))
PROVISION, SETUP, STEP, FINISH, DECIDE = 10, 11, 13, 14, 20
CAMERA_BEGIN, CAMERA_TIMING, CAMERA_HEAP = 21, 22, 23


class Session:
    def __init__(self, native, *, library=None):
        name = "native.so" if native else "bridge.so"
        self.lib = ct.CDLL(str(library if library is not None else HERE / "build" / name))
        self.lib.exp_open.argtypes = [ct.POINTER(ct.c_void_p)]
        self.lib.exp_open.restype = ct.c_uint32
        self.lib.exp_call.argtypes = [
            ct.c_void_p,
            ct.c_uint32,
            ct.c_void_p,
            ct.c_size_t,
            ct.c_void_p,
            ct.c_size_t,
        ]
        self.lib.exp_call.restype = ct.c_uint32
        self.lib.exp_close.argtypes = [ct.c_void_p]
        self.lib.exp_close.restype = None
        self.handle = ct.c_void_p()
        rc = self.lib.exp_open(ct.byref(self.handle))
        if rc:
            raise RuntimeError(f"Experiment TA session open failed: 0x{rc:08x}")

    def close(self):
        self.lib.exp_close(self.handle)

    def call(self, cmd, payload=b"", out_len=0):
        data = ct.create_string_buffer(out_len) if out_len else None
        rc = self.lib.exp_call(self.handle, cmd, payload, len(payload), data, out_len)
        if rc:
            raise RuntimeError(f"TA command {cmd} failed: 0x{rc:08x}")
        return data.raw if data is not None else None


def camera_heap(session):
    live, peak = struct.unpack("<2Q", session.call(CAMERA_HEAP, out_len=16))
    if not 0 < live <= peak <= 12 * 1024 * 1024:
        raise ValueError("Measured TA heap unavailable. Install the build with CFG_WITH_STATS=y.")
    return live, peak


def camera_clock(session):
    """Bracket three TA clock readings on the meter's Linux monotonic timeline."""
    bounds = []
    for _ in range(3):
        before = time.monotonic()
        data = session.call(CAMERA_TIMING, out_len=24)
        after = time.monotonic()
        tick, pixels_ms, embedding_ms = struct.unpack("<3Q", data)
        # A reported tick represents the interval [tick, tick + 1) ms.
        bounds.append((before - (tick + 1) / 1000, after - tick / 1000))
    return bounds, pixels_ms, embedding_ms


def private_window(session, before_bounds, host_start, host_embedding):
    after_bounds, pixels_ms, embedding_ms = camera_clock(session)
    if not 0 < pixels_ms < embedding_ms:
        raise ValueError("Missing or unordered TA camera timestamps")
    bounds = before_bounds + after_bounds
    low = max(b[0] for b in bounds)
    high = min(b[1] for b in bounds)
    info = {"private_pixels_to_embedding_ms": embedding_ms - pixels_ms}
    if high < low:
        return info, None, "inconsistent TA and meter clocks"
    # Midpoint of both the offset interval and the 1 ms TA clock tick.
    offset = (low + high) / 2 + 0.0005
    error_ms = (high - low) * 500 + 0.5
    info["private_window_clock_error_bound_ms"] = error_ms
    start, end = pixels_ms / 1000 + offset, embedding_ms / 1000 + offset
    if (
        error_ms > 5
        or start < host_start - error_ms / 1000
        or end > host_embedding + error_ms / 1000
    ):
        return info, None, "clock mapping exceeds timing bounds"
    info.update(
        private_pixels_from_frame_s=start - host_start,
        private_embedding_from_frame_s=end - host_start,
    )
    return info, (start, end), "aligned"


class Model:
    def __init__(self, root):
        manifest = json.loads((root / "manifest.json").read_text())
        blob = (root / "weights.bin").read_bytes()
        if hashlib.sha256(blob).hexdigest() != manifest["blob_sha256"]:
            raise ValueError("Weight bundle digest mismatch")
        self.blocks = [
            blob[t["offset"] : t["offset"] + t["size"]] for t in manifest["steps"]
        ]

    def extract(self, session, pixels, *, clock=None):
        if clock is not None:
            call_start = time.perf_counter_ns()
        session.call(CAMERA_BEGIN, pixels)
        if clock is not None:
            clock["crop_ready"] = time.monotonic()
            clock["camera_begin_call_ns"] = time.perf_counter_ns() - call_start
            clock["step_calls_ns"] = 0
        for block in self.blocks:
            if clock is not None:
                call_start = time.perf_counter_ns()
            session.call(STEP, block)
            if clock is not None:
                clock["step_calls_ns"] += time.perf_counter_ns() - call_start
        if clock is not None:
            clock["embedding_ready"] = time.monotonic()
        return session.call(FINISH, out_len=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Commission the drone TA on first use.")
    parser.add_argument("--commission", required=True, type=Path, metavar="KEY")
    key = parser.parse_args().commission.read_bytes()
    if len(key) != 32:
        parser.error("Provide the 32-byte key generated by the trusted dealer")
    with contextlib.closing(Session(False)) as session:
        session.call(PROVISION, key)
    print("Commissioned the experiment TA")
