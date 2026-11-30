"""Linux reference extraction from the same decoded pixels as the trusted application."""

import ctypes as ct
import struct
import time
from pathlib import Path

import numpy as np


HERE = Path(__file__).resolve().parent


class Reference:
    def __init__(self, library=None):
        self.lib = ct.CDLL(str(library or HERE / "build/native.so"))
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
        self.model = ct.CDLL(str(library or HERE / "build/test_oracle.so"))
        self.model.test_extract.argtypes = [ct.c_void_p] * 3
        self.blob = (HERE.parent / "secure_sface/generated/weights.bin").read_bytes()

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
        if self.model.test_extract(crop, self.blob, vector):
            raise ValueError("SFace failed")
        return vector, info[0], info[1]
