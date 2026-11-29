
import socket
import struct
import threading
import unittest

from traffic.tcp_message_server import (
    DEFAULT_MAX_PAYLOAD_BYTES,
    MessageServer,
    REQUEST_HEADER,
    RESPONSE_HEADER,
    build_parser,
    recv_exact,
)


class TCPMessageServerTests(unittest.TestCase):

    def setUp(self):
        self.server = MessageServer(
            ("127.0.0.1", 0),
            DEFAULT_MAX_PAYLOAD_BYTES,
        )

        self.server_thread = threading.Thread(
            target=self.server.serve_forever,
            daemon=True,
        )
        self.server_thread.start()

        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)

    def test_recv_exact_reads_fragmented_data(self):
        receiver, sender = socket.socketpair()

        try:
            expected = b"fragmented-message"

            def send_fragments():
                sender.sendall(b"frag")
                sender.sendall(b"mented-")
                sender.sendall(b"message")

            thread = threading.Thread(target=send_fragments)
            thread.start()

            actual = recv_exact(receiver, len(expected))

            thread.join(timeout=1)

            self.assertEqual(actual, expected)
        finally:
            receiver.close()
            sender.close()

    def test_recv_exact_returns_none_on_clean_close(self):
        receiver, sender = socket.socketpair()

        try:
            sender.close()

            self.assertIsNone(recv_exact(receiver, 8))
        finally:
            receiver.close()

    def test_recv_exact_rejects_partial_frame(self):
        receiver, sender = socket.socketpair()

        try:
            sender.sendall(b"abc")
            sender.close()

            with self.assertRaises(ConnectionError):
                recv_exact(receiver, 8)
        finally:
            receiver.close()

    def test_server_echoes_framed_message(self):
        payload = b"test-message-payload"
        sequence = 7
        client_send_ns = 123456789

        with socket.create_connection(
            (self.host, self.port),
            timeout=2,
        ) as client:
            client.sendall(
                REQUEST_HEADER.pack(
                    len(payload),
                    sequence,
                    client_send_ns,
                ) + payload
            )

            raw_header = recv_exact(
                client,
                RESPONSE_HEADER.size,
            )

            self.assertIsNotNone(raw_header)

            (
                payload_length,
                response_sequence,
                response_send_ns,
                server_receive_ns,
                server_send_ns,
            ) = RESPONSE_HEADER.unpack(raw_header)

            echoed_payload = recv_exact(client, payload_length)

            self.assertEqual(payload_length, len(payload))
            self.assertEqual(response_sequence, sequence)
            self.assertEqual(response_send_ns, client_send_ns)
            self.assertEqual(echoed_payload, payload)
            self.assertGreaterEqual(server_send_ns, server_receive_ns)

    def test_server_handles_multiple_messages_on_one_connection(self):
        messages = [
            (1, b"first"),
            (2, b"second-message"),
            (3, b"third"),
        ]

        with socket.create_connection(
            (self.host, self.port),
            timeout=2,
        ) as client:

            for sequence, payload in messages:
                client.sendall(
                    REQUEST_HEADER.pack(
                        len(payload),
                        sequence,
                        1000 + sequence,
                    ) + payload
                )

            for sequence, expected_payload in messages:
                raw_header = recv_exact(
                    client,
                    RESPONSE_HEADER.size,
                )

                self.assertIsNotNone(raw_header)

                (
                    payload_length,
                    response_sequence,
                    client_send_ns,
                    _,
                    _,
                ) = RESPONSE_HEADER.unpack(raw_header)

                echoed_payload = recv_exact(
                    client,
                    payload_length,
                )

                self.assertEqual(
                    response_sequence,
                    sequence,
                )
                self.assertEqual(client_send_ns, 1000 + sequence)
                self.assertEqual(echoed_payload, expected_payload)

    def test_server_handles_fragmented_request_header_and_payload(self):
        payload = b"split-across-many-writes"
        header = REQUEST_HEADER.pack(
            len(payload),
            42,
            987654321,
        )

        with socket.create_connection(
            (self.host, self.port),
            timeout=2,
        ) as client:

            for byte in header:
                client.sendall(bytes([byte]))

            for offset in range(0, len(payload), 3):
                client.sendall(payload[offset:offset + 3])

            raw_response = recv_exact(
                client,
                RESPONSE_HEADER.size,
            )

            self.assertIsNotNone(raw_response)

            response = RESPONSE_HEADER.unpack(raw_response)
            echoed_payload = recv_exact(client, response[0])

            self.assertEqual(response[1], 42)
            self.assertEqual(response[2], 987654321)
            self.assertEqual(echoed_payload, payload)

    def test_server_rejects_payload_above_configured_limit(self):
        # The server must close the connection without echoing
        # a payload whose declared length exceeds its configured cap.
        self.server.max_payload_bytes = 32

        with socket.create_connection(
            (self.host, self.port),
            timeout=2,
        ) as client:

            client.sendall(
                REQUEST_HEADER.pack(33, 1, 1000)
            )

            self.assertEqual(client.recv(1), b"")

    def test_parser_defaults(self):
        parser = build_parser()
        args = parser.parse_args([])

        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 6003)
        self.assertEqual(
            args.max_payload_bytes,
            DEFAULT_MAX_PAYLOAD_BYTES,
        )


if __name__ == "__main__":
    unittest.main()
