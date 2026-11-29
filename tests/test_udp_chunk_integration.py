
"""End-to-end tests for UDP streaming and bulk workloads."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def allocate_udp_ports(count: int) -> list[int]:
    """Reserve distinct ephemeral UDP ports, then release them."""
    sockets = []

    try:
        ports = []

        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sockets.append(sock)
            ports.append(sock.getsockname()[1])

        return ports
    finally:
        for sock in sockets:
            sock.close()


def udp_port_is_bound(port: int) -> bool:
    """Check whether another process has bound this loopback UDP port."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    try:
        probe.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        probe.close()


class UdpChunkIntegrationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.streaming_port, cls.bulk_port = allocate_udp_ports(2)

        cls.server = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "traffic" / "udp_chunk_server.py"),
                "--host", "127.0.0.1",
                "--streaming-ports", str(cls.streaming_port),
                "--bulk-ports", str(cls.bulk_port),
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        ports = [cls.streaming_port, cls.bulk_port]
        deadline = time.monotonic() + 5

        while time.monotonic() < deadline:
            if cls.server.poll() is not None:
                stderr = cls.server.stderr.read()
                cls.stop_server()
                raise RuntimeError(
                    "UDP server exited during startup: " + stderr
                )

            if all(udp_port_is_bound(port) for port in ports):
                return

            time.sleep(0.05)

        cls.stop_server()
        raise RuntimeError(
            "UDP server did not bind both ports within five seconds"
        )

    @classmethod
    def stop_server(cls):
        server = getattr(cls, "server", None)

        if server is None:
            return

        if server.poll() is None:
            server.terminate()

            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=3)

        if server.stderr:
            server.stderr.close()

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()

    def run_client(self, script_name: str, arguments: list[str]) -> str:
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "traffic" / script_name),
                *arguments,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=8,
        )

        self.assertEqual(
            result.returncode,
            0,
            msg=(
                f"{script_name} failed.\n"
                f"stdout:\n{result.stdout}\n"
                f"stderr:\n{result.stderr}"
            ),
        )

        return result.stdout

    def test_streaming_client_receives_server_chunks(self):
        output = self.run_client(
            "udp_streaming_client.py",
            [
                "--server", "127.0.0.1",
                "--port", str(self.streaming_port),
                "--chunk-bytes", "4096",
                "--chunk-interval-s", "0.05",
                "--datagram-payload-bytes", "1200",
                "--duration", "0.4",
                "--seed", "17",
            ],
        )

        match = re.search(
            r"datagrams=(\d+).*invalid=(\d+)",
            output,
        )

        self.assertIsNotNone(match, msg=output)

        datagrams = int(match.group(1))
        invalid = int(match.group(2))

        self.assertGreater(datagrams, 0, msg=output)
        self.assertEqual(invalid, 0, msg=output)

    def test_bulk_client_sends_to_server(self):
        output = self.run_client(
            "udp_bulk_client.py",
            [
                "--server", "127.0.0.1",
                "--port", str(self.bulk_port),
                "--rate-mbps", "1",
                "--datagram-payload-bytes", "1200",
                "--duration", "0.4",
                "--seed", "23",
            ],
        )

        match = re.search(
            r"datagrams=(\d+).*errors=(\d+)",
            output,
        )

        self.assertIsNotNone(match, msg=output)

        datagrams = int(match.group(1))
        errors = int(match.group(2))

        self.assertGreater(datagrams, 0, msg=output)
        self.assertEqual(errors, 0, msg=output)

    def test_server_remains_running_after_both_workloads(self):
        self.assertIsNone(
            self.server.poll(),
            "UDP server unexpectedly exited",
        )


if __name__ == "__main__":
    unittest.main()
