
import argparse
import struct
import unittest

from traffic.udp_streaming_client import (
    DEFAULT_DATAGRAM_BYTES as STREAM_DEFAULT_DATAGRAM_BYTES,
    MAX_DATAGRAM_BYTES as STREAM_MAX_DATAGRAM_BYTES,
    REGISTER_HEADER,
    REGISTER_MAGIC,
    STREAM_HEADER,
    build_registration,
    build_parser as build_streaming_parser,
    validate_args as validate_streaming_args,
)

from traffic.udp_bulk_client import (
    BULK_HEADER,
    BULK_MAGIC,
    DEFAULT_DATAGRAM_BYTES as BULK_DEFAULT_DATAGRAM_BYTES,
    MAX_DATAGRAM_BYTES as BULK_MAX_DATAGRAM_BYTES,
    build_datagram,
    build_parser as build_bulk_parser,
    validate_args as validate_bulk_args,
)


class UdpStreamingClientTests(unittest.TestCase):

    def test_parser_defaults(self):
        args = build_streaming_parser().parse_args([
            "--port", "6100",
            "--chunk-bytes", "100000",
            "--chunk-interval-s", "2",
            "--duration", "30",
        ])

        self.assertEqual(args.server, "127.0.0.1")
        self.assertEqual(args.port, 6100)
        self.assertEqual(args.chunk_bytes, 100000)
        self.assertEqual(args.chunk_interval_s, 2)
        self.assertEqual(
            args.datagram_payload_bytes,
            STREAM_DEFAULT_DATAGRAM_BYTES,
        )
        self.assertEqual(args.duration, 30)
        self.assertEqual(args.start_delay, 0.0)
        self.assertEqual(args.seed, 1)

    def test_valid_arguments(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "256000",
            "--chunk-interval-s", "2",
            "--datagram-payload-bytes", "1200",
            "--duration", "30",
        ])

        validate_streaming_args(parser, args)

    def test_invalid_port_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "70000",
            "--chunk-bytes", "1000",
            "--chunk-interval-s", "1",
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_nonpositive_chunk_size_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "0",
            "--chunk-interval-s", "1",
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_nonpositive_interval_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "1000",
            "--chunk-interval-s", "0",
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_small_datagram_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "1000",
            "--chunk-interval-s", "1",
            "--datagram-payload-bytes", "10",
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_oversized_datagram_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "1000",
            "--chunk-interval-s", "1",
            "--datagram-payload-bytes",
            str(STREAM_MAX_DATAGRAM_BYTES + 1),
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_negative_start_delay_is_rejected(self):
        parser = build_streaming_parser()
        args = parser.parse_args([
            "--port", "6100",
            "--chunk-bytes", "1000",
            "--chunk-interval-s", "1",
            "--duration", "10",
            "--start-delay", "-1",
        ])

        with self.assertRaises(SystemExit):
            validate_streaming_args(parser, args)

    def test_registration_encodes_all_fields(self):
        packet = build_registration(
            chunk_bytes=256000,
            chunk_interval_s=2.5,
            datagram_payload_bytes=1200,
            duration_s=30,
            seed=123,
        )

        self.assertEqual(len(packet), REGISTER_HEADER.size)

        (
            magic,
            chunk_bytes,
            interval_us,
            datagram_bytes,
            duration_ms,
            seed,
        ) = REGISTER_HEADER.unpack(packet)

        self.assertEqual(magic, REGISTER_MAGIC)
        self.assertEqual(chunk_bytes, 256000)
        self.assertEqual(interval_us, 2_500_000)
        self.assertEqual(datagram_bytes, 1200)
        self.assertEqual(duration_ms, 30_000)
        self.assertEqual(seed, 123)


class UdpBulkClientTests(unittest.TestCase):

    def test_parser_defaults(self):
        args = build_bulk_parser().parse_args([
            "--port", "6200",
            "--rate-mbps", "5",
            "--duration", "30",
        ])

        self.assertEqual(args.server, "127.0.0.1")
        self.assertEqual(args.port, 6200)
        self.assertEqual(args.rate_mbps, 5)
        self.assertEqual(
            args.datagram_payload_bytes,
            BULK_DEFAULT_DATAGRAM_BYTES,
        )
        self.assertEqual(args.duration, 30)
        self.assertEqual(args.start_delay, 0.0)
        self.assertEqual(args.seed, 1)

    def test_valid_arguments(self):
        parser = build_bulk_parser()
        args = parser.parse_args([
            "--port", "6200",
            "--rate-mbps", "5",
            "--datagram-payload-bytes", "1200",
            "--duration", "30",
        ])

        validate_bulk_args(parser, args)

    def test_nonpositive_rate_is_rejected(self):
        parser = build_bulk_parser()
        args = parser.parse_args([
            "--port", "6200",
            "--rate-mbps", "0",
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_bulk_args(parser, args)

    def test_nonpositive_duration_is_rejected(self):
        parser = build_bulk_parser()
        args = parser.parse_args([
            "--port", "6200",
            "--rate-mbps", "5",
            "--duration", "0",
        ])

        with self.assertRaises(SystemExit):
            validate_bulk_args(parser, args)

    def test_invalid_datagram_size_is_rejected(self):
        parser = build_bulk_parser()
        args = parser.parse_args([
            "--port", "6200",
            "--rate-mbps", "5",
            "--datagram-payload-bytes",
            str(BULK_MAX_DATAGRAM_BYTES + 1),
            "--duration", "10",
        ])

        with self.assertRaises(SystemExit):
            validate_bulk_args(parser, args)

    def test_negative_start_delay_is_rejected(self):
        parser = build_bulk_parser()
        args = parser.parse_args([
            "--port", "6200",
            "--rate-mbps", "5",
            "--duration", "10",
            "--start-delay", "-1",
        ])

        with self.assertRaises(SystemExit):
            validate_bulk_args(parser, args)

    def test_datagram_has_expected_size_and_header(self):
        packet = build_datagram(
            sequence=17,
            datagram_payload_bytes=1200,
            seed=9,
        )

        self.assertEqual(len(packet), 1200)

        magic, sequence = BULK_HEADER.unpack_from(packet)

        self.assertEqual(magic, BULK_MAGIC)
        self.assertEqual(sequence, 17)

    def test_datagram_payload_is_deterministic(self):
        first = build_datagram(5, 1200, 99)
        second = build_datagram(5, 1200, 99)

        self.assertEqual(first, second)

    def test_datagram_payload_changes_with_sequence(self):
        first = build_datagram(5, 1200, 99)
        second = build_datagram(6, 1200, 99)

        self.assertNotEqual(first, second)

    def test_datagram_payload_changes_with_seed(self):
        first = build_datagram(5, 1200, 99)
        second = build_datagram(5, 1200, 100)

        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
