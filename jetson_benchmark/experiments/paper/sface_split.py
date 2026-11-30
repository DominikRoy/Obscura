"""Prepare fresh sealed public probes and measure matched SFace runs per split."""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from material import E, SPLITS, pair_rows
from sface_fresh import (
    BENCH,
    Model,
    Reference,
    InputRail,
    measure,
    prepare,
    seal_frame,
    sensor_pixels,
)


def probes(split):
    return sorted({row[2] for row in pair_rows(split)})


def image_path(root, probe):
    if not probe.startswith("../") or ".." in Path(probe[3:]).parts:
        raise ValueError("Unexpected probe path")
    return root / probe[3:]


def make_inputs(args):
    key = args.key.read_bytes()
    completed = set()
    if args.retry_from:
        with contextlib.closing(sqlite3.connect(args.retry_from.resolve().as_uri() + "?mode=ro", uri=True)) as old:
            completed.update(old.execute("SELECT split,probe FROM attempts WHERE status='valid'"))
    if args.attempts < 1:
        raise ValueError("Supply at least one fresh slot per probe")
    tmp = args.delivery.with_suffix(".building")
    if args.delivery.exists() or tmp.exists():
        raise FileExistsError(args.delivery)
    with contextlib.closing(sqlite3.connect(tmp)) as db:
        db.execute(
            "CREATE TABLE frames(split,probe,slot BLOB UNIQUE,hash,box,camera,PRIMARY KEY(split,probe,slot))"
        )
        for split in SPLITS:
            with db:
                for probe in probes(split):
                    if (split, probe) in completed:
                        continue
                    pixels = sensor_pixels(image_path(args.images, probe), 640)
                    digest = hashlib.sha256(pixels).hexdigest()
                    for _ in range(args.attempts):
                        box, _ = prepare("A", [0] * 128, key, camera=True)
                        slot = box[1:17]
                        db.execute(
                            "INSERT INTO frames VALUES(?,?,?,?,?,?)",
                            (
                                split,
                                probe,
                                slot,
                                digest,
                                box,
                                seal_frame(pixels, slot, key),
                            ),
                        )
            print(split, db.execute("SELECT count(DISTINCT probe) FROM frames WHERE split=?", (split,)).fetchone()[0], flush=True)
    tmp.rename(args.delivery)


def run(args):
    model, ref = (
        Model(BENCH / "secure_sface/generated"),
        Reference(E / "build/plain_sface.so"),
    )
    with contextlib.ExitStack() as stack:
        lock = stack.enter_context(args.output.with_suffix(".lock").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        src = stack.enter_context(
            contextlib.closing(
                sqlite3.connect(args.delivery.resolve().as_uri() + "?mode=ro", uri=True)
            )
        )
        db = stack.enter_context(contextlib.closing(sqlite3.connect(args.output)))
        db.execute(
            "CREATE TABLE IF NOT EXISTS attempts(split,probe,slot BLOB PRIMARY KEY,status,observation)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS lookup ON attempts(split,probe,status)")
        meter = stack.enter_context(InputRail())
        missing = 0
        for split in SPLITS:
            population = probes(split)
            for index, probe in enumerate(population):
                if db.execute(
                    "SELECT 1 FROM attempts WHERE split=? AND probe=? AND status='valid'",
                    (split, probe),
                ).fetchone():
                    continue
                pixels = sensor_pixels(image_path(args.images, probe), 640)
                digest = hashlib.sha256(pixels).hexdigest()
                valid = False
                for slot, expected, box, camera in src.execute(
                    "SELECT slot,hash,box,camera FROM frames WHERE split=? AND probe=? ORDER BY rowid",
                    (split, probe),
                ):
                    if expected != digest:
                        raise ValueError(f"Pixel mismatch for {probe}")
                    if db.execute(
                        "SELECT 1 FROM attempts WHERE slot=?", (slot,)
                    ).fetchone():
                        continue
                    with db:
                        db.execute(
                            "INSERT INTO attempts VALUES(?,?,?,'reserved',NULL)",
                            (split, probe, slot),
                        )
                    try:
                        obs = measure(
                            pixels,
                            box,
                            camera,
                            model,
                            ref,
                            meter,
                            tee_first=bool(index % 2),
                            instrument=True,
                        )
                        obs["first"] = "tee" if index % 2 else "linux"
                        valid = all(
                            obs[m]["energy"]["energy_status"] == "measured"
                            for m in ("linux", "tee")
                        )
                        status = "valid" if valid else "invalid_energy"
                    except ValueError as exc:
                        status, obs = "invalid", {"error": str(exc)}
                    with db:
                        db.execute(
                            "UPDATE attempts SET status=?,observation=? WHERE slot=?",
                            (status, json.dumps(obs), slot),
                        )
                    if valid:
                        break
                if not valid:
                    missing += 1
                    print(split, probe, "needs fresh material", flush=True)
                if index == 0 or (index + 1) % 20 == 0 or index + 1 == len(population):
                    print(split, index + 1, len(population), flush=True)
        if missing:
            raise RuntimeError(f"Fresh retry deliveries needed for {missing} probes")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("prepare")
    a.add_argument("key", type=Path)
    a.add_argument("--attempts", type=int, default=3)
    a.add_argument("--retry-from", type=Path, help="Prepare fresh slots only for missing observations in an earlier result DB")
    r = sub.add_parser("run")
    r.add_argument("output", type=Path)
    for cmd in (a, r):
        cmd.add_argument("images", type=Path)
        cmd.add_argument("delivery", type=Path)
    args = p.parse_args()
    os.umask(0o077)
    if args.command == "prepare":
        make_inputs(args)
    else:
        run(args)
