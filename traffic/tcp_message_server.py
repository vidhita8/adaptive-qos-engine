
#!/usr/bin/env python3

"""Persistent TCP message echo server for interactive QoS workloads."""

from __future__ import annotations

import argparse
import socket
import struct
import threading
import time
from socketserver import BaseRequestHandler, ThreadingTCPServer


# Request: payload length, sequence number, client send timestamp.
REQUEST_HEADER = struct.Struct("!IQQ")

# Response: payload length, sequence, client timestamp,
# server receive timestamp, server send timestamp.
RESPONSE_HEADER = struct.Struct("!IQQQQ")

DEFAULT_MAX_PAYLOAD_BYTES = 65535


def recv_exact(sock: socket.socket, size: int) -> bytes | None:
    """Read exactly size bytes, or return None on clean connection closure."""

    data = bytearray()

    while len(data) < size:
        try:
            chunk = sock.recv(size - len(data))
        except InterruptedError:
            continue

        if not chunk:
            if not data:
                return None

            raise ConnectionError(
                "Connection closed in the middle of a TCP frame"
            )

        data.extend(chunk)

    return bytes(data)


class MessageHandler(BaseRequestHandler):
    """Handle multiple framed messages on one persistent TCP connection."""

    def handle(self) -> None:
        client = f"{self.client_address[0]}:{self.client_address[1]}"

        print(f"[TCP MESSAGE] Connected: {client}", flush=True)

        try:
            self.request.setsockopt(
                socket.IPPROTO_TCP,
                socket.TCP_NODELAY,
                1,
            )

            while True:
                raw_header = recv_exact(
                    self.request,
                    REQUEST_HEADER.size,
                )

                if raw_header is None:
                    break

                payload_length, sequence, client_send_ns = (
                    REQUEST_HEADER.unpack(raw_header)
                )

                if not 1 <= payload_length <= self.server.max_payload_bytes:
                    print(
                        f"[TCP MESSAGE] Invalid payload length "
                        f"from {client}: {payload_length}",
                        flush=True,
                    )
                    break

                payload = recv_exact(self.request, payload_length)

                if payload is None:
                    print(
                        f"[TCP MESSAGE] Incomplete payload from {client}",
                        flush=True,
                    )
                    break

                server_receive_ns = time.monotonic_ns()

                response_header = RESPONSE_HEADER.pack(
                    payload_length,
                    sequence,
                    client_send_ns,
                    server_receive_ns,
                    time.monotonic_ns(),
                )

                self.request.sendall(response_header + payload)

        except (BrokenPipeError, ConnectionResetError, ConnectionError):
            pass
        except OSError as exc:
            print(
                f"[TCP MESSAGE] Socket error for {client}: {exc}",
                flush=True,
            )
        finally:
            print(f"[TCP MESSAGE] Disconnected: {client}", flush=True)


class MessageServer(ThreadingTCPServer):
    """Threaded server supporting concurrent persistent client sessions."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        max_payload_bytes: int,
    ) -> None:
        self.max_payload_bytes = max_payload_bytes

        super().__init__(
            address,
            MessageHandler,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Persistent TCP message echo server"
    )

    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Address to bind to (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=6003,
        help="TCP listening port (default: 6003)",
    )
    parser.add_argument(
        "--max-payload-bytes",
        type=int,
        default=DEFAULT_MAX_PAYLOAD_BYTES,
        help="Maximum accepted message payload size",
    )

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    if not 1 <= args.max_payload_bytes <= DEFAULT_MAX_PAYLOAD_BYTES:
        parser.error(
            f"--max-payload-bytes must be between 1 and "
            f"{DEFAULT_MAX_PAYLOAD_BYTES}"
        )

    server = MessageServer(
        (args.host, args.port),
        args.max_payload_bytes,
    )

    print(
        f"[TCP MESSAGE] Listening on {args.host}:{args.port}",
        flush=True,
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[TCP MESSAGE] Shutting down", flush=True)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
