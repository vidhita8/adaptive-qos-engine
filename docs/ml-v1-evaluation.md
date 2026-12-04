# Exploratory v1 ML evaluation

The development allocation uses all 16 v1 generator configurations as
outer leave-one-configuration-out folds. The model family was selected
using these same exploratory folds. Independent confirmation requires
fresh configurations reserved before further model development.

## Calibration and abstention

For each outer configuration, the predictions used to fit the calibrator
and select its threshold come from nested grouped evaluation on the
remaining configurations. Each training prediction is produced by a
model that also excludes the configuration it predicts. The outer
configuration's labels enter held-out scoring after threshold selection.

Compare raw, sigmoid, and isotonic probabilities using held-out
predictions. Expected calibration error uses top-label confidence and
15 equal-width bins. Multiclass Brier score averages the sum of squared
class-probability errors per flow.

Report pooled accepted precision alongside coverage and counts. The
percentile interval resamples whole held-out configurations without
refitting. It describes variability across the observed configurations,
conditional on nonzero acceptance. Shared training folds and selection on
v1 limit its interpretation. Pooled confidence sweeps are descriptive.
The plotted operating points apply separate thresholds chosen inside
each outer fold.

## Reproduction and scope

With both the original v1 flow data and the fresh packet dataset in their
default paths, run `make ml ML_OUTPUT=experiments/results/ml-reproduction`.
The command audits v1, writes the grouped baseline comparison, evaluates
calibration, packages the full-flow sigmoid model, and generates early-flow
and full-flow confirmation reports. Use a fresh output directory for a
reproduction. Do not use confirmation metrics to change the frozen models.

The exploratory calibration checkpoints are under
`.git/step6-calibration/checkpoints` on the VM. Use
`ML_CHECKPOINTS=.git/step6-calibration/checkpoints` to reuse those completed
model evaluations with the same data and code.

## Fresh packet captures

The parked v2 capture contains 508 flows from a single configuration.
It produced 2,032 early-feature rows as a feature extraction smoke check.

`step6-packet-windows-v1.yaml` defines a separate capture from the same
controlled generator family. The four development and four reserved
configurations are fixed in `step6-packet-split.json`. The full-flow model
and its abstention threshold are fit on v1. Age-specific models and their
hyperparameters are fit only on the four new development configurations.
Both evaluations write an access record before reading reserved captures.

The capture assumes the isolated testbed is up. To collect into a new
dataset directory using the existing generator:

```sh
sudo .venv/bin/python -m experiments.datasets.collect run \
  --plan experiments/datasets/configs/step6-packet-windows-v1.yaml \
  --output-dir experiments/datasets/generated/step6 \
  --manifests-dir experiments/datasets/generated/step6/manifests \
  --min-per-class 100
```

Packet timings and delivered flow counts can vary across captures. Preserve
the evaluated capture and the access logs to reproduce the scored dataset.
