# Machine Learning Evaluation Protocol

**Project:** Adaptive QoS Engine for Mixed Home Broadband Traffic  
**Stage:** Step 6 — Traffic Classification  
**Protocol version:** 1.0  
**Status:** Pre-training protocol

## 1. Objective

Build a payload-free network-flow classifier that predicts one of four traffic classes:

- `interactive`
- `gaming`
- `streaming`
- `bulk`

The classifier must provide calibrated confidence, support an unknown/abstain decision, and produce a defensible estimate of generalization to unseen generator configurations.

Model performance will be compared against a majority-class baseline and a deterministic rule-based heuristic.

No performance claim will be made until the corresponding experiment has been executed and its results recorded.

## 2. Non-negotiable safeguards

### 2.1 Test isolation

Frozen test configurations must not influence:

- Feature selection or feature engineering decisions.
- Missing-value handling, scaling, or categorical encoding.
- Heuristic rules or thresholds.
- Hyperparameter selection.
- Probability calibration.
- Unknown-classification thresholds.

Test data may be accessed only through the designated final-evaluation workflow. Every access must be recorded in `test_access.log`.

Any model or decision change made after inspecting frozen test results invalidates that test set for further unbiased evaluation. A new confirmation set is required.

### 2.2 Grouped validation

`generator_config_id` is the primary grouping variable.

All validation folds must hold out complete generator configurations. No configuration may appear in both training and validation partitions.

If reliable `run_id` values exist, run-level disjointness will also be checked. Missing run identifiers must be reported, never fabricated.

Hyperparameter selection, calibration, and threshold selection must respect configuration grouping.

### 2.3 No-lookahead early-flow features

Features measured at flow age T may use only packets with timestamps satisfying:

`packet_timestamp <= first_packet_timestamp + T`

Features must not depend on future packets or final flow statistics.

### 2.4 Auditable corrections

Predictions are immutable records.

Corrections must be stored separately and must never overwrite original predictions. Corrections associated with frozen test configurations must never enter training exports.

Runtime overrides and approved training feedback are separate mechanisms.

## 3. Dataset audit

Before training, inspect the dataset and produce an audit report containing:

- Unique generator configurations and flows per configuration.
- Class counts and class presence per configuration.
- `generator_config_id` versus `run_id` cardinalities in both directions, where available.
- Configuration parameters and parameter-space distances.
- Near-duplicate configuration warnings.
- Feature availability and missingness.
- Protocol, device, and other potential label correlations.
- Confirmation of excluded identifiers and prohibited features.
- Availability of packet-level events for early-flow reconstruction.

The audit must distinguish observed facts from assumptions.

Permutation importance and drop-one feature ablation must use development configurations only.

## 4. Development and test allocation

The allocation decision will be based on the audit.

Preferred design:

- At least 20 sufficiently diverse configurations.
- At least 5 configurations reserved as frozen confirmation/test configurations.
- Remaining configurations used for development and grouped validation.

If only approximately 10 suitable configurations are available, use nested leave-one-config-out evaluation and clearly disclose its uncertainty.

If a fixed 7-development / 3-test allocation is used, report per-configuration results and emphasize the wide uncertainty caused by the small number of groups.

Near-duplicate configurations must not be treated as independent evidence of generalization.

The final allocation must be saved in `splits.json`, including the seed and split rationale. Its SHA-256 hash must be recorded in the model card and final report.

Provide two distinct data access functions:

- `load_dev()` — returns development data only.
- `load_test()` — returns frozen test data and records each access in `test_access.log`.

## 5. Feature policy

Permitted flow features:

- Protocol.
- Packet-size mean and standard deviation.
- Inter-arrival mean and standard deviation.
- Bytes per second.
- Packets per second.
- Direction ratio.
- Packets observed so far.

For early-flow experiments, all features must be recomputed from packets observed by the selected flow age.

Prohibited model features:

- Source or destination IP addresses.
- Source or destination ports.
- MAC addresses.
- Device identifiers.
- Flow identifiers.
- Generator configuration identifiers.
- Run identifiers.
- Total flow duration.
- Final packet or byte counts.
- FIN/RST flags and other flow-end indicators.
- Any field that directly identifies the collection configuration or traffic generator.

Metadata may be retained for grouping, auditing, and reporting, but must never enter the model feature matrix.

Flows shorter than the selected observation age will be excluded from that age's evaluation and counted explicitly. This rule must be applied consistently.

## 6. Baselines

### 6.1 Majority-class baseline

Use a `DummyClassifier` that always predicts the majority class determined from the training fold.

### 6.2 Rule-based baseline

Implement a deterministic, payload-free heuristic without port-based rules.

Any thresholds or rule parameters must be selected using training configurations only. The heuristic must be evaluated using the same grouped folds as the learned models.

## 7. Models and validation

Evaluate:

- Random Forest.
- Histogram-based Gradient Boosting.

Both models must use scikit-learn `Pipeline` objects so preprocessing is fitted independently inside each training fold.

Use `LeaveOneGroupOut` with `generator_config_id` as the group.

Hyperparameter search must remain small and must use grouped validation. Record the candidate configurations and selection procedure.

Tests must verify that training and validation configuration sets are disjoint in every fold. Where reliable run identifiers exist, test run-level disjointness too.

Headline classification metrics must be computed from pooled out-of-fold predictions rather than by taking an unweighted average of fold metrics.

Report:

- Macro-F1 as the primary metric.
- Per-class precision and recall.
- Confusion matrix.
- Explicit `interactive` versus `gaming` confusion.
- Per-configuration accuracy.
- Class support for each reported metric.

If interactive and gaming cannot be reliably distinguished, additionally report the coarse three-class result:

- Interactive (interactive + gaming).
- Streaming.
- Bulk.

## 8. Probability calibration and unknown threshold

Compare raw model probabilities with calibrated probabilities.

Evaluate sigmoid and isotonic calibration where the available data supports them.

Calibration and threshold selection must use development out-of-fold predictions only.

Use cross-fitting across configurations: fit calibration and threshold decisions using other configurations' OOF predictions, then evaluate them on the held-out configuration.

Report:

- Reliability diagram.
- Expected Calibration Error (ECE).
- Multiclass Brier score.
- Coverage versus accuracy.
- Selected calibration method.
- Selected unknown/abstain threshold.

The target precision for accepted predictions is **95%**, subject to adequate sample support.

If the development data cannot support this target, report that honestly. Do not claim 95% precision merely because a threshold was selected.

The final model is trained on all development configurations. Its calibrator and threshold are derived from development OOF predictions, not frozen test results.

## 9. Early-classification evaluation

Evaluate flow ages:

- 1 second.
- 2 seconds.
- 5 seconds.
- 10 seconds.

At each age, reconstruct features using only packets available by that time.

Plot:

- Accuracy versus flow age.
- Coverage versus flow age.
- Classification delay and the number of eligible flows.

These results will inform the adaptation-speed assumptions used by the QoS policy engine.

## 10. Final evaluation

Run frozen evaluation once, using the allocation and evaluation strategy selected before training.

Produce a final report containing:

- Macro-F1.
- Per-class precision, recall, and support.
- Confusion matrix.
- Per-configuration results.
- Calibration metrics and reliability diagram.
- Coverage-versus-accuracy curve.
- Early-classification curve.
- Improvement over both baselines.
- Uncertainty intervals that account for the small number of configuration groups.

Do not treat thousands of flows from a small number of configurations as thousands of independent generalization trials.

Any tuning after inspecting frozen test results burns that test set. A subsequent evaluation requires fresh confirmation configurations.

## 11. Inference cost and packaging

Measure:

- Per-flow prediction latency.
- Prediction throughput in flows per second.
- Serialized model size.
- Relevant preprocessing and calibration overhead.

Limit tree count, tree depth, and model complexity where needed to meet the project's CPU-overhead goals.

Save:

- Trained model.
- Preprocessing pipeline.
- Calibrator and selected threshold.
- Model card.
- Split hash and random seed.
- Exact scikit-learn version.

The model card must record features, training configurations, evaluation metrics, calibration method, threshold, split hash, random seed, and dependency versions.

## 12. Correction store

Implement three separate append-oriented records.

### Predictions

An immutable prediction record contains:

- Prediction ID.
- Flow key.
- Model version.
- Predicted label.
- Confidence.
- Feature hash.
- Timestamp.

Prediction records must never be updated when a correction is made.

### Corrections

A correction references a prediction and contains:

- Corrected label.
- Corrector.
- Scope: this flow only, or a device-and-class rule.

### Correction events

Correction status changes are recorded as append-only events:

- Pending.
- Approved.
- Rejected.
- Applied.

Invalid status transitions must be rejected.

### Runtime overrides

Runtime overrides must have an explicit scope and expiry. They must remain visible in the audit trail and must not silently modify model predictions.

### Training feedback

Only approved corrections may be exported into a new versioned dataset.

Exports must:

- Use `source=correction`.
- Include a manifest.
- Preserve the original prediction and correction references.
- Exclude every correction originating from frozen test configurations.

Live flows must use fresh `live-*` identifiers.

Later model versions must be validated on fresh configurations rather than repeatedly reusing the original frozen test set.

## 13. Reproducibility

Provide a `make ml` target that reproduces the audit, development experiments, final evaluation, reports, and packaging using fixed seeds and the committed split definition.

The scikit-learn dependency must be pinned.

Record dataset identity, split hash, random seeds, dependency versions, and generated artifact locations.

## 14. Completion criteria

Step 6 is complete only when:

1. This protocol was committed before training.
2. The dataset audit and allocation decision are documented.
3. Frozen splits and test-access logging are implemented.
4. Group-disjointness and no-lookahead tests pass.
5. Both baselines and both learned models are evaluated.
6. Calibration and unknown-threshold selection are reported honestly.
7. Early-classification curves are generated from packet-level data.
8. Final evaluation includes per-configuration results and uncertainty.
9. Inference cost and model packaging are measured.
10. The correction store and export safeguards are tested.
11. `make ml` reproduces the documented results.

Only results produced by the committed, reproducible workflow may be used for project or résumé performance claims.
