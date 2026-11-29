
import random
import socket
import struct
import threading
import unittest

from traffic.tcp_message_client import (
    MAX_PAYLOAD_BYTES,
    REQUEST_HEADER,
    RESPONSE_HEADER,
    build_frame,
    build_parser,
    create_stats,
    recv_exact,
    run_round,
    scheduled_send_ns,
    validate_args,
)


class TCPMessageClientTests(unittest.TestCase):

    def test_regular_schedule_uses_fixed_intervals(self):
        start = 1_000_000_000
        rate = 20

        times = [
            scheduled_send_ns(
                start, i, "regular", rate, 5, 2
            )
            for i in range(5)
        ]

        interval = int(1e9 / rate)

        self.assertEqual(times[0], start)
        self.assertEqual(
            [times[i + 1] - times[i] for i in range(4)],
            [interval] * 4,
        )

    def test_bursty_schedule_groups_messages(self):
        start = 1_000_000_000
        rate = 20
        burst_size = 5
        gap_ms = 2

        times = [
            scheduled_send_ns(
                start, i, "bursty", rate, burst_size, gap_ms
            )
            for i in range(10)
        ]

        gap_ns = 2_000_000
        burst_period_ns = 250_000_000

        self.assertEqual(times[0], start)
        self.assertEqual(times[1] - times[0], gap_ns)
        self.assertEqual(times[4] - times[3], gap_ns)
        self.assertEqual(
            times[5] - times[4],
            burst_period_ns - 4 * gap_ns,
        )
        self.assertEqual(times[6] - times[5], gap_ns)

    def test_bursty_schedule_is_reproducible(self):
        first = [
            scheduled_send_ns(
                1000, i, "bursty", 40, 5, 2
            )
            for i in range(20)
        ]

        second = [
            scheduled_send_ns(
                1000, i, "bursty", 40, 5, 2
            )
            for i in range(20)
        ]

        self.assertEqual(first, second)

    def test_frame_contains_header_and_payload(self):
        rng = random.Random(42)

        frame = build_frame(
            sequence=7,
            client_send_ns=123456789,
            payload_size=160,
            rng=rng,
        )

        payload_length, sequence, timestamp = (
            REQUEST_HEADER.unpack(frame[:REQUEST_HEADER.size])
        )

        self.assertEqual(payload_length, 160)
        self.assertEqual(sequence, 7)
        self.assertEqual(timestamp, 123456789)
        self.assertEqual(len(frame), REQUEST_HEADER.size + 160)

    def test_frame_payload_is_reproducible(self):
        first = build_frame(1, 100, 200, random.Random(42))
        second = build_frame(1, 100, 200, random.Random(42))

        self.assertEqual(first, second)

    def test_frame_rejects_invalid_payload_sizes(self):
        for size in (0, -1, MAX_PAYLOAD_BYTES + 1):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    build_frame(1, 100, size, random.Random(1))

    def test_recv_exact_handles_partial_socket_reads(self):
        receiver, sender = socket.socketpair()

        try:
            expected = b"persistent-tcp-frame"

            def send_fragments():
                for part in (b"pers", b"istent-", b"tcp-", b"frame"):
                    sender.sendall(part)

            thread = threading.Thread(target=send_fragments)
            thread.start()

            actual = recv_exact(
                receiver,
                len(expected),
                threading.Event(),
            )

            thread.join(timeout=1)

            self.assertEqual(actual, expected)
        finally:
            receiver.close()
            sender.close()

    def test_recv_exact_returns_none_on_clean_close(self):
        receiver, sender = socket.socketpair()

        try:
            sender.close()

            self.assertIsNone(
                recv_exact(receiver, 8, threading.Event())
            )
        finally:
            receiver.close()

    def test_recv_exact_rejects_partial_frame_close(self):
        receiver, sender = socket.socketpair()

        try:
            sender.sendall(b"abc")
            sender.close()

            with self.assertRaises(ConnectionError):
                recv_exact(receiver, 8, threading.Event())
        finally:
            receiver.close()

    def test_response_header_has_expected_layout(self):
        packed = RESPONSE_HEADER.pack(
            128,
            7,
            1000,
            2000,
            3000,
        )

        self.assertEqual(len(packed), RESPONSE_HEADER.size)
        self.assertEqual(
            RESPONSE_HEADER.unpack(packed),
            (128, 7, 1000, 2000, 3000),
        )

    def test_parser_defaults(self):
        parser = build_parser()
        args = parser.parse_args(["--port", "6003"])

        self.assertEqual(args.server, "10.30.0.2")
        self.assertEqual(args.rate, 20.0)
        self.assertEqual(args.duration, 30.0)
        self.assertEqual(args.sessions, 1)
        self.assertEqual(args.rounds, 1)
        self.assertEqual(args.pattern, "regular")
        self.assertEqual(args.min_payload_bytes, 64)
        self.assertEqual(args.max_payload_bytes, 256)

    def test_valid_arguments_return_payload_range(self):
        parser = build_parser()
        args = parser.parse_args([
            "--port", "6003",
            "--min-payload-bytes", "128",
            "--max-payload-bytes", "512",
        ])

        self.assertEqual(
            validate_args(parser, args),
            (128, 512),
        )

    def test_invalid_arguments_are_rejected(self):
        parser = build_parser()

        bad_arguments = (
            ["--port", "0"],
            ["--port", "65536"],
            ["--port", "6003", "--rate", "0"],
            ["--port", "6003", "--rate", "nan"],
            ["--port", "6003", "--duration", "0"],
            ["--port", "6003", "--sessions", "0"],
            ["--port", "6003", "--rounds", "0"],
            ["--port", "6003", "--drain-ms", "-1"],
            ["--port", "6003", "--start-delay", "-1"],
            ["--port", "6003", "--burst-size", "0"],
            ["--port", "6003", "--intra-burst-gap-ms", "-1"],
            ["--port", "6003", "--seed", "0"],
            ["--port", "6003", "--min-payload-bytes", "0"],
            ["--port", "6003", "--max-payload-bytes", "65536"],
            [
                "--port", "6003",
                "--min-payload-bytes", "512",
                "--max-payload-bytes", "128",
            ],
            [
                "--port", "6003",
                "--pattern", "bursty",
                "--rate", "10",
                "--burst-size", "5",
                "--intra-burst-gap-ms", "250",
            ],
        )

        for bad_args in bad_arguments:
            with self.subTest(bad_args=bad_args):
                args = parser.parse_args(bad_args)

                with self.assertRaises(SystemExit):
                    validate_args(parser, args)

    def test_run_round_uses_multiple_persistent_sessions(self):
        from traffic.tcp_message_server import MessageServer

        server = MessageServer(("127.0.0.1", 0), 65535)
        server_thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
        )
        server_thread.start()

        try:
            host, port = server.server_address

            parser = build_parser()
            args = parser.parse_args([
                "--server", host,
                "--port", str(port),
                "--rate", "20",
                "--duration", "0.25",
                "--sessions", "2",
                "--rounds", "1",
                "--drain-ms", "150",
                "--pattern", "regular",
                "--min-payload-bytes", "64",
                "--max-payload-bytes", "128",
            ])

            minimum, maximum = validate_args(parser, args)

            results = run_round(
                args,
                minimum,
                maximum,
                round_index=0,
            )

            self.assertEqual(len(results), 2)

            for stats in results:
                with self.subTest(stats=stats):
                    self.assertGreater(stats["messages_sent"], 0)
                    self.assertEqual(
                        stats["responses"],
                        stats["messages_sent"],
                    )
                    self.assertEqual(stats["send_errors"], 0)
                    self.assertEqual(stats["receive_errors"], 0)
                    self.assertEqual(stats["invalid_responses"], 0)
                    self.assertGreater(stats["bytes_sent"], 0)

        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
