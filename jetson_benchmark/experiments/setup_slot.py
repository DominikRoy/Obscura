"""Trusted dealer/owner process. No live probe is read during setup."""

import argparse
import os
import secrets
import struct
from pathlib import Path

from thresholds import NUMERATORS


def exclusive(path, data):
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as f:
        f.write(data)


MODEL_DIGEST = bytes.fromhex("0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79")


def prepare(mode, x, key, profile="lfw", *, camera=False):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    slot = secrets.token_bytes(16)
    numerator = NUMERATORS[profile]
    # Uppercase is the historical LFW wire format. The header is authenticated.
    wire_mode = mode.lower() if profile == "droneface" else mode
    if mode != "A" or not camera:
        raise ValueError("Expected a standalone SFace camera slot")
    header = bytes([ord(wire_mode) | (0x80 if camera else 0)]) + slot
    iv = secrets.token_bytes(12)
    roles = []
    plain = struct.pack("<128q", *x)
    domain = f"obscura-v1/SFace128/trunc256/tau2={numerator:08d}e-8/".encode("ascii")
    digest = MODEL_DIGEST
    return header + iv + AESGCM(key).encrypt(iv, plain, domain + digest + header), roles


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a new dealer commissioning key.")
    parser.add_argument("action", choices=["keygen"])
    parser.add_argument("key", type=Path)
    exclusive(parser.parse_args().key, secrets.token_bytes(32))
