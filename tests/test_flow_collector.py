
import csv
import json
import tempfile
import unittest
from pathlib import Path

from scapy.all import Ether, IP, IPv6, TCP, UDP, Raw

from traffic.flow_collector import (
    FEATURE_FIELDS,
    METADATA_FIELDS,
    PACKET_EVENT_FIELDS,
    FlowCollector,
    ManifestEntry,
    load_device_addresses,
    load_manifest,
    write_csv,
    write_packet_events_csv,
)


LAPTOP_IPV4 = "10.10.0.17"
LAPTOP_IPV6 = "fd10:10::17"
SERVER_IPV4 = "10.30.0.2"
SERVER_IPV6 = "fd10:30::2"


def make_collector(
    idle_timeout_s=5.0,
    collect_packet_events=False,
):
    return FlowCollector(
        device_addresses={
            "laptop": {LAPTOP_IPV4, LAPTOP_IPV6},
        },
        manifest=[
            ManifestEntry(
                device_id="laptop",
                protocol="udp",
                server_port=43127,
                label="interactive",
                generator_config_id="laptop-mixed-v1",
            ),
            ManifestEntry(
                device_id="laptop",
                protocol="tcp",
                server_port=51842,
                label="bulk",
                generator_config_id="laptop-mixed-v1",
            ),
        ],
        idle_timeout_s=idle_timeout_s,
        collect_packet_events=collect_packet_events,
    )


def make_udp_packet(
    src=LAPTOP_IPV4,
    dst=SERVER_IPV4,
    sport=53000,
    dport=43127,
    payload=b"test",
):
    return (
        IP(src=src, dst=dst)
        / UDP(sport=sport, dport=dport)
        / Raw(load=payload)
    )


class FlowCollectorTests(unittest.TestCase):

    def test_bidirectional_udp_packets_form_one_flow(self):
        collector = make_collector()

        outbound = (
            IP(src=LAPTOP_IPV4, dst=SERVER_IPV4)
            / UDP(sport=53000, dport=43127)
            / Raw(load=b"a" * 20)
        )
        inbound = (
            IP(src=SERVER_IPV4, dst=LAPTOP_IPV4)
            / UDP(sport=43127, dport=53000)
            / Raw(load=b"b" * 40)
        )

        collector.process_packet(outbound, "r-laptop", 1.0)
        collector.process_packet(inbound, "r-laptop", 1.5)

        records = collector.flush()

        self.assertEqual(len(records), 1)

        record = records[0]
        self.assertEqual(record["device_id"], "laptop")
        self.assertEqual(record["label"], "interactive")
        self.assertEqual(record["protocol"], "udp")
        self.assertEqual(record["generator_config_id"], "laptop-mixed-v1")

        self.assertEqual(record["duration_s"], 0.5)
        self.assertAlmostEqual(record["inter_arrival_mean"], 0.5)
        self.assertEqual(record["inter_arrival_std"], 0.0)
        self.assertAlmostEqual(record["direction_ratio"], 0.5)

        expected_sizes = [len(outbound[IP]), len(inbound[IP])]
        self.assertAlmostEqual(
            record["packet_size_mean"],
            sum(expected_sizes) / 2,
        )

    def test_laptop_can_have_multiple_classes_simultaneously(self):
        collector = make_collector()

        interactive = (
            IP(src=LAPTOP_IPV4, dst=SERVER_IPV4)
            / UDP(sport=53000, dport=43127)
            / Raw(load=b"voice" * 10)
        )
        bulk = (
            IP(src=LAPTOP_IPV4, dst=SERVER_IPV4)
            / TCP(sport=53001, dport=51842)
            / Raw(load=b"download" * 100)
        )

        collector.process_packet(interactive, "r-laptop", 1.0)
        collector.process_packet(bulk, "r-laptop", 1.1)

        records = collector.flush()

        self.assertEqual(len(records), 2)

        labels = {
            record["protocol"]: record["label"]
            for record in records
        }

        self.assertEqual(labels["udp"], "interactive")
        self.assertEqual(labels["tcp"], "bulk")

    def test_ipv6_flow_is_collected(self):
        collector = make_collector()

        packet = (
            IPv6(src=LAPTOP_IPV6, dst=SERVER_IPV6)
            / UDP(sport=53000, dport=43127)
            / Raw(load=b"ipv6-test")
        )

        collector.process_packet(packet, "r-laptop", 2.0)

        records = collector.flush()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["protocol"], "udp")
        self.assertEqual(records[0]["label"], "interactive")
        self.assertGreater(records[0]["packet_size_mean"], 40)

    def test_idle_timeout_splits_reused_five_tuple(self):
        collector = make_collector(idle_timeout_s=5.0)

        packet = make_udp_packet()

        collector.process_packet(packet, "r-laptop", 1.0)
        collector.process_packet(packet, "r-laptop", 2.0)

        # Eight seconds after the previous packet: new flow.
        collector.process_packet(packet, "r-laptop", 10.0)

        records = collector.flush()

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["duration_s"], 1.0)
        self.assertEqual(records[1]["duration_s"], 0.0)
        self.assertNotEqual(
            records[0]["flow_id"],
            records[1]["flow_id"],
        )

    def test_expire_exports_idle_flows(self):
        collector = make_collector(idle_timeout_s=5.0)

        packet = make_udp_packet()

        collector.process_packet(packet, "r-laptop", 10.0)
        collector.expire(now=16.0)

        self.assertEqual(len(collector.flows), 0)
        self.assertEqual(len(collector.completed), 1)

        records = collector.flush()
        self.assertEqual(len(records), 1)

    def test_unmatched_packets_are_not_given_guessed_labels(self):
        collector = make_collector()

        packet = make_udp_packet(dport=49999, payload=b"unknown")

        collector.process_packet(packet, "r-laptop", 1.0)

        self.assertEqual(collector.flows, {})
        self.assertEqual(collector.flush(), [])

    def test_exported_records_do_not_contain_addresses_or_ports(self):
        collector = make_collector()

        packet = make_udp_packet()

        collector.process_packet(packet, "r-laptop", 1.0)
        record = collector.flush()[0]

        expected_fields = set(METADATA_FIELDS + FEATURE_FIELDS)

        self.assertEqual(set(record), expected_fields)

        forbidden = {
            "src_ip",
            "dst_ip",
            "src_port",
            "dst_port",
            "server_port",
            "source_address",
            "destination_address",
        }

        self.assertTrue(forbidden.isdisjoint(record))

    def test_csv_contains_only_declared_metadata_and_features(self):
        collector = make_collector()

        packet = make_udp_packet()

        collector.process_packet(packet, "r-laptop", 1.0)
        records = collector.flush()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "flows.csv"
            write_csv(path, records)

            with path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                rows = list(reader)
                fieldnames = reader.fieldnames

            self.assertEqual(len(rows), 1)
            self.assertEqual(
                set(fieldnames),
                set(METADATA_FIELDS + FEATURE_FIELDS),
            )
            self.assertEqual(rows[0]["label"], "interactive")

    def test_topology_addresses_load_for_all_devices(self):
        topology = (
            Path(__file__).resolve().parents[1]
            / "testbed"
            / "topology.env"
        )

        addresses = load_device_addresses(topology)

        self.assertEqual(len(addresses), 7)
        self.assertIn(LAPTOP_IPV4, addresses["laptop"])
        self.assertIn(LAPTOP_IPV6, addresses["laptop"])

    def test_manifest_loader_supports_per_flow_labels(self):
        manifest_data = {
            "generator_config_id": "laptop-mixed-v1",
            "flows": [
                {
                    "device_id": "laptop",
                    "protocol": "udp",
                    "server_port": 43127,
                    "label": "interactive",
                },
                {
                    "device_id": "laptop",
                    "protocol": "tcp",
                    "server_port": 51842,
                    "label": "bulk",
                },
            ],
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(manifest_data))

            entries = load_manifest(path)

        self.assertEqual(len(entries), 2)
        self.assertEqual(
            {entry.label for entry in entries},
            {"interactive", "bulk"},
        )

    def test_bulk_thresholds_filter_control_connection_without_affecting_short_flows(self):
        collector = FlowCollector(
            device_addresses={
                "bulk": {"10.10.0.16"},
                "game": {"10.10.0.12"},
                "tv1": {"10.10.0.13"},
            },
            manifest=[
                ManifestEntry(
                    device_id="bulk",
                    protocol="tcp",
                    server_port=51842,
                    label="bulk",
                    generator_config_id="bulk-v1",
                    min_packets=20,
                    min_bytes=10_000,
                ),
                ManifestEntry(
                    device_id="game",
                    protocol="udp",
                    server_port=44111,
                    label="gaming",
                    generator_config_id="game-v1",
                ),
                ManifestEntry(
                    device_id="tv1",
                    protocol="tcp",
                    server_port=48080,
                    label="streaming",
                    generator_config_id="stream-v1",
                ),
            ],
        )

        # Simulated iperf3 control connection.
        for index in range(12):
            ctrl = (
                IP(src="10.10.0.16", dst=SERVER_IPV4)
                / TCP(sport=41000, dport=51842)
                / Raw(load=b"ctrl" * 10)
            )
            collector.process_packet(
                ctrl,
                "r-bulk",
                1.0 + index * 0.01,
            )

        # Simulated iperf3 data stream.
        for index in range(25):
            data = (
                IP(src=SERVER_IPV4, dst="10.10.0.16")
                / TCP(sport=51842, dport=41001)
                / Raw(load=b"x" * 1000)
            )
            collector.process_packet(
                data,
                "r-bulk",
                1.0 + index * 0.01,
            )

        # Short legitimate gaming flow.
        for index in range(3):
            game_pkt = (
                IP(src="10.10.0.12", dst=SERVER_IPV4)
                / UDP(sport=42000, dport=44111)
                / Raw(load=b"g" * 32)
            )
            collector.process_packet(
                game_pkt,
                "r-game",
                2.0 + index * 0.02,
            )

        # Short legitimate streaming flow.
        for index in range(5):
            stream_pkt = (
                IP(src=SERVER_IPV4, dst="10.10.0.13")
                / TCP(sport=48080, dport=43000)
                / Raw(load=b"s" * 500)
            )
            collector.process_packet(
                stream_pkt,
                "r-tv1",
                3.0 + index * 0.01,
            )

        records = collector.flush()
        labels = [record["label"] for record in records]

        self.assertEqual(
            sorted(labels),
            ["bulk", "gaming", "streaming"],
        )

        stats = collector.stats()
        self.assertEqual(stats["exported_flows"], 3)
        self.assertEqual(stats["filtered_flows"], 1)
        self.assertEqual(stats["filtered_by_label"], {"bulk": 1})

    def test_manifest_loader_parses_and_validates_per_entry_thresholds(self):
        manifest_data = {
            "generator_config_id": "cfg-1",
            "flows": [
                {
                    "device_id": "laptop",
                    "protocol": "udp",
                    "server_port": 43127,
                    "label": "interactive",
                },
                {
                    "device_id": "bulk",
                    "protocol": "tcp",
                    "server_port": 51842,
                    "label": "bulk",
                    "min_packets": 30,
                    "min_bytes": 32768,
                },
            ],
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(manifest_data))
            entries = load_manifest(path)

        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].min_packets, 1)
        self.assertEqual(entries[0].min_bytes, 1)
        self.assertEqual(entries[1].min_packets, 30)
        self.assertEqual(entries[1].min_bytes, 32768)

        bad_manifest = {
            "generator_config_id": "cfg-1",
            "flows": [
                {
                    "device_id": "bulk",
                    "protocol": "tcp",
                    "server_port": 51842,
                    "label": "bulk",
                    "min_packets": True,
                },
            ],
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text(json.dumps(bad_manifest))

            with self.assertRaises(ValueError):
                load_manifest(path)

    def test_collector_stats_track_unmatched_and_invalid_packets(self):
        collector = make_collector()

        unmatched = make_udp_packet(dport=49999, payload=b"unknown")
        non_device = (
            IP(src="10.10.0.99", dst=SERVER_IPV4)
            / UDP(sport=53000, dport=43127)
            / Raw(load=b"other")
        )
        valid = make_udp_packet(payload=b"ok")

        collector.process_packet(unmatched, "r-laptop", 1.0)
        collector.process_packet(non_device, "r-laptop", 1.1)
        collector.process_packet(valid, "r-unknown", 1.2)
        collector.process_packet(b"not-a-packet", "r-laptop", 1.3)
        collector.process_packet(valid, "r-laptop", 1.4)
        collector.flush()

        stats = collector.stats()

        self.assertEqual(stats["exported_flows"], 1)
        self.assertEqual(stats["unmatched_packets"], 1)
        self.assertEqual(
            stats["unmatched_endpoints"],
            {"laptop:udp:49999": 1},
        )
        self.assertEqual(stats["non_device_packets"], 1)
        self.assertEqual(stats["ignored_interface_packets"], 1)
        self.assertEqual(stats["invalid_packets"], 1)

    def test_raw_ethernet_capture_matches_full_wire_packet_sizes(self):
        collector = make_collector()

        udp_frame = bytes(
            Ether()
            / IP(src=LAPTOP_IPV4, dst=SERVER_IPV4)
            / UDP(sport=53000, dport=43127)
            / Raw(load=b"u" * 200)
        )[:128]

        tcp_v6_frame = bytes(
            Ether()
            / IPv6(src=SERVER_IPV6, dst=LAPTOP_IPV6)
            / TCP(sport=51842, dport=54000)
            / Raw(load=b"t" * 1000)
        )[:128]

        collector.process_raw_ethernet(
            udp_frame,
            "r-laptop",
            1.0,
        )
        collector.process_raw_ethernet(
            tcp_v6_frame,
            "r-laptop",
            1.2,
        )

        records = collector.flush()
        by_proto = {rec["protocol"]: rec for rec in records}

        self.assertEqual(set(by_proto), {"udp", "tcp"})

        # 20 IPv4 + 8 UDP + 200 payload = 228 bytes.
        self.assertEqual(
            by_proto["udp"]["packet_size_mean"],
            228.0,
        )

        # 40 IPv6 + 20 TCP + 1000 payload = 1060 bytes.
        self.assertEqual(
            by_proto["tcp"]["packet_size_mean"],
            1060.0,
        )

    # ------------------------------------------------------------------
    # Packet-event collection tests
    # ------------------------------------------------------------------

    def test_packet_events_are_disabled_by_default(self):
        collector = make_collector()

        packet = make_udp_packet()
        collector.process_packet(packet, "r-laptop", 1.0)

        records, events = collector.flush_with_events()

        self.assertEqual(len(records), 1)
        self.assertEqual(events, [])

    def test_packet_events_capture_outbound_and_inbound_directions(self):
        collector = make_collector(collect_packet_events=True)

        outbound = make_udp_packet(payload=b"outbound")
        inbound = make_udp_packet(
            src=SERVER_IPV4,
            dst=LAPTOP_IPV4,
            sport=43127,
            dport=53000,
            payload=b"inbound",
        )

        collector.process_packet(outbound, "r-laptop", 1.25)
        collector.process_packet(inbound, "r-laptop", 1.75)

        records, events = collector.flush_with_events()

        self.assertEqual(len(records), 1)
        self.assertEqual(len(events), 2)

        flow_id = records[0]["flow_id"]

        self.assertEqual(
            {event["flow_id"] for event in events},
            {flow_id},
        )
        self.assertEqual(
            [event["direction"] for event in events],
            ["outbound", "inbound"],
        )
        self.assertEqual(
            [event["timestamp_ns"] for event in events],
            [1_250_000_000, 1_750_000_000],
        )
        self.assertEqual(
            [event["packet_size"] for event in events],
            [len(outbound[IP]), len(inbound[IP])],
        )

    def test_packet_event_records_contain_only_declared_fields(self):
        collector = make_collector(collect_packet_events=True)

        collector.process_packet(
            make_udp_packet(),
            "r-laptop",
            1.0,
        )

        _records, events = collector.flush_with_events()

        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), set(PACKET_EVENT_FIELDS))

        forbidden = {
            "src_ip",
            "dst_ip",
            "src_port",
            "dst_port",
            "server_port",
            "src_mac",
            "dst_mac",
            "payload",
            "raw_packet",
        }

        self.assertTrue(forbidden.isdisjoint(events[0]))

    def test_packet_event_csv_contains_only_declared_fields(self):
        collector = make_collector(collect_packet_events=True)

        collector.process_packet(
            make_udp_packet(payload=b"event-test"),
            "r-laptop",
            1.0,
        )

        _records, events = collector.flush_with_events()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packet_events.csv"
            write_packet_events_csv(path, events)

            with path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                rows = list(reader)
                fieldnames = reader.fieldnames

        self.assertEqual(len(rows), 1)
        self.assertEqual(set(fieldnames), set(PACKET_EVENT_FIELDS))
        self.assertEqual(rows[0]["direction"], "outbound")
        self.assertEqual(rows[0]["timestamp_ns"], "1000000000")

    def test_filtered_flow_does_not_export_packet_events(self):
        collector = FlowCollector(
            device_addresses={
                "bulk": {"10.10.0.16"},
            },
            manifest=[
                ManifestEntry(
                    device_id="bulk",
                    protocol="tcp",
                    server_port=51842,
                    label="bulk",
                    generator_config_id="bulk-v1",
                    min_packets=20,
                    min_bytes=10_000,
                ),
            ],
            collect_packet_events=True,
        )

        # This flow has too few packets and too few bytes.
        for index in range(3):
            packet = (
                IP(src="10.10.0.16", dst=SERVER_IPV4)
                / TCP(sport=41000, dport=51842)
                / Raw(load=b"small")
            )
            collector.process_packet(
                packet,
                "r-bulk",
                1.0 + index * 0.1,
            )

        records, events = collector.flush_with_events()

        self.assertEqual(records, [])
        self.assertEqual(events, [])
        self.assertEqual(collector.stats()["filtered_flows"], 1)

    def test_packet_events_follow_idle_timeout_flow_splitting(self):
        collector = make_collector(
            idle_timeout_s=5.0,
            collect_packet_events=True,
        )

        packet = make_udp_packet()

        collector.process_packet(packet, "r-laptop", 1.0)
        collector.process_packet(packet, "r-laptop", 2.0)
        collector.process_packet(packet, "r-laptop", 10.0)

        records, events = collector.flush_with_events()

        self.assertEqual(len(records), 2)
        self.assertEqual(len(events), 3)

        first_flow_id = records[0]["flow_id"]
        second_flow_id = records[1]["flow_id"]

        first_events = [
            event for event in events
            if event["flow_id"] == first_flow_id
        ]
        second_events = [
            event for event in events
            if event["flow_id"] == second_flow_id
        ]

        self.assertEqual(len(first_events), 2)
        self.assertEqual(len(second_events), 1)

    def test_expire_preserves_packet_events_until_flush(self):
        collector = make_collector(
            idle_timeout_s=5.0,
            collect_packet_events=True,
        )

        collector.process_packet(
            make_udp_packet(),
            "r-laptop",
            10.0,
        )
        collector.expire(now=16.0)

        self.assertEqual(len(collector.completed), 1)
        self.assertEqual(len(collector.completed_events), 1)

        records, events = collector.flush_with_events()

        self.assertEqual(len(records), 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["flow_id"],
            records[0]["flow_id"],
        )

    def test_flush_preserves_original_flow_only_api(self):
        collector = make_collector(collect_packet_events=True)

        collector.process_packet(
            make_udp_packet(),
            "r-laptop",
            1.0,
        )

        records = collector.flush()

        self.assertEqual(len(records), 1)
        self.assertEqual(set(records[0]), set(METADATA_FIELDS + FEATURE_FIELDS))

        # flush() intentionally consumes pending events to preserve its
        # original flow-only API.
        records_again, events_again = collector.flush_with_events()

        self.assertEqual(records_again, [])
        self.assertEqual(events_again, [])

    def test_flush_with_events_clears_buffers_after_returning_results(self):
        collector = make_collector(collect_packet_events=True)

        collector.process_packet(
            make_udp_packet(),
            "r-laptop",
            1.0,
        )

        records, events = collector.flush_with_events()

        self.assertEqual(len(records), 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(collector.completed, [])
        self.assertEqual(collector.completed_events, [])
        self.assertEqual(collector.flows, {})

        records_again, events_again = collector.flush_with_events()

        self.assertEqual(records_again, [])
        self.assertEqual(events_again, [])


if __name__ == "__main__":
    unittest.main()
