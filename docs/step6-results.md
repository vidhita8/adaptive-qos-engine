# Step 6 evaluation results

The exploratory v1 set contains 21,120 flows in 16 configurations. The model family was selected using these same configurations.

| v1 method | Accuracy | Macro-F1 | 95% configuration bootstrap interval |
| --- | ---: | ---: | ---: |
| majority | 22.59% | 16.57% | 12.79%–17.92% |
| traffic_rules | 66.75% | 66.36% | 60.92%–70.55% |
| hist_gradient_boosting_without_protocol | 88.98% | 89.32% | 85.76%–93.16% |

## v1 calibration

| Method | Accepted flows | Coverage | Precision | 95% interval | ECE | Brier |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| raw | 9,600 | 45.45% | 91.93% | 88.37%–96.21% | 0.0807 | 0.2023 |
| sigmoid | 13,672 | 64.73% | 93.06% | 90.10%–96.46% | 0.0278 | 0.1837 |
| isotonic | 14,045 | 66.50% | 92.66% | 89.74%–96.03% | 0.0574 | 0.1965 |

Sigmoid was selected on v1. Its observed accepted precision was below the 95% target. The intervals resample configurations while holding predictions fixed.

## Fresh controlled confirmation

The full-flow package and age-specific models were evaluated on 4 reserved configurations. The capture plan varies workload and network settings within the same testbed.

| Full-flow method | Accuracy | Macro-F1 | 95% macro-F1 interval |
| --- | ---: | ---: | ---: |
| majority | 13.43% | 5.92% | 4.82%–7.81% |
| traffic_rules | 60.93% | 54.57% | 39.99%–64.66% |
| frozen_v1_model | 89.93% | 82.30% | 69.42%–88.35% |

The frozen threshold accepted 1,360 of 2,145 flows (63.40% coverage). Accepted precision was 99.41% (95% configuration bootstrap interval 99.10%–99.78%). Four groups limit the precision of that interval.

| Flow age | Eligible flows | Coverage | Accuracy | Macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| 1.0 s | 2,139/2,145 | 99.72% | 96.49% | 93.78% |
| 2.0 s | 2,141/2,145 | 99.81% | 96.31% | 93.22% |
| 5.0 s | 2,141/2,145 | 99.81% | 95.33% | 91.36% |
| 10.0 s | 2,141/2,145 | 99.81% | 95.84% | 92.17% |

Early coverage counts flows with at least two packets observed by the specified age. Model inputs use packets at or before the observation cutoff.

## Full-flow package

- Calibration method **sigmoid**
- Confidence threshold **0.9157098260063963**
- Serialized size **313,182 bytes**
- Single-flow p50 and p95 **2.778 ms** and **2.842 ms**
- Batch throughput **85,643 flows/s**

Timings use precomputed features on one VM thread. Packet capture and feature extraction are outside these measurements.

Packet split SHA-256 `bec8e45d74e882f39b61ce4d77b03d9fa40e55981ee74a25ea3fec9e947686dc`

The JSON reports contain confusion matrices, per-class metrics, and per-configuration results. The plots show reliability, precision versus coverage, and early accuracy.
