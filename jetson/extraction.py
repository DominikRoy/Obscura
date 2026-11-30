"""Measure Linux and OP-TEE extraction from the same decoded pixels."""

import contextlib
import ctypes as ct
import hashlib
import struct
import time

import numpy as np

from run import HERE, MODEL_DIR, Session, SETUP, camera_clock, camera_heap, private_window
from power import frame_energy


class Reference:
    def __init__(self):
        self.lib = ct.CDLL(str(HERE / "build/plain_sface.so"))
        self.lib.frame_detector_bytes.restype = ct.c_size_t
        self.lib.frame_crop.argtypes = [
            ct.c_void_p,
            ct.c_int,
            ct.c_int,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_size_t,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_void_p,
        ]
        self.lib.test_extract.argtypes = [ct.c_void_p] * 3
        self.blob = (MODEL_DIR / "weights.bin").read_bytes()

    def extract_pixels(self, pixels, *, clock=None):
        w, h = struct.unpack_from("<HH", pixels)
        buffers = [np.empty(802816, np.uint32) for _ in range(2)]
        workspace = ct.create_string_buffer(self.lib.frame_detector_bytes())
        crop = ct.create_string_buffer(112 * 112 * 3)
        info = (ct.c_int * 6)()
        if self.lib.frame_crop(
            pixels[4:],
            w,
            h,
            buffers[0].ctypes.data,
            buffers[1].ctypes.data,
            buffers[0].size,
            workspace,
            crop,
            info,
        ):
            raise ValueError("Camera front end failed")
        if clock is not None:
            clock["crop_ready"] = time.monotonic()
        vector = (ct.c_float * 128)()
        if self.lib.test_extract(crop, self.blob, vector):
            raise ValueError("SFace failed")
        return vector, info[0], info[1]


def measure(
    pixels, box, sealed, model, reference, meter, *, tee_first=False, instrument=False
):
    metrics = {"pixels_sha256": hashlib.sha256(pixels).hexdigest(), "coordinates": 128}

    def linux():
        linux_marks = {}
        start = time.monotonic()
        vector, _, _ = reference.extract_pixels(pixels, clock=linux_marks)
        end = time.monotonic()
        if len(vector) != 128:
            raise ValueError("Invalid SFace output dimension")
        return ("linux", start, linux_marks["crop_ready"], end)

    def trusted():
        with contextlib.closing(Session(False)) as session:
            session.call(SETUP, box)
            bounds, _, _ = camera_clock(session)
            marks = {}
            start = time.monotonic()
            model.extract(session, sealed, clock=marks)
            timing, private, status = private_window(
                session, bounds, start, marks["embedding_ready"]
            )
            if private is None:
                raise ValueError(status)
            live, peak = camera_heap(session)
            metrics.update(
                ta_timing=timing, ta_heap_at_pixels_bytes=live, ta_peak_heap_bytes=peak
            )
            if instrument:
                prep_ms, steps_ms = struct.unpack("<2Q", session.call(30, out_len=16))
                metrics.update(
                    internal_prepare_ms=prep_ms,
                    internal_steps_ms=steps_ms,
                    camera_begin_call_ns=marks["camera_begin_call_ns"],
                    step_calls_ns=marks["step_calls_ns"],
                )
            return ("tee", private[0], marks["crop_ready"], private[1])

    for fn in (trusted, linux) if tee_first else (linux, trusted):
        mode, start, split, end = fn()
        if not start < split < end:
            raise ValueError(f"{mode} crop boundary outside the extraction window")
        samples = meter.trace(start, end)
        energy = frame_energy(
            [(t, v * i / 1e6) for t, v, i, _ in samples], start, end, 100
        )
        watts = [(t, v * i / 1e6) for t, v, i, _ in samples]
        stages = {}
        for name, a, b in (("prepare", start, split), ("sface", split, end)):
            stages[name] = dict(
                ms=(b - a) * 1000, energy=frame_energy(watts, a, b, 100)
            )
        metrics[mode] = dict(
            stages=stages,
            ms=(end - start) * 1000,
            energy=energy,
            samples=[[t - start, v, i, d] for t, v, i, d in samples],
        )
    return metrics
