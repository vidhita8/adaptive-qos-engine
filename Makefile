.PHONY: smoke demo

smoke:
	sudo ./testbed/smoke.sh

demo:
	python -m experiments.runner demo --scenario experiments/scenarios/iso-download.yaml

.PHONY: ml ml-v1 ml-package ml-early ml-confirm

ML_PYTHON ?= .venv/bin/python
ML_OUTPUT ?= experiments/results/ml-v1
ML_CHECKPOINTS ?= $(ML_OUTPUT)/checkpoints

ML_METHOD ?= sigmoid
ML_PACKET_DATA ?= experiments/datasets/generated/step6/step6-packet-windows-v1
ML_PACKET_SPLIT ?= experiments/datasets/configs/step6-packet-split.json

ml: ml-v1 ml-early ml-confirm
	$(ML_PYTHON) -m experiments.ml.step6_summary "$(ML_OUTPUT)"

ml-v1:
	mkdir -p "$(ML_OUTPUT)"
	$(ML_PYTHON) -m experiments.datasets.audit --output "$(ML_OUTPUT)/dataset-audit.json"
	test -f "$(ML_OUTPUT)/calibration.json" || $(ML_PYTHON) -m experiments.ml.nested_calibration "$(ML_OUTPUT)/calibration.json" --checkpoint-dir "$(ML_CHECKPOINTS)"
	$(ML_PYTHON) -m experiments.ml.v1_report "$(ML_OUTPUT)/classification.json"
	$(ML_PYTHON) -m experiments.ml.calibration_plots "$(ML_OUTPUT)" --checkpoint-dir "$(ML_CHECKPOINTS)"

ml-package:
	test -n "$(ML_METHOD)"
	mkdir -p "$(ML_OUTPUT)"
	$(ML_PYTHON) -m experiments.ml.package_model "$(ML_OUTPUT)/package" --method "$(ML_METHOD)"

ml-early:
	mkdir -p "$(ML_OUTPUT)"
	$(ML_PYTHON) -m experiments.ml.early_evaluation "$(ML_PACKET_DATA)" "$(ML_PACKET_SPLIT)" "$(ML_OUTPUT)/early"

ml-confirm:
	test -s "$(ML_OUTPUT)/package/v1-model.joblib" || $(MAKE) ml-package
	$(ML_PYTHON) -m experiments.ml.confirm_full_flow "$(ML_PACKET_DATA)" "$(ML_PACKET_SPLIT)" "$(ML_OUTPUT)/package/v1-model.joblib" "$(ML_OUTPUT)/full-flow-confirmation.json"

.PHONY: estimator estimator-dev estimator-test

ESTIMATOR_PYTHON ?= .venv/bin/python
ESTIMATOR_OUTPUT ?= experiments/results/estimator/reproduction
ESTIMATOR_OPTIONS ?=

estimator-test:
	$(ESTIMATOR_PYTHON) -m unittest discover -s tests -p test_capacity_estimator.py

estimator-dev: estimator-test
	mkdir -p "$(ESTIMATOR_OUTPUT)"
	sudo $(ESTIMATOR_PYTHON) -m experiments.estimator_benchmark tuning "$(ESTIMATOR_OUTPUT)/dev" $(ESTIMATOR_OPTIONS)
	$(ESTIMATOR_PYTHON) -m experiments.estimator_report "$(ESTIMATOR_OUTPUT)/dev" "$(ESTIMATOR_OUTPUT)/dev.json"
	$(ESTIMATOR_PYTHON) -m experiments.estimator_plots "$(ESTIMATOR_OUTPUT)/dev" "$(ESTIMATOR_OUTPUT)/dev-plots"

estimator: estimator-dev
	$(ESTIMATOR_PYTHN) -m experiments.estimator_acceptance "$(ESTIMATOR_OUTPUT)/dev.json" "$(ESTIMATOR_OUTPUT)/dev-audit.json" --split dev --require-complete
	sudo $(ESTIMATOR_PYTHON) -m experiments.estimator_benchmark held_out "$(ESTIMATOR_OUTPUT)/held-out" $(ESTIMATOR_OPTIONS)
	$(ESTIMATOR_PYTHON) -m experiments.estimator_report "$(ESTIMATOR_OUTPUT)/held-out" "$(ESTIMATOR_OUTPUT)/held-out.json"
	$(ESTIMATOR_PYTHON) -m experiments.estimator_plots "$(ESTIMATOR_OUTPUT)/held-out" "$(ESTIMATOR_OUTPUT)/held-out-plots"
	$(ESTIMATOR_PYTHN) -m experiments.estimator_acceptance "$(ESTIMATOR_OUTPUT)/held-out.json" "$(ESTIMATOR_OUTPUT)/held-out-audit.json" --split held_out --require-complete
