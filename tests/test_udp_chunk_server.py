
import socket
import struct
import threading
import unittest

from traffic.udp_chunk_server import (
    DEFAULT_MAX_CHUNK_BYTES,
    REGISTER_HEADER,
    REGISTER_MAGIC,
    STREAM_HEADER,
    STREAM_MAGIC,
    build_parser,
    stream_chunks,
    validate_args,
)


class UdpChunkServerTests(unittest.TestCase):

    def test_parser_defaults(self):
        args = build_parser().parse_args([])

        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.streaming_ports, [])
        self.assertEqual(args.bulk_ports, [])
        self.assertEqual(args.max_chunk_bytes, DEFAULT_MAX_CHUNK_BYTES)

    def test_streaming_port_is_accepted(self):
        parser = build_parser()
        args = parser.parse_args(["--streaming-ports", "6100"])

        validate_args(parser, args)

    def test_bulk_port_is_accepted(self):
        parser = build_parser()
        args = parser.parse_args(["--bulk-ports", "6101"])

        validate_args(parser, args)

    def test_both_workload_types_are_accepted(self):
        parser = build_parser()
        args = parser.parse_args([
            "--streaming-ports", "6100",
            "--bulk-ports", "6101",
        ])

        validate_args(parser, args)

    def test_no_ports_is_rejected(self):
        parser = build_parser()
        args = parser.parse_args([])

        with self.assertRaises(SystemExit):
            validate_args(parser, args)

    def test_duplicate_ports_are_rejected(self):
        parser = build_parser()
        args = parser.parse_args([
            "--streaming-ports", "6100",
            "--bulk-ports", "6100",
        ])

        with self.assertRaises(SystemExit):
            validate_args(parser, args)

    def test_invalid_port_is_rejected(self):
        parser = build_parser()
        args = parser.parse_args(["--bulk-ports", "70000"])

        with self.assertRaises(SystemExit):
            validate_args(parser, args)

    def test_nonpositive_max_chunk_size_is_rejected(self):
        parser = build_parser()
        args = parser.parse_args([
            "--bulk-ports", "6100",
            "--max-chunk-bytes", "0",
        ])

        with self.assertRaises(SystemExit):
            validate_args(parser, args)

    def test_registration_header_layout(self):
        packet = REGISTER_HEADER.pack(
            REGISTER_MAGIC,
            4096,
            1_000_000,
            1200,
            5000,
            42,
        )

        (
            magic,
            chunk_bytes,
            interval_us,
            datagram_bytes,
            duration_ms,
            seed,
        ) = REGISTER_HEADER.unpack(packet)

        self.assertEqual(magic, REGISTER_MAGIC)
        self.assertEqual(chunk_bytes, 4096)
        self.assertEqual(interval_us, 1_000_000)
        self.assertEqual(datagram_bytes, 1200)
        self.assertEqual(duration_ms, 5000)
        self.assertEqual(seed, 42)

    def test_stream_chunks_sends_valid_datagrams(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(1.0)

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        stop_event = threading.Event()

        try:
            stream_chunks(
                server_socket=sender,
                client_address=receiver.getsockname(),
                chunk_bytes=100,
                interval_us=100_000,
                datagram_bytes=64,
                duration_ms=250,
                seed=7,
                stop_event=stop_event,
            )

            packets = []
            while True:
                try:
                    packets.append(receiver.recvfrom(1024)[0])
                except socket.timeout:
                    break

            self.assertGreaterEqual(len(packets), 2)

            sequences = []

            for packet in packets:
                self.assertGreaterEqual(len(packet), STREAM_HEADER.size)

                magic, sequence, chunk_index, total_datagrams = (
                    STREAM_HEADER.unpack_from(packet)
                )

                self.assertEqual(magic, STREAM_MAGIC)
                self.assertGreaterEqual(total_datagrams, 1)
                self.assertLess(chunk_index, total_datagrams)
                self.assertLessEqual(len(packet), 64)

                sequences.append(sequence)

            self.assertEqual(sequences, sorted(sequences))
            self.assertEqual(len(sequences), len(set(sequences)))

        finally:
            stop_event.set()
            sender.close()
            receiver.close()

    def test_stream_chunks_stops_when_event_is_set(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.bind(("127.0.0.1", 0))

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        stop_event = threading.Event()
        stop_event.set()

        try:
            stream_chunks(
                server_socket=sender,
                client_address=receiver.getsockname(),
                chunk_bytes=100,
                interval_us=100_000,
                datagram_bytes=1200,
                duration_ms=1000,
                seed=1,
                stop_event=stop_event,
            )

            receiver.settimeout(0.05)

            with self.assertRaises(socket.timeout):
                receiver.recvfrom(2048)

        finally:
            sender.close()
            receiver.close()


if __name__ == "__main__":
    unittest.main()
