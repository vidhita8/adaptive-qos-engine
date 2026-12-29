"""Dedicated UDP capacity probes with monotonic timing for the testbed."""

import argparse
import json
import os
from queue import SimpleQueue
import select
import socket
import struct
import sys
from threading import Thread
import time

PORT = 29990
MARK = 0x70
REQUEST = struct.Struct("!QQ")
REPLY = struct.Struct("!QQQQ")
PERIOD_NS = 100_000_000


def reflect(sock):
    while True:
        payload, peer = sock.recvfrom(REPLY.size + 1)
        received = time.monotonic_ns()
        if len(payload) != REQUEST.size:
            continue
        sequence, sent = REQUEST.unpack(payload)
        sock.sendto(REPLY.pack(sequence, sent, received, time.monotonic_ns()), peer)


def samples(sock, *, ipv6, count):
    sock.setblocking(False)
    start = time.monotonic_ns()
    timeout_ns = 2_000_000_000
    overhead = 48 if ipv6 else 28
    pending = {}
    sequence = 0
    while sequence < count or pending:
        now = time.monotonic_ns()
        deadline = start + sequence * PERIOD_NS
        if sequence < count and now >= deadline:
            sent = time.monotonic_ns()
            lateness = (sent - deadline) / 1e6
            sock.send(REQUEST.pack(sequence, sent))
            pending[sequence] = (sent, lateness)
            sequence += 1
            continue
        if pending:
            oldest = next(iter(pending))
            sent, lateness = pending[oldest]
            expiry = sent + timeout_ns
            if now >= expiry:
                del pending[oldest]
                yield {
                    "sequence": oldest, "timestamp": now / 1e9,
                    "sent_at": sent / 1e9, "send_lateness_ms": lateness,
                    "timing_valid": lateness <= 25, "probe_loss": True,
                    "ip_bytes": overhead + REQUEST.size,
                }
                continue
        else:
            expiry = float("inf")
        wake = min(deadline, expiry) if sequence < count else expiry
        if not select.select([sock], [], [], max(0, (wake - now) / 1e9))[0]:
            continue
        payload = sock.recv(REPLY.size + 1)
        arrival = time.monotonic_ns()
        if len(payload) != REPLY.size:
            continue
        echoed, sent, remote_receive, remote_send = REPLY.unpack(payload)
        original = pending.get(echoed)
        if original is None or original[0] != sent:
            continue
        _, lateness = pending.pop(echoed)
        row = {
            "sequence": echoed, "timestamp": arrival / 1e9,
            "sent_at": sent / 1e9, "send_lateness_ms": lateness,
            "timing_valid": lateness <= 25, "probe_loss": False,
            "ip_bytes": 2 * overhead + REQUEST.size + REPLY.size,
            "rtt_ms": (arrival - sent) / 1e6,
        }
        if sent <= remote_receive <= remote_send <= arrival:
            row.update(upload_delay_ms=(remote_receive - sent) / 1e6,
                       download_delay_ms=(arrival - remote_send) / 1e6)
        yield row


def stream(probe_rows):
    queue = SimpleQueue()
    stopped = object()

    def write():
        try:
            for row in iter(queue.get, stopped):
                print(json.dumps(row), flush=True)
        except BrokenPipeError:
            # The supervised worker can be killed independently of the prober.
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
            os._exit(0)

    writer = Thread(target=write)
    writer.start()
    try:
        for row in probe_rows:
            queue.put(row)
    finally:
        queue.put(stopped)
        writer.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("reflect", "probe"))
    parser.add_argument("address")
    parser.add_argument("--ipv6", action="store_true")
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--unmarked", action="store_true",
                        help="Allow unprivileged loopback smoke tests")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    family = socket.AF_INET6 if args.ipv6 else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        if not args.unmarked:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, MARK)
        endpoint = (args.address, PORT)
        if args.mode == "reflect":
            sock.bind(endpoint)
            reflect(sock)
        else:
            sock.connect(endpoint)
            stream(samples(sock, ipv6=args.ipv6, count=args.count))


if __name__ == "__main__":
    main()
