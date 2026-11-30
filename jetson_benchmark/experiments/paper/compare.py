"""Time original Obscura arithmetic with the drone and wireless-device TNO processes."""

import asyncio
import contextlib
import hmac
import struct
import sys
import time

from material import ROOT, NAMES, VEC, load_shares

sys.path.insert(0, str(ROOT / "obscura-protocol"))
from obscura import Server
from common.helper import plain_convert_raw
from run import PROVISION, DECIDE, Session
from ina_meter import InputRail
from power import frame_energy
from thresholds import NUMERATORS, DEN

MASK_STORED, MASK_BENCH = 24, 25
GROUP_SETUP, GROUP_NEXT = 26, 27
TIMED_MASK, TIMED_DECIDE = 28, 29
PORT = 61753


@contextlib.asynccontextmanager
async def peer_pool(local_port, peer_host, peer_port, *, local_host="127.0.0.1"):
    from tno.mpc.communication import Pool

    pool = Pool(max_retries=2)
    try:
        pool.add_http_server(addr=local_host, port=local_port)
        pool.add_http_client("server", addr=peer_host, port=peer_port)
        await pool.http_server.server_task
        yield pool
    finally:
        await pool.shutdown()


def server(role, shares, masked_x, corr=None):
    s = Server(role)
    s.vec_s = VEC.unpack(masked_x)
    s.circuit = load_shares(shares, role)
    if role == 1:
        for i, k in enumerate(NAMES[2:]):
            s.circuit[k] = VEC.unpack_from(corr, i * VEC.size)
    return s


def verify_masked_probe(packet, slot, mac_key, profile):
    """WD verifies the TA tag before using the public masked coordinates."""
    aad = packet[:1040] + (b"D" if profile == "droneface" else b"")
    if (
        len(packet) != 1072
        or packet[:16] != slot
        or not hmac.compare_digest(hmac.digest(mac_key, aad, "sha256"), packet[1040:])
    ):
        raise ValueError("Invalid masked packet")
    return VEC.unpack_from(packet, 16)


def seal_reply(shares, slot, packet_tag, auth):
    """Protect the WD's two output shares on their way to DECIDE."""
    ct = bytes(a ^ b for a, b in zip(struct.pack("<2Q", *shares), auth[32:48]))
    return ct + hmac.digest(auth[56:], slot + packet_tag + ct, "sha256")


async def peer_group(pool, mode, profile, prepared):
    timings = []
    for slot, s, auth in prepared:
        ident = slot.hex()
        packet = await asyncio.wait_for(pool.recv("server", ident + "/Y"), 30)
        start = time.perf_counter_ns()
        if mode == "L":
            masked = packet
        else:
            masked = verify_masked_probe(packet, slot, auth[:32], profile)
        before = time.perf_counter_ns()
        shares = s.getFirstRoundMessage(masked)
        after = time.perf_counter_ns()
        if mode == "R":
            reply = seal_reply(shares, slot, packet[1040:], auth)
        else:
            reply = shares
        done = time.perf_counter_ns()
        sender = pool.pool_handlers["server"]
        sent = sender.total_bytes_sent
        await pool.send("server", reply, ident + "/shares")
        timings.append((after - before, done - start, sender.total_bytes_sent - sent))
    return timings


def rail_record(meter, start, end):
    samples = meter.trace(start, end)
    energy = frame_energy([(t, v * i / 1e6) for t, v, i, d in samples], start, end, 100)
    return dict(
        **energy,
        elapsed_s=end - start,
        samples=[[t - start, v, i, d] for t, v, i, d in samples],
    )


def mask_in_ta(session, mode, q):
    # P returns an extra drone-local uint64; only the masked packet goes to TNO.
    size = 1080 if mode == "P" else 1072
    result = session.call(MASK_STORED, struct.pack("<128q", *q), size)
    norm = struct.unpack_from("<Q", result, 1072)[0] if mode == "P" else None
    return result[:1072], norm


def mark_norm_placement(log):
    version = log.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and not log.execute("SELECT 1 FROM results LIMIT 1").fetchone():
        log.execute("PRAGMA user_version = 3")
    elif version != 3:
        raise ValueError("Use a fresh output directory for the in-TA probe norm")


def timed_call(session, command, payload, size):
    start = time.perf_counter_ns()
    result = session.call(command, payload, size + 8)
    host_ns = time.perf_counter_ns() - start
    return result[:size], host_ns, struct.unpack_from("<Q", result, size)[0]


async def one(pool, mode, profile, record, session):
    number, label, expected, ident, s, raw, mask, probe = record
    if session:
        session.call(GROUP_NEXT)
    probe_norm = None
    mask_call_ns = mask_internal_ms = decide_call_ns = decide_internal_ms = None
    sender = pool.pool_handlers["server"]
    sent = sender.total_bytes_sent
    start = time.perf_counter_ns()
    q = plain_convert_raw(raw)
    scaled = time.perf_counter_ns()
    if mode == "L":
        masked = packet = s.maskProbe(q, mask)
    else:
        size = 1080 if mode == "P" else 1072
        result, mask_call_ns, mask_internal_ms = timed_call(session, TIMED_MASK, struct.pack("<128q", *q), size)
        packet = result[:1072]
        if mode == "P":
            probe_norm = struct.unpack_from("<Q", result, 1072)[0]
        masked = VEC.unpack_from(packet, 16)
    masked_at = time.perf_counter_ns()
    local = s.getFirstRoundMessage(masked)
    shared = time.perf_counter_ns()
    await pool.send("server", packet, ident + "/Y")
    reply = await asyncio.wait_for(pool.recv("server", ident + "/shares"), 30)
    arrived = time.perf_counter_ns()
    if mode == "R":
        result, decide_call_ns, decide_internal_ms = timed_call(session, TIMED_DECIDE, struct.pack("<2Q", *local) + reply, 1)
        bit = result[0]
    else:
        bit = int(s.reconstructDecision(local, reply, q, NUMERATORS[profile] / DEN, probe_norm=probe_norm))
    end = time.perf_counter_ns()
    if bit != expected:
        raise ValueError(f"Decision differs from oracle: {number}/{mode}")
    return dict(
        number=number,
        mode=mode,
        label=label,
        decision=bit,
        slot=ident,
        probe=probe,
        mask_call_ns=mask_call_ns, mask_internal_ms=mask_internal_ms,
        decide_call_ns=decide_call_ns, decide_internal_ms=decide_internal_ms,
        drone_sent_bytes=sender.total_bytes_sent-sent,
        scale_ns=scaled - start,
        mask_ns=masked_at - scaled,
        drone_shares_ns=shared - masked_at,
        roundtrip_ns=arrived - shared,
        reconstruct_decide_ns=end - arrived,
        online_ns=end - start,
    )
