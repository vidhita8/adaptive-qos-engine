
"""Pydantic schema for reproducible Step 5 dataset generation plans."""

from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, model_validator


DEVICE_IDS = ("call", "game", "tv1", "tv2", "tv3", "bulk", "laptop")
TRAFFIC_LABELS = ("interactive", "gaming", "streaming", "bulk")
RESERVED_STATIC_PORTS = frozenset({5201, 6001, 6002, 8080})
RATE_RE = re.compile(r"^[1-9][0-9]*(bit|kbit|mbit|gbit)$")

MAX_HTTP_CHUNK_BYTES = 16 * 1024 * 1024
MAX_UDP_CHUNK_BYTES = 16 * 1024 * 1024
MAX_UDP_DATAGRAM_BYTES = 1472

# Safety limit for the configured UDP bulk application-payload rate.
# This is independent of modem capacity: oversubscribing a constrained
# modem is useful for controlled congestion experiments.
MAX_UDP_BULK_RATE_MBPS = 100.0


class PortRange(BaseModel):
    min_port: int = Field(default=30000, ge=1024, le=65535)
    max_port: int = Field(default=59999, ge=1024, le=65535)

    @model_validator(mode="after")
    def check_bounds(self) -> "PortRange":
        if self.min_port >= self.max_port:
            raise ValueError("min_port must be less than max_port")
        return self


class UdpDatasetSpec(BaseModel):
    id: str = Field(min_length=1)
    device_id: Literal["call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"]
    label: Literal["interactive", "gaming"]
    kind: Literal["udp_dataset"]
    rate: float = Field(gt=0)
    duration_s: float = Field(gt=0)
    sessions: int = Field(default=1, ge=1)
    rounds: int = Field(default=1, ge=1)
    drain_ms: float = Field(default=150.0, ge=0)
    pattern: Literal["regular", "bursty"] = "regular"
    burst_size: int = Field(default=5, ge=1)
    intra_burst_gap_ms: float = Field(default=2.0, ge=0)
    min_payload_bytes: int = Field(default=160, ge=16, le=1472)
    max_payload_bytes: int = Field(default=160, ge=16, le=1472)
    start_delay_s: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def check_payload_and_burst(self) -> "UdpDatasetSpec":
        if self.min_payload_bytes > self.max_payload_bytes:
            raise ValueError("min_payload_bytes cannot exceed max_payload_bytes")

        if self.pattern == "bursty":
            burst_period = self.burst_size / self.rate
            intra_gap = self.intra_burst_gap_ms / 1000.0

            if (self.burst_size - 1) * intra_gap >= burst_period:
                raise ValueError(
                    f"Stream {self.id}: burst_size and "
                    "intra_burst_gap_ms exceed burst period"
                )

        return self


class TcpMessagesSpec(BaseModel):
    """Persistent TCP message workload for interactive and gaming traffic."""

    id: str = Field(min_length=1)
    device_id: Literal["call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"]
    label: Literal["interactive", "gaming"]
    kind: Literal["tcp_messages"]

    # Application messages generated per second, per session.
    rate: float = Field(gt=0)
    duration_s: float = Field(gt=0)

    # One persistent TCP connection is maintained per session.
    sessions: int = Field(default=1, ge=1)
    rounds: int = Field(default=1, ge=1)
    drain_ms: float = Field(default=150.0, ge=0)

    pattern: Literal["regular", "bursty"] = "regular"
    burst_size: int = Field(default=5, ge=1)
    intra_burst_gap_ms: float = Field(default=2.0, ge=0)

    min_payload_bytes: int = Field(default=64, ge=1, le=65535)
    max_payload_bytes: int = Field(default=256, ge=1, le=65535)

    # Minimum captured flow size before it is accepted by the collector.
    min_packets: int = Field(default=10, ge=1)
    min_bytes: int = Field(default=1024, ge=1)

    start_delay_s: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def check_message_ranges(self) -> "TcpMessagesSpec":
        if self.min_payload_bytes > self.max_payload_bytes:
            raise ValueError(
                "min_payload_bytes cannot exceed max_payload_bytes"
            )

        if self.pattern == "bursty":
            burst_period = self.burst_size / self.rate
            intra_gap = self.intra_burst_gap_ms / 1000.0

            if (self.burst_size - 1) * intra_gap >= burst_period:
                raise ValueError(
                    f"Stream {self.id}: burst_size and "
                    "intra_burst_gap_ms exceed burst period"
                )

        return self


class HttpChunksSpec(BaseModel):
    id: str = Field(min_length=1)
    device_id: Literal["call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"]
    label: Literal["streaming"]
    kind: Literal["http_chunks"]
    duration_s: float = Field(gt=0)
    min_chunk_bytes: int = Field(ge=1, le=MAX_HTTP_CHUNK_BYTES)
    max_chunk_bytes: int = Field(ge=1, le=MAX_HTTP_CHUNK_BYTES)
    min_interval_s: float = Field(gt=0)
    max_interval_s: float = Field(gt=0)
    start_delay_s: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def check_ranges(self) -> "HttpChunksSpec":
        if self.min_chunk_bytes > self.max_chunk_bytes:
            raise ValueError("min_chunk_bytes cannot exceed max_chunk_bytes")

        if self.min_interval_s > self.max_interval_s:
            raise ValueError("min_interval_s cannot exceed max_interval_s")

        return self


class UdpChunksSpec(BaseModel):
    """UDP chunk workload for streaming or sustained bulk transfer."""

    id: str = Field(min_length=1)
    device_id: Literal["call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"]
    label: Literal["streaming", "bulk"]
    kind: Literal["udp_chunks"]

    duration_s: float = Field(gt=0)

    # Logical application chunk size for paced streaming.
    # A logical chunk is transmitted as multiple UDP datagrams.
    chunk_bytes: int | None = Field(
        default=None,
        ge=1,
        le=MAX_UDP_CHUNK_BYTES,
    )
    chunk_interval_s: float | None = Field(default=None, gt=0)

    # Target application-payload rate for continuous bulk transfer.
    # The upper bound prevents accidentally generating excessive traffic.
    rate_mbps: float | None = Field(
        default=None,
        gt=0,
        le=MAX_UDP_BULK_RATE_MBPS,
        allow_inf_nan=False,
    )

    # Keep datagrams below common Ethernet MTU limits.
    datagram_payload_bytes: int = Field(
        default=1200,
        ge=64,
        le=MAX_UDP_DATAGRAM_BYTES,
    )

    min_packets: int = Field(default=40, ge=1)
    min_bytes: int = Field(default=32768, ge=1)

    start_delay_s: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def check_transfer_mode(self) -> "UdpChunksSpec":
        if self.label == "streaming":
            if self.chunk_bytes is None:
                raise ValueError(
                    "UDP streaming requires chunk_bytes"
                )

            if self.chunk_interval_s is None:
                raise ValueError(
                    "UDP streaming requires chunk_interval_s"
                )

            if self.rate_mbps is not None:
                raise ValueError(
                    "UDP streaming must not specify rate_mbps"
                )

        elif self.label == "bulk":
            if self.rate_mbps is None:
                raise ValueError(
                    "UDP bulk requires rate_mbps"
                )

            if self.chunk_bytes is not None:
                raise ValueError(
                    "UDP bulk must not specify chunk_bytes"
                )

            if self.chunk_interval_s is not None:
                raise ValueError(
                    "UDP bulk must not specify chunk_interval_s"
                )

        return self


class Iperf3BulkSpec(BaseModel):
    id: str = Field(min_length=1)
    device_id: Literal["call", "game", "tv1", "tv2", "tv3", "bulk", "laptop"]
    label: Literal["bulk"]
    kind: Literal["iperf3_tcp"]
    direction: Literal["upload", "download"]
    streams: int = Field(default=4, ge=1, le=32)
    rounds: int = Field(default=1, ge=1)
    round_duration_s: int = Field(default=1, ge=1)
    bitrate: str | None = None
    gap_s: float = Field(default=0.05, ge=0)
    start_delay_s: float = Field(default=0.0, ge=0)
    min_packets: int = Field(default=40, ge=1)
    min_bytes: int = Field(default=32768, ge=1)


TrafficSpec = Annotated[
    Union[
        UdpDatasetSpec,
        TcpMessagesSpec,
        HttpChunksSpec,
        UdpChunksSpec,
        Iperf3BulkSpec,
    ],
    Field(discriminator="kind"),
]


class GeneratorConfig(BaseModel):
    config_id: str = Field(min_length=1)
    seed: int = Field(ge=1)
    description: str = ""
    modem_rate: str = "100mbit"
    capture_duration_s: float = Field(gt=0)
    streams: list[TrafficSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def check_streams_and_rate(self) -> "GeneratorConfig":
        if not RATE_RE.match(self.modem_rate):
            raise ValueError(f"Invalid modem_rate: {self.modem_rate}")

        seen_ids: set[str] = set()

        for stream in self.streams:
            if stream.id in seen_ids:
                raise ValueError(
                    f"Duplicate stream id in {self.config_id}: {stream.id}"
                )

            seen_ids.add(stream.id)

        return self


class DatasetPlan(BaseModel):
    schema_version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1)
    description: str = ""
    idle_timeout_s: float = Field(default=5.0, gt=0)
    port_range: PortRange = Field(default_factory=PortRange)
    configs: list[GeneratorConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def check_uniqueness(self) -> "DatasetPlan":
        config_ids: set[str] = set()
        seeds: set[int] = set()

        for cfg in self.configs:
            if cfg.config_id in config_ids:
                raise ValueError(f"Duplicate config_id: {cfg.config_id}")

            if cfg.seed in seeds:
                raise ValueError(
                    f"Duplicate seed across configs: {cfg.seed}"
                )

            config_ids.add(cfg.config_id)
            seeds.add(cfg.seed)

        return self
