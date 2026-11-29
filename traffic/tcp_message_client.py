
#!/usr/bin/env python3

"""Generate reproducible persistent TCP message traffic for QoS datasets."""

from __future__ import annotations

import argparse
import math
import random
import socket
import struct
import threading
import time


# Must match traffic/tcp_message_server.py exactly.
REQUEST_HEADER = struct.Struct("!IQQ")
RESPONSE_HEADER = struct.Struct("!IQQQQ")

MAX_PAYLOAD_BYTES = 65535


def scheduled_send_ns(
    start_ns: int,
    sequence: int,
    pattern: str,
    rate: float,
    burst_size: int,
    intra_burst_gap_ms: float,
) -> int:
    """Return the scheduled send timestamp for a message."""

    if pattern == "regular":
        interval_ns = int(1e9 / rate)
        return start_ns + sequence * interval_ns

    burst_period_ns = int(burst_size / rate * 1e9)
    intra_gap_ns = int(intra_burst_gap_ms * 1e6)

    burst_index = sequence // burst_size
    position_in_burst = sequence % burst_size

    return (
        start_ns
        + burst_index * burst_period_ns
        + position_in_burst * intra_gap_ns
    )


def build_frame(
    sequence: int,
    client_send_ns: int,
    payload_size: int,
    rng: random.Random,
) -> bytes:
    """Build one length-prefixed TCP message."""

    if not 1 <= payload_size <= MAX_PAYLOAD_BYTES:
        raise ValueError("Invalid TCP message payload size")

    payload = rng.randbytes(payload_size)

    header = REQUEST_HEADER.pack(
        payload_size,
        sequence,
        client_send_ns,
    )

    return header + payload


def recv_exact(
    sock: socket.socket,
    size: int,
    stop_event: threading.Event,
) -> bytes | None:
    """Read exactly size bytes, tolerating socket timeouts."""

    data = bytearray()

    while len(data) < size:
        try:
            chunk = sock.recv(size - len(data))
        except socket.timeout:
            if stop_event.is_set():
                return None
            continue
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


def validate_args(parser, args):
    """Validate client arguments and return the payload range."""

    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")

    if not math.isfinite(args.rate) or args.rate <= 0:
        parser.error("rate must be finite and positive")

    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("duration must be finite and positive")

    if args.sessions < 1:
        parser.error("sessions must be at least 1")

    if args.rounds < 1:
        parser.error("rounds must be at least 1")

    if not math.isfinite(args.drain_ms) or args.drain_ms < 0:
        parser.error("drain-ms must be finite and non-negative")

    if not math.isfinite(args.start_delay) or args.start_delay < 0:
        parser.error("start-delay must be finite and non-negative")

    if args.burst_size < 1:
        parser.error("burst-size must be at least 1")

    if (
        not math.isfinite(args.intra_burst_gap_ms)
        or args.intra_burst_gap_ms < 0
    ):
        parser.error("intra-burst-gap-ms must be finite and non-negative")

    if args.seed < 1:
        parser.error("seed must be at least 1")

    if not (
        1
        <= args.min_payload_bytes
        <= args.max_payload_bytes
        <= MAX_PAYLOAD_BYTES
    ):
        parser.error(
            f"payload sizes must be between 1 and "
            f"{MAX_PAYLOAD_BYTES} bytes"
        )

    if args.pattern == "bursty":
        burst_period = args.burst_size / args.rate
        intra_gap = args.intra_burst_gap_ms / 1000.0

        if (args.burst_size - 1) * intra_gap >= burst_period:
            parser.error(
                "burst size and intra-burst gap are too large "
                "for the requested average rate"
            )

    return args.min_payload_bytes, args.max_payload_bytes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Persistent TCP message traffic generator"
    )

    parser.add_argument("--server", default="10.30.0.2")
    parser.add_argument("--port", type=int, required=True)

    parser.add_argument("--rate", type=float, default=20.0)
    parser.add_argument("--duration", type=float, default=30.0)

    parser.add_argument(
        "--sessions",
        type=int,
        default=1,
        help="Number of independent persistent TCP connections per round",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="Number of sequential rounds using fresh TCP connections",
    )
    parser.add_argument(
        "--drain-ms",
        type=float,
        default=150.0,
        help="Post-round response drain window in milliseconds",
    )

    parser.add_argument(
        "--pattern",
        choices=["regular", "bursty"],
        default="regular",
    )
    parser.add_argument("--burst-size", type=int, default=5)
    parser.add_argument("--intra-burst-gap-ms", type=float, default=2.0)

    parser.add_argument("--min-payload-bytes", type=int, default=64)
    parser.add_argument("--max-payload-bytes", type=int, default=256)

    parser.add_argument("--start-delay", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=1)

    return parser


def receive_responses(
    sock: socket.socket,
    stop_event: threading.Event,
    stats: dict,
    sent_timestamps: dict[int, int],
    timestamp_lock: threading.Lock,
) -> None:
    """Receive echoed messages independently of the sender."""

    try:
        while not stop_event.is_set():
            raw_header = recv_exact(
                sock,
                RESPONSE_HEADER.size,
                stop_event,
            )

            if raw_header is None:
                break

            (
                payload_length,
                sequence,
                client_send_ns,
                server_receive_ns,
                server_send_ns,
            ) = RESPONSE_HEADER.unpack(raw_header)

            if not 1 <= payload_length <= MAX_PAYLOAD_BYTES:
                stats["invalid_responses"] += 1
                break

            payload = recv_exact(
                sock,
                payload_length,
                stop_event,
            )

            if payload is None:
                stats["invalid_responses"] += 1
                break

            receive_ns = time.monotonic_ns()

            # Remove the entry after receiving its response so the
            # timestamp dictionary does not grow for the entire session.
            with timestamp_lock:
                expected_send_ns = sent_timestamps.pop(sequence, None)

            if expected_send_ns != client_send_ns:
                stats["invalid_responses"] += 1
                continue

            rtt_ns = receive_ns - client_send_ns
            server_processing_ns = server_send_ns - server_receive_ns

            if rtt_ns < 0 or server_processing_ns < 0:
                stats["invalid_responses"] += 1
                continue

            stats["responses"] += 1
            stats["rtt_total_ns"] += rtt_ns
            stats["server_processing_total_ns"] += server_processing_ns
            stats["rtt_min_ns"] = min(stats["rtt_min_ns"], rtt_ns)
            stats["rtt_max_ns"] = max(stats["rtt_max_ns"], rtt_ns)

    except (ConnectionError, OSError) as exc:
        if not stop_event.is_set():
            stats["receive_errors"] += 1
            stats["last_error"] = str(exc)


def send_messages(
    sock: socket.socket,
    args,
    minimum: int,
    maximum: int,
    round_index: int,
    session_index: int,
    start_ns: int,
    stats: dict,
    sent_timestamps: dict[int, int],
    timestamp_lock: threading.Lock,
) -> None:
    """Send messages according to the configured schedule."""

    rng = random.Random(
        args.seed + round_index * args.sessions + session_index
    )

    deadline_ns = start_ns + int(args.duration * 1e9)
    sequence = 0

    while True:
        scheduled_ns = scheduled_send_ns(
            start_ns,
            sequence,
            args.pattern,
            args.rate,
            args.burst_size,
            args.intra_burst_gap_ms,
        )

        if scheduled_ns >= deadline_ns:
            break

        now_ns = time.monotonic_ns()

        if now_ns < scheduled_ns:
            time.sleep(min((scheduled_ns - now_ns) / 1e9, 0.01))
            continue

        send_ns = time.monotonic_ns()
        payload_size = rng.randint(minimum, maximum)

        frame = build_frame(
            sequence,
            send_ns,
            payload_size,
            rng,
        )

        # Register before sending. The server may echo immediately,
        # so registering after sendall() would introduce a race.
        with timestamp_lock:
            sent_timestamps[sequence] = send_ns

        try:
            sock.sendall(frame)
        except OSError as exc:
            with timestamp_lock:
                sent_timestamps.pop(sequence, None)

            stats["send_errors"] += 1
            stats["last_error"] = str(exc)
            break

        stats["messages_sent"] += 1
        stats["bytes_sent"] += payload_size
        sequence += 1


def create_stats() -> dict:
    return {
        "messages_sent": 0,
        "bytes_sent": 0,
        "send_errors": 0,
        "receive_errors": 0,
        "responses": 0,
        "invalid_responses": 0,
        "rtt_total_ns": 0,
        "server_processing_total_ns": 0,
        "rtt_min_ns": float("inf"),
        "rtt_max_ns": 0,
        "last_error": "",
    }


def run_round(
    args,
    minimum: int,
    maximum: int,
    round_index: int,
) -> list[dict]:
    """Run concurrent persistent TCP sessions for one round."""

    sessions = []

    for session_index in range(args.sessions):
        stats = create_stats()

        try:
            sock = socket.create_connection(
                (args.server, args.port),
                timeout=5.0,
            )
            sock.setsockopt(
                socket.IPPROTO_TCP,
                socket.TCP_NODELAY,
                1,
            )
            sock.settimeout(0.2)

        except OSError as exc:
            stats["send_errors"] += 1
            stats["last_error"] = str(exc)
            sessions.append({"stats": stats})
            continue

        sessions.append(
            {
                "socket": sock,
                "stats": stats,
                "stop_event": threading.Event(),
                "timestamps": {},
                "timestamp_lock": threading.Lock(),
            }
        )

    active_sessions = [
        session for session in sessions if "socket" in session
    ]

    if not active_sessions:
        return [session["stats"] for session in sessions]

    start_ns = time.monotonic_ns()

    receiver_threads = []
    sender_threads = []

    for session_index, session in enumerate(sessions):
        if "socket" not in session:
            continue

        sock = session["socket"]
        stats = session["stats"]
        stop_event = session["stop_event"]
        timestamps = session["timestamps"]
        timestamp_lock = session["timestamp_lock"]

        receiver = threading.Thread(
            target=receive_responses,
            args=(
                sock,
                stop_event,
                stats,
                timestamps,
                timestamp_lock,
            ),
            name=f"tcp-receiver-{round_index}-{session_index}",
        )

        sender = threading.Thread(
            target=send_messages,
            args=(
                sock,
                args,
                minimum,
                maximum,
                round_index,
                session_index,
                start_ns,
                stats,
                timestamps,
                timestamp_lock,
            ),
            name=f"tcp-sender-{round_index}-{session_index}",
        )

        receiver_threads.append(receiver)
        sender_threads.append(sender)

    try:
        for thread in receiver_threads:
            thread.start()

        for thread in sender_threads:
            thread.start()

        for thread in sender_threads:
            thread.join()

        # Allow responses to arrive after the scheduled sending period.
        if args.drain_ms > 0:
            time.sleep(args.drain_ms / 1000.0)

    finally:
        for session in active_sessions:
            session["stop_event"].set()

        # Closing the sockets unblocks any receiver still waiting for data.
        for session in active_sessions:
            try:
                session["socket"].shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

            session["socket"].close()

        for thread in receiver_threads:
            if thread.is_alive():
                thread.join(timeout=2.0)

        for thread in sender_threads:
            if thread.is_alive():
                thread.join(timeout=2.0)

    return [session["stats"] for session in sessions]


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    minimum, maximum = validate_args(parser, args)

    if args.start_delay > 0:
        time.sleep(args.start_delay)

    print(
        f"[DATASET TCP] {args.server}:{args.port} "
        f"sessions={args.sessions} rounds={args.rounds} "
        f"pattern={args.pattern} rate={args.rate}messages/s/session "
        f"duration={args.duration}s seed={args.seed}",
        flush=True,
    )

    start_ns = time.monotonic_ns()
    totals = create_stats()

    try:
        for round_index in range(args.rounds):
            round_stats = run_round(
                args,
                minimum,
                maximum,
                round_index,
            )

            for stats in round_stats:
                for key in totals:
                    if key == "last_error":
                        continue
                    if key == "rtt_min_ns":
                        totals[key] = min(totals[key], stats[key])
                    elif key == "rtt_max_ns":
                        totals[key] = max(totals[key], stats[key])
                    else:
                        totals[key] += stats[key]

                if stats["last_error"]:
                    print(
                        f"[DATASET TCP] Session error: "
                        f"{stats['last_error']}",
                        flush=True,
                    )

    except KeyboardInterrupt:
        print("\n[DATASET TCP] Interrupted", flush=True)

    elapsed = (time.monotonic_ns() - start_ns) / 1e9

    sent = totals["messages_sent"]
    responses = totals["responses"]

    print(f"Sessions:          {args.sessions * args.rounds}")
    print(f"Messages sent:     {sent}")
    print(f"Responses:         {responses}")
    print(f"Send errors:       {totals['send_errors']}")
    print(f"Receive errors:    {totals['receive_errors']}")
    print(f"Invalid responses: {totals['invalid_responses']}")
    print(f"Bytes sent:        {totals['bytes_sent']}")
    print(f"Elapsed:           {elapsed:.3f}s")
    print(f"Actual rate:       {sent / max(elapsed, 1e-9):.2f} messages/s")

    if responses:
        print(
            f"Mean RTT:          "
            f"{totals['rtt_total_ns'] / responses / 1e6:.3f} ms"
        )
        print(
            f"Min RTT:           "
            f"{totals['rtt_min_ns'] / 1e6:.3f} ms"
        )
        print(
            f"Max RTT:           "
            f"{totals['rtt_max_ns'] / 1e6:.3f} ms"
        )
        print(
            f"Mean server time:  "
            f"{totals['server_processing_total_ns'] / responses / 1e6:.3f} ms"
        )

    print(
        f"Response ratio:    "
        f"{responses / max(sent, 1) * 100:.2f}%"
    )


if __name__ == "__main__":
    main()
