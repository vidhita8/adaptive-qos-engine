
#!/usr/bin/env python3
"""Serve paced UDP streaming chunks and receive UDP bulk uploads."""

from __future__ import annotations

import argparse
import selectors
import socket
import struct
import threading
import time
from pathlib import Path


REGISTER_MAGIC = b"QREG"
STREAM_MAGIC = b"QSTR"

REGISTER_HEADER = struct.Struct("!4sIIIIQ")
STREAM_HEADER = struct.Struct("!4sQHH")

DEFAULT_MAX_CHUNK_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_DATAGRAM_BYTES = 1472


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="UDP streaming and bulk dataset server"
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
    )
    parser.add_argument(
        "--streaming-ports",
        nargs="*",
        type=int,
        default=[],
    )
    parser.add_argument(
        "--bulk-ports",
        nargs="*",
        type=int,
        default=[],
    )
    parser.add_argument(
        "--max-chunk-bytes",
        type=int,
        default=DEFAULT_MAX_CHUNK_BYTES,
    )
    return parser


def validate_args(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> None:
    ports = args.streaming_ports + args.bulk_ports

    if not ports:
        parser.error("At least one streaming or bulk port is required")

    if len(ports) != len(set(ports)):
        parser.error("Server ports must be unique")

    if any(port < 1 or port > 65535 for port in ports):
        parser.error("Ports must be between 1 and 65535")

    if args.max_chunk_bytes < 1:
        parser.error("--max-chunk-bytes must be positive")


def stream_chunks(
    server_socket: socket.socket,
    client_address: tuple[str, int],
    chunk_bytes: int,
    interval_us: int,
    datagram_bytes: int,
    duration_ms: int,
    seed: int,
    stop_event: threading.Event,
) -> None:
    """Send logical chunks as sequenced UDP datagrams to one client."""
    payload_capacity = datagram_bytes - STREAM_HEADER.size
    if payload_capacity <= 0:
        return

    datagrams_per_chunk = (
        chunk_bytes + payload_capacity - 1
    ) // payload_capacity

    if datagrams_per_chunk > 65535:
        return

    start_ns = time.monotonic_ns()
    end_ns = start_ns + duration_ms * 1_000_000
    interval_ns = interval_us * 1000

    sequence = 0
    chunk_index = 0
    next_chunk_ns = start_ns

    while not stop_event.is_set():
        now_ns = time.monotonic_ns()

        if now_ns >= end_ns:
            break

        if now_ns < next_chunk_ns:
            remaining_s = (next_chunk_ns - now_ns) / 1_000_000_000
            stop_event.wait(min(remaining_s, 0.05))
            continue

        remaining_chunk_bytes = chunk_bytes

        for datagram_index in range(datagrams_per_chunk):
            if stop_event.is_set() or time.monotonic_ns() >= end_ns:
                break

            data_size = min(payload_capacity, remaining_chunk_bytes)
            header = STREAM_HEADER.pack(
                STREAM_MAGIC,
                sequence,
                datagram_index,
                datagrams_per_chunk,
            )

            # Deterministic content makes test runs reproducible without
            # transmitting application data from any external source.
            data = bytes(
                (seed + sequence + offset) & 0xFF
                for offset in range(data_size)
            )

            try:
                server_socket.sendto(header + data, client_address)
            except OSError:
                return

            remaining_chunk_bytes -= data_size
            sequence += 1

        chunk_index += 1
        next_chunk_ns += interval_ns

        # Avoid an unbounded catch-up burst if the server falls behind.
        if next_chunk_ns < time.monotonic_ns() - interval_ns:
            next_chunk_ns = time.monotonic_ns() + interval_ns

    del chunk_index


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    validate_args(parser, args)

    selector = selectors.DefaultSelector()
    sockets: list[socket.socket] = []
    sender_threads: list[threading.Thread] = []
    stop_event = threading.Event()

    try:
        for port in args.streaming_ports:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((args.host, port))
            sock.setblocking(False)
            selector.register(sock, selectors.EVENT_READ, "streaming")
            sockets.append(sock)
            print(f"[UDP SERVER] Streaming port {port}", flush=True)

        for port in args.bulk_ports:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((args.host, port))
            sock.setblocking(False)
            selector.register(sock, selectors.EVENT_READ, "bulk")
            sockets.append(sock)
            print(f"[UDP SERVER] Bulk port {port}", flush=True)

        while True:
            for key, _ in selector.select(timeout=0.5):
                sock = key.fileobj
                workload = key.data

                try:
                    packet, client_address = sock.recvfrom(65535)
                except OSError:
                    continue

                if workload == "bulk":
                    # Bulk uploads are intentionally one-way. Drain packets
                    # so the sender does not build an unbounded receive queue.
                    continue

                if len(packet) != REGISTER_HEADER.size:
                    continue

                try:
                    (
                        magic,
                        chunk_bytes,
                        interval_us,
                        datagram_bytes,
                        duration_ms,
                        seed,
                    ) = REGISTER_HEADER.unpack(packet)
                except struct.error:
                    continue

                if magic != REGISTER_MAGIC:
                    continue

                if (
                    chunk_bytes < 1
                    or chunk_bytes > args.max_chunk_bytes
                    or interval_us < 1
                    or datagram_bytes <= STREAM_HEADER.size
                    or datagram_bytes > DEFAULT_MAX_DATAGRAM_BYTES
                    or duration_ms < 1
                ):
                    continue

                thread = threading.Thread(
                    target=stream_chunks,
                    args=(
                        sock,
                        client_address,
                        chunk_bytes,
                        interval_us,
                        datagram_bytes,
                        duration_ms,
                        seed,
                        stop_event,
                    ),
                    daemon=True,
                )
                thread.start()
                sender_threads.append(thread)

    except KeyboardInterrupt:
        print("\n[UDP SERVER] Stopping", flush=True)

    finally:
        stop_event.set()

        for sock in sockets:
            try:
                selector.unregister(sock)
            except Exception:
                pass
            sock.close()

        selector.close()

        for thread in sender_threads:
            thread.join(timeout=2)


if __name__ == "__main__":
    main()
