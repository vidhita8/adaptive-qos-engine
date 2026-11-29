
#!/usr/bin/env python3
"""Receive paced logical streaming chunks over one persistent UDP socket."""

from __future__ import annotations

import argparse
import random
import socket
import struct
import time


REGISTER_MAGIC = b"QREG"
STREAM_MAGIC = b"QSTR"

REGISTER_HEADER = struct.Struct("!4sIIIIQ")
STREAM_HEADER = struct.Struct("!4sQHH")

DEFAULT_DATAGRAM_BYTES = 1200
MAX_DATAGRAM_BYTES = 1472


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="UDP streaming dataset client"
    )
    parser.add_argument("--server", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--chunk-bytes", type=int, required=True)
    parser.add_argument("--chunk-interval-s", type=float, required=True)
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

    if args.chunk_bytes < 1:
        parser.error("--chunk-bytes must be positive")

    if args.chunk_interval_s <= 0:
        parser.error("--chunk-interval-s must be positive")

    if not 64 <= args.datagram_payload_bytes <= MAX_DATAGRAM_BYTES:
        parser.error(
            f"--datagram-payload-bytes must be between 64 "
            f"and {MAX_DATAGRAM_BYTES}"
        )

    if args.datagram_payload_bytes <= STREAM_HEADER.size:
        parser.error(
            "Datagram payload must be larger than the streaming header"
        )

    if args.duration <= 0:
        parser.error("--duration must be positive")

    if args.start_delay < 0:
        parser.error("--start-delay cannot be negative")


def build_registration(
    chunk_bytes: int,
    chunk_interval_s: float,
    datagram_payload_bytes: int,
    duration_s: float,
    seed: int,
) -> bytes:
    interval_us = max(1, round(chunk_interval_s * 1_000_000))
    duration_ms = max(1, round(duration_s * 1000))

    return REGISTER_HEADER.pack(
        REGISTER_MAGIC,
        chunk_bytes,
        interval_us,
        datagram_payload_bytes,
        duration_ms,
        seed & 0xFFFFFFFFFFFFFFFF,
    )


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    validate_args(parser, args)

    if args.start_delay:
        time.sleep(args.start_delay)

    rng = random.Random(args.seed)
    del rng  # The stream payload is generated deterministically by the server.

    server = (args.server, args.port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.2)

    received_datagrams = 0
    received_bytes = 0
    invalid_datagrams = 0
    unique_sequences: set[int] = set()
    duplicate_datagrams = 0
    out_of_order_datagrams = 0
    highest_sequence = -1

    start_ns = time.monotonic_ns()

    try:
        sock.sendto(
            build_registration(
                args.chunk_bytes,
                args.chunk_interval_s,
                args.datagram_payload_bytes,
                args.duration,
                args.seed,
            ),
            server,
        )

        # Allow a short drain interval after the server's configured duration.
        deadline_ns = (
            start_ns
            + int((args.duration + 1.0) * 1_000_000_000)
        )

        while time.monotonic_ns() < deadline_ns:
            try:
                packet, source = sock.recvfrom(MAX_DATAGRAM_BYTES + 1)
            except socket.timeout:
                continue

            if source[0] != args.server:
                invalid_datagrams += 1
                continue

            if len(packet) < STREAM_HEADER.size:
                invalid_datagrams += 1
                continue

            try:
                magic, sequence, chunk_index, total_datagrams = (
                    STREAM_HEADER.unpack_from(packet)
                )
            except struct.error:
                invalid_datagrams += 1
                continue

            if (
                magic != STREAM_MAGIC
                or total_datagrams < 1
                or chunk_index >= total_datagrams
                or len(packet) > args.datagram_payload_bytes
            ):
                invalid_datagrams += 1
                continue

            received_datagrams += 1
            received_bytes += len(packet)

            if sequence in unique_sequences:
                duplicate_datagrams += 1
            else:
                unique_sequences.add(sequence)

            if sequence < highest_sequence:
                out_of_order_datagrams += 1

            highest_sequence = max(highest_sequence, sequence)

    finally:
        sock.close()

    elapsed_s = max(
        (time.monotonic_ns() - start_ns) / 1_000_000_000,
        1e-9,
    )

    print(
        "[UDP STREAMING] "
        f"datagrams={received_datagrams} "
        f"unique={len(unique_sequences)} "
        f"bytes={received_bytes} "
        f"invalid={invalid_datagrams} "
        f"duplicates={duplicate_datagrams} "
        f"out_of_order={out_of_order_datagrams} "
        f"elapsed_s={elapsed_s:.3f} "
        f"throughput_mbps={received_bytes * 8 / elapsed_s / 1_000_000:.3f}",
        flush=True,
    )


if __name__ == "__main__":
    main()
