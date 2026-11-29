
#!/usr/bin/env python3
"""Generate paced one-way UDP bulk upload traffic."""

from __future__ import annotations

import argparse
import socket
import struct
import time


BULK_MAGIC = b"QBLK"
BULK_HEADER = struct.Struct("!4sQ")

DEFAULT_DATAGRAM_BYTES = 1200
MAX_DATAGRAM_BYTES = 1472


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="UDP bulk upload dataset client"
    )
    parser.add_argument("--server", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--rate-mbps", type=float, required=True)
    parser.add_argument(
        "--datagram-payload-bytes",
        type=int,
        default=DEFAULT_DATAGRAM_BYTES,
    )
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--start-delay", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=1)
    return parser


def validate_args(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> None:
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    if args.rate_mbps <= 0:
        parser.error("--rate-mbps must be positive")

    if not 64 <= args.datagram_payload_bytes <= MAX_DATAGRAM_BYTES:
        parser.error(
            f"--datagram-payload-bytes must be between 64 "
            f"and {MAX_DATAGRAM_BYTES}"
        )

    if args.datagram_payload_bytes <= BULK_HEADER.size:
        parser.error("Datagram payload must be larger than the bulk header")

    if args.duration <= 0:
        parser.error("--duration must be positive")

    if args.start_delay < 0:
        parser.error("--start-delay cannot be negative")


def build_datagram(
    sequence: int,
    datagram_payload_bytes: int,
    seed: int,
) -> bytes:
    header = BULK_HEADER.pack(
        BULK_MAGIC,
        sequence,
    )
    data_size = datagram_payload_bytes - len(header)
    data = bytes(
        (seed + sequence + offset) & 0xFF
        for offset in range(data_size)
    )
    return header + data


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    validate_args(parser, args)

    if args.start_delay:
        time.sleep(args.start_delay)

    server = (args.server, args.port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    datagram = build_datagram(
        0,
        args.datagram_payload_bytes,
        args.seed,
    )
    datagram_bytes = len(datagram)

    target_bytes_per_second = args.rate_mbps * 1_000_000 / 8
    interval_s = datagram_bytes / target_bytes_per_second

    sent_datagrams = 0
    sent_bytes = 0
    send_errors = 0

    start_ns = time.monotonic_ns()
    end_ns = start_ns + int(args.duration * 1_000_000_000)
    next_send_ns = start_ns

    try:
        while time.monotonic_ns() < end_ns:
            now_ns = time.monotonic_ns()

            if now_ns < next_send_ns:
                time.sleep(
                    min(
                        (next_send_ns - now_ns) / 1_000_000_000,
                        0.01,
                    )
                )
                continue

            packet = build_datagram(
                sent_datagrams,
                args.datagram_payload_bytes,
                args.seed,
            )

            try:
                sock.sendto(packet, server)
                sent_datagrams += 1
                sent_bytes += len(packet)
            except OSError:
                send_errors += 1

            next_send_ns += int(interval_s * 1_000_000_000)

            # Do not compensate for a long scheduling pause by creating a
            # large burst of packets.
            if next_send_ns < time.monotonic_ns() - int(interval_s * 1e9):
                next_send_ns = time.monotonic_ns() + int(
                    interval_s * 1_000_000_000
                )

    finally:
        sock.close()

    elapsed_s = max(
        (time.monotonic_ns() - start_ns) / 1_000_000_000,
        1e-9,
    )

    actual_mbps = sent_bytes * 8 / elapsed_s / 1_000_000

    print(
        "[UDP BULK] "
        f"datagrams={sent_datagrams} "
        f"bytes={sent_bytes} "
        f"errors={send_errors} "
        f"elapsed_s={elapsed_s:.3f} "
        f"target_mbps={args.rate_mbps:.3f} "
        f"actual_mbps={actual_mbps:.3f}",
        flush=True,
    )


if __name__ == "__main__":
    main()
