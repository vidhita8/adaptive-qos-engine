
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from experiments.datasets.collect import (
    DEFAULT_PLAN,
    EXPECTED_COLUMNS,
    allocate_ports,
    build_manifest_dict,
    load_plan,
    main,
    merge_and_verify,
    stream_protocol,
    write_manifests,
)
from experiments.datasets.schema import RESERVED_STATIC_PORTS, DatasetPlan
from traffic.flow_collector import PACKET_EVENT_FIELDS, load_manifest


def make_transport_test_plan() -> DatasetPlan:
    """Create a plan exercising every supported workload and transport."""
    return DatasetPlan.model_validate({
        "name": "transport-test-plan",
        "configs": [
            {
                "config_id": "cfg-transport-test",
                "seed": 9001,
                "modem_rate": "100mbit",
                "capture_duration_s": 12,
                "streams": [
                    {
                        "id": "interactive-udp",
                        "device_id": "call",
                        "label": "interactive",
                        "kind": "udp_dataset",
                        "rate": 30,
                        "duration_s": 5,
                    },
                    {
                        "id": "interactive-tcp",
                        "device_id": "call",
                        "label": "interactive",
                        "kind": "tcp_messages",
                        "rate": 20,
                        "duration_s": 5,
                    },
                    {
                        "id": "gaming-udp",
                        "device_id": "game",
                        "label": "gaming",
                        "kind": "udp_dataset",
                        "rate": 40,
                        "duration_s": 5,
                    },
                    {
                        "id": "gaming-tcp",
                        "device_id": "game",
                        "label": "gaming",
                        "kind": "tcp_messages",
                        "rate": 25,
                        "duration_s": 5,
                    },
                    {
                        "id": "streaming-tcp",
                        "device_id": "tv1",
                        "label": "streaming",
                        "kind": "http_chunks",
                        "duration_s": 5,
                        "min_chunk_bytes": 1000,
                        "max_chunk_bytes": 2000,
                        "min_interval_s": 0.2,
                        "max_interval_s": 0.4,
                    },
                    {
                        "id": "streaming-udp",
                        "device_id": "tv1",
                        "label": "streaming",
                        "kind": "udp_chunks",
                        "duration_s": 5,
                        "chunk_bytes": 10000,
                        "chunk_interval_s": 1.0,
                    },
                    {
                        "id": "bulk-tcp",
                        "device_id": "bulk",
                        "label": "bulk",
                        "kind": "iperf3_tcp",
                        "direction": "upload",
                        "streams": 1,
                    },
                    {
                        "id": "bulk-udp",
                        "device_id": "bulk",
                        "label": "bulk",
                        "kind": "udp_chunks",
                        "duration_s": 5,
                        "rate_mbps": 5.0,
                    },
                ],
            }
        ],
    })


def write_flow_csv(
    path: Path,
    config_id: str,
    flow_id: str = "flow-00000001",
    label: str = "interactive",
) -> None:
    """Write one synthetic flow row."""
    row = {
        "flow_id": flow_id,
        "device_id": "laptop",
        "generator_config_id": config_id,
        "label": label,
        "protocol": "udp" if label in ("interactive", "gaming") else "tcp",
        "packet_size_mean": "160.0",
        "packet_size_std": "10.0",
        "inter_arrival_mean": "0.02",
        "inter_arrival_std": "0.005",
        "duration_s": "2.0",
        "bytes_per_second": "8000.0",
        "packets_per_second": "50.0",
        "direction_ratio": "0.5",
    }

    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPECTED_COLUMNS)
        writer.writeheader()
        writer.writerow(row)


def write_packet_events_csv(
    path: Path,
    flow_id: str = "flow-00000001",
) -> None:
    """Write synthetic packet events for one local flow ID."""
    rows = [
        {
            "flow_id": flow_id,
            "timestamp_ns": "1000000000",
            "direction": "outbound",
            "packet_size": "160",
        },
        {
            "flow_id": flow_id,
            "timestamp_ns": "1020000000",
            "direction": "inbound",
            "packet_size": "180",
        },
    ]

    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=PACKET_EVENT_FIELDS,
        )
        writer.writeheader()
        writer.writerows(rows)


class DatasetCollectionTests(unittest.TestCase):

    def test_default_plan_loads_and_covers_all_classes_and_devices(self):
        plan = load_plan(DEFAULT_PLAN)
        self.assertGreaterEqual(len(plan.configs), 4)

        labels = {
            stream.label
            for cfg in plan.configs
            for stream in cfg.streams
        }
        devices = {
            stream.device_id
            for cfg in plan.configs
            for stream in cfg.streams
        }
        laptop_labels = {
            stream.label
            for cfg in plan.configs
            for stream in cfg.streams
            if stream.device_id == "laptop"
        }

        self.assertEqual(
            labels,
            {"interactive", "gaming", "streaming", "bulk"},
        )
        self.assertEqual(
            devices,
            {"call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"},
        )
        self.assertEqual(
            laptop_labels,
            {"interactive", "gaming", "streaming", "bulk"},
        )

    def test_duplicate_seeds_are_rejected(self):
        payload = {
            "name": "bad-plan",
            "configs": [
                {
                    "config_id": "c1",
                    "seed": 42,
                    "capture_duration_s": 10,
                    "streams": [
                        {
                            "id": "s1",
                            "device_id": "call",
                            "label": "interactive",
                            "kind": "udp_dataset",
                            "rate": 20,
                            "duration_s": 2,
                        }
                    ],
                },
                {
                    "config_id": "c2",
                    "seed": 42,
                    "capture_duration_s": 10,
                    "streams": [
                        {
                            "id": "s2",
                            "device_id": "call",
                            "label": "interactive",
                            "kind": "udp_dataset",
                            "rate": 20,
                            "duration_s": 2,
                        }
                    ],
                },
            ],
        }

        with self.assertRaises(ValidationError):
            DatasetPlan.model_validate(payload)

    def test_port_allocation_is_deterministic_unique_and_avoids_static_ports(self):
        plan = load_plan(DEFAULT_PLAN)
        cfg = plan.configs[0]

        ports_a = allocate_ports(plan, cfg)
        ports_b = allocate_ports(plan, cfg)

        self.assertEqual(ports_a, ports_b)
        self.assertEqual(len(set(ports_a.values())), len(cfg.streams))
        self.assertTrue(RESERVED_STATIC_PORTS.isdisjoint(ports_a.values()))

    def test_generated_manifests_load_cleanly_in_flow_collector(self):
        plan = load_plan(DEFAULT_PLAN)

        with tempfile.TemporaryDirectory() as directory:
            written = write_manifests(plan, Path(directory))
            self.assertEqual(len(written), len(plan.configs))

            for cfg in plan.configs:
                entries = load_manifest(written[cfg.config_id])
                self.assertEqual(len(entries), len(cfg.streams))

                for entry in entries:
                    if entry.label == "bulk":
                        self.assertGreater(entry.min_packets, 1)
                        self.assertGreater(entry.min_bytes, 1)
                    else:
                        self.assertEqual(entry.min_packets, 1)

    def test_all_workload_kinds_map_to_the_correct_protocol(self):
        plan = make_transport_test_plan()
        config = plan.configs[0]

        expected = {
            "interactive-udp": "udp",
            "interactive-tcp": "tcp",
            "gaming-udp": "udp",
            "gaming-tcp": "tcp",
            "streaming-tcp": "tcp",
            "streaming-udp": "udp",
            "bulk-tcp": "tcp",
            "bulk-udp": "udp",
        }

        actual = {
            stream.id: stream_protocol(stream)
            for stream in config.streams
        }

        self.assertEqual(actual, expected)

    def test_transport_manifest_contains_correct_protocols_and_thresholds(self):
        plan = make_transport_test_plan()
        config = plan.configs[0]
        ports = allocate_ports(plan, config)

        manifest = build_manifest_dict(config, ports)

        actual = {
            item["stream_id"]: item
            for item in manifest["flows"]
        }

        expected_protocols = {
            "interactive-udp": "udp",
            "interactive-tcp": "tcp",
            "gaming-udp": "udp",
            "gaming-tcp": "tcp",
            "streaming-tcp": "tcp",
            "streaming-udp": "udp",
            "bulk-tcp": "tcp",
            "bulk-udp": "udp",
        }

        for stream_id, expected_protocol in expected_protocols.items():
            with self.subTest(stream_id=stream_id):
                self.assertEqual(
                    actual[stream_id]["protocol"],
                    expected_protocol,
                )

        thresholded_streams = {
            "interactive-tcp",
            "gaming-tcp",
            "streaming-udp",
            "bulk-tcp",
            "bulk-udp",
        }

        for stream_id, item in actual.items():
            with self.subTest(thresholds=stream_id):
                if stream_id in thresholded_streams:
                    self.assertGreater(item["min_packets"], 1)
                    self.assertGreater(item["min_bytes"], 1)
                else:
                    self.assertNotIn("min_packets", item)
                    self.assertNotIn("min_bytes", item)

    def test_transport_manifests_load_cleanly_in_flow_collector(self):
        plan = make_transport_test_plan()
        config = plan.configs[0]
        ports = allocate_ports(plan, config)

        with tempfile.TemporaryDirectory() as directory:
            written = write_manifests(plan, Path(directory))
            entries = load_manifest(written[config.config_id])

            self.assertEqual(len(entries), 8)

            json_manifest = build_manifest_dict(config, ports)

            stream_ids_by_key = {
                (
                    item["device_id"],
                    item["protocol"],
                    item["server_port"],
                ): item["stream_id"]
                for item in json_manifest["flows"]
            }

            entries_by_key = {
                (
                    entry.device_id,
                    entry.protocol,
                    entry.server_port,
                ): entry
                for entry in entries
            }

            self.assertEqual(
                set(entries_by_key),
                set(stream_ids_by_key),
            )

            thresholded_streams = {
                "interactive-tcp",
                "gaming-tcp",
                "streaming-udp",
                "bulk-tcp",
                "bulk-udp",
            }

            for key, entry in entries_by_key.items():
                stream_id = stream_ids_by_key[key]

                with self.subTest(stream=stream_id):
                    self.assertEqual(
                        entry.generator_config_id,
                        config.config_id,
                    )

                    if stream_id in thresholded_streams:
                        self.assertGreater(entry.min_packets, 1)
                        self.assertGreater(entry.min_bytes, 1)
                    else:
                        self.assertEqual(entry.min_packets, 1)
                        self.assertEqual(entry.min_bytes, 1)

    def test_build_manifest_dict_sets_bulk_thresholds(self):
        plan = load_plan(DEFAULT_PLAN)
        cfg = plan.configs[0]

        manifest = build_manifest_dict(cfg, allocate_ports(plan, cfg))
        bulk_entries = [
            flow for flow in manifest["flows"]
            if flow["label"] == "bulk"
        ]

        self.assertTrue(bulk_entries)

        for item in bulk_entries:
            self.assertGreaterEqual(item["min_packets"], 40)
            self.assertGreaterEqual(item["min_bytes"], 32768)

    def test_merge_and_verify_checks_schema_and_thresholds(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            c1 = tmp / "c1.csv"
            c2 = tmp / "c2.csv"
            merged = tmp / "merged.csv"

            def write_sample(path: Path, cfg_id: str, labels: list[str]) -> None:
                with path.open("w", newline="") as handle:
                    writer = csv.DictWriter(
                        handle,
                        fieldnames=EXPECTED_COLUMNS,
                    )
                    writer.writeheader()

                    for idx, label in enumerate(labels):
                        writer.writerow({
                            "flow_id": f"flow-{idx:08d}",
                            "device_id": "laptop",
                            "generator_config_id": cfg_id,
                            "label": label,
                            "protocol": (
                                "udp"
                                if label in ("interactive", "gaming")
                                else "tcp"
                            ),
                            "packet_size_mean": "160.0",
                            "packet_size_std": "10.0",
                            "inter_arrival_mean": "0.02",
                            "inter_arrival_std": "0.005",
                            "duration_s": "2.0",
                            "bytes_per_second": "8000.0",
                            "packets_per_second": "50.0",
                            "direction_ratio": "0.5",
                        })

            write_sample(
                c1,
                "cfg-1",
                ["interactive", "gaming", "streaming", "bulk"],
            )
            write_sample(
                c2,
                "cfg-2",
                ["interactive", "gaming", "streaming", "bulk"],
            )

            summary = merge_and_verify(
                [c1, c2],
                merged,
                min_flows_per_class=2,
            )

            self.assertTrue(summary["meets_threshold"])
            self.assertEqual(summary["total_flows"], 8)
            self.assertEqual(
                summary["class_counts"],
                {
                    "bulk": 2,
                    "gaming": 2,
                    "interactive": 2,
                    "streaming": 2,
                },
            )

            summary_strict = merge_and_verify(
                [c1, c2],
                merged,
                min_flows_per_class=3,
            )

            self.assertFalse(summary_strict["meets_threshold"])

    def test_merge_packet_events_rewrites_flow_ids_consistently(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)

            flow_a = tmp / "config-a-flows.csv"
            flow_b = tmp / "config-b-flows.csv"
            events_a = tmp / "config-a-events.csv"
            events_b = tmp / "config-b-events.csv"

            merged_flows = tmp / "merged-flows.csv"
            merged_events = tmp / "merged-events.csv"

            # Both configurations deliberately use the same local flow ID.
            write_flow_csv(flow_a, "cfg-a")
            write_flow_csv(flow_b, "cfg-b")
            write_packet_events_csv(events_a)
            write_packet_events_csv(events_b)

            summary = merge_and_verify(
                [flow_a, flow_b],
                merged_flows,
                min_flows_per_class=1,
                packet_event_paths=[events_a, events_b],
                merged_packet_events_output=merged_events,
            )

            with merged_flows.open(newline="") as handle:
                flow_rows = list(csv.DictReader(handle))

            with merged_events.open(newline="") as handle:
                event_rows = list(csv.DictReader(handle))

            self.assertEqual(
                [row["flow_id"] for row in flow_rows],
                ["flow-00000001", "flow-00000002"],
            )

            self.assertEqual(
                {row["flow_id"] for row in event_rows},
                {"flow-00000001", "flow-00000002"},
            )

            self.assertEqual(len(event_rows), 4)
            self.assertEqual(summary["total_packet_events"], 4)
            self.assertEqual(
                summary["packet_event_columns"],
                list(PACKET_EVENT_FIELDS),
            )

            events_by_flow = {}
            for event in event_rows:
                events_by_flow.setdefault(event["flow_id"], []).append(event)

            self.assertEqual(
                set(events_by_flow),
                {row["flow_id"] for row in flow_rows},
            )

            for events in events_by_flow.values():
                self.assertEqual(len(events), 2)
                self.assertEqual(
                    {event["direction"] for event in events},
                    {"inbound", "outbound"},
                )

    def test_merge_rejects_packet_events_for_unknown_flow_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)

            flow_csv = tmp / "flows.csv"
            events_csv = tmp / "events.csv"

            write_flow_csv(flow_csv, "cfg-a")
            write_packet_events_csv(
                events_csv,
                flow_id="flow-does-not-exist",
            )

            with self.assertRaisesRegex(
                ValueError,
                "Packet event references unknown flow ID",
            ):
                merge_and_verify(
                    [flow_csv],
                    tmp / "merged.csv",
                    packet_event_paths=[events_csv],
                    merged_packet_events_output=tmp / "merged-events.csv",
                )

    def test_merge_requires_matching_packet_event_file_count(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            flow_csv = tmp / "flows.csv"

            write_flow_csv(flow_csv, "cfg-a")

            with self.assertRaisesRegex(
                ValueError,
                "number of packet-event files must match",
            ):
                merge_and_verify(
                    [flow_csv],
                    tmp / "merged.csv",
                    packet_event_paths=[],
                    merged_packet_events_output=tmp / "merged-events.csv",
                )

    def test_merge_requires_packet_event_output_path(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            flow_csv = tmp / "flows.csv"
            events_csv = tmp / "events.csv"

            write_flow_csv(flow_csv, "cfg-a")
            write_packet_events_csv(events_csv)

            with self.assertRaisesRegex(
                ValueError,
                "merged_packet_events_output is required",
            ):
                merge_and_verify(
                    [flow_csv],
                    tmp / "merged.csv",
                    packet_event_paths=[events_csv],
                )

    def test_run_summary_includes_skipped_configs(self):
        plan = load_plan(DEFAULT_PLAN)

        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run_root = tmp / plan.name
            selected_cfg = plan.configs[0]

            expected_stats = {}

            for cfg in plan.configs[1:]:
                config_dir = run_root / cfg.config_id
                config_dir.mkdir(parents=True)

                csv_path = config_dir / "flows.csv"
                csv_path.write_text(",".join(EXPECTED_COLUMNS) + "\n")

                packet_events_path = config_dir / "packet_events.csv"
                packet_events_path.write_text(
                    ",".join(PACKET_EVENT_FIELDS) + "\n"
                )

                stats = {
                    "exported_flows": 100,
                    "exported_by_label": {"bulk": 100},
                }

                (config_dir / "stats.json").write_text(json.dumps(stats))
                expected_stats[cfg.config_id] = stats

            selected_result = {
                "config_id": selected_cfg.config_id,
                "csv_path": str(
                    run_root / selected_cfg.config_id / "flows.csv"
                ),
                "packet_events_path": str(
                    run_root / selected_cfg.config_id / "packet_events.csv"
                ),
                "stats": {"exported_flows": 50},
            }

            fake_manifests = {
                cfg.config_id: tmp / f"{cfg.config_id}.json"
                for cfg in plan.configs
            }

            fake_summary = {
                "total_flows": 750,
                "meets_threshold": True,
            }

            with (
                patch(
                    "experiments.datasets.collect.load_plan",
                    return_value=plan,
                ),
                patch(
                    "experiments.datasets.collect.write_manifests",
                    return_value=fake_manifests,
                ),
                patch(
                    "experiments.datasets.collect.run_config",
                    return_value=selected_result,
                ) as mocked_run,
                patch(
                    "experiments.datasets.collect.merge_and_verify",
                    return_value=fake_summary,
                ) as mocked_merge,
                patch(
                    "experiments.datasets.collect.DEFAULT_GENERATED_DIR",
                    tmp,
                ),
                patch(
                    "experiments.datasets.collect.DEFAULT_MANIFESTS_DIR",
                    tmp / "manifests",
                ),
                patch(
                    "sys.argv",
                    [
                        "collect.py",
                        "run",
                        "--configs",
                        selected_cfg.config_id,
                    ],
                ),
            ):
                main()

            mocked_run.assert_called_once()
            mocked_merge.assert_called_once()

            merge_kwargs = mocked_merge.call_args.kwargs
            self.assertEqual(
                len(merge_kwargs["packet_event_paths"]),
                len(plan.configs),
            )
            self.assertIsNotNone(
                merge_kwargs["merged_packet_events_output"]
            )

            summary_path = run_root / "dataset_summary.json"
            summary = json.loads(summary_path.read_text())

            self.assertEqual(len(summary["runs"]), len(plan.configs))

            actual_config_ids = {
                item["config_id"] for item in summary["runs"]
            }
            expected_config_ids = {
                cfg.config_id for cfg in plan.configs
            }

            self.assertEqual(actual_config_ids, expected_config_ids)

            for item in summary["runs"]:
                if item["config_id"] in expected_stats:
                    self.assertEqual(
                        item["stats"],
                        expected_stats[item["config_id"]],
                    )
                    self.assertTrue(
                        Path(item["packet_events_path"]).is_file()
                    )

            self.assertIn("merged_packet_events_path", summary)

    def test_run_fails_when_skipped_config_csv_is_missing(self):
        plan = load_plan(DEFAULT_PLAN)

        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run_root = tmp / plan.name

            selected_cfg = plan.configs[0]
            skipped_cfg = plan.configs[1]

            config_dir = run_root / skipped_cfg.config_id
            config_dir.mkdir(parents=True)
            (config_dir / "stats.json").write_text("{}")

            fake_manifests = {
                cfg.config_id: tmp / f"{cfg.config_id}.json"
                for cfg in plan.configs
            }

            with (
                patch(
                    "experiments.datasets.collect.load_plan",
                    return_value=plan,
                ),
                patch(
                    "experiments.datasets.collect.write_manifests",
                    return_value=fake_manifests,
                ),
                patch(
                    "experiments.datasets.collect.run_config",
                    return_value={},
                ),
                patch(
                    "experiments.datasets.collect.DEFAULT_GENERATED_DIR",
                    tmp,
                ),
                patch(
                    "experiments.datasets.collect.DEFAULT_MANIFESTS_DIR",
                    tmp / "manifests",
                ),
                patch(
                    "sys.argv",
                    [
                        "collect.py",
                        "run",
                        "--configs",
                        selected_cfg.config_id,
                    ],
                ),
            ):
                with self.assertRaisesRegex(
                    FileNotFoundError,
                    "Existing outputs required for skipped config",
                ):
                    main()


if __name__ == "__main__":
    unittest.main()
