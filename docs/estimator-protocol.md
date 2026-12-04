# Step 7 capacity estimator evaluation protocol

This protocol precedes any parameter tuning or held-out execution. Freeze it
and the scenario YAMLs in Git before tuning. The allocation is
experiments/scenarios/estimator/scenario-splits.json, with SHA-256
d16d5bb805929ceffca1b15ef038dc23bb51a6d866980eca4bb849ae30764cd2.
The manifest records each scenario hash. Changes after first held-out access
require a new protocol revision and a fresh reserved evaluation allocation.

## Scope and safeguards

The controller consumes router-local delivery counters, qdisc backlog/drops,
probe delays/loss, and the applied shaped rate. The harness alone reads
capacity schedules or enters the modem namespace. Compare static at 95% of
initial capacity, throughput-only, and delay-aware AIMD in one-way and
RTT-only modes. Use 90% of the adaptive capacity estimate as the operating
rate, following the Step 3 sweep. Record estimate and applied rate separately.

Use a dedicated marked UDP probe path at 10 Hz with priority on the router.
Exclude it from the classifier, dataset, and fairness aggregates. Measure
probe wire overhead as IP and UDP headers plus probe payload, summed across
both legs, with link-layer overhead reported separately if measured.
One-way delay uses the shared VM monotonic clock and is emulation-only.
An RTT-only run feeds the same RTT to both directions; it cannot localize
a queue without other evidence. Use router utilization to gate upward
probing, and report a lower bound when demand cannot identify capacity.

Use elevated prober scheduling priority and record send lateness against
absolute monotonic deadlines. Flag a run invalid if any scheduled probe
send is more than 25 ms late during the scored interval. Record invalid
runs and their reason, and replace an invalid block with a new fixed seed.
If more than two replacement blocks are invalid for a scenario, report the
scenario as incomplete. Independently record host CPU load and qdisc data
availability. Probe outages, dropped probes, and missing telemetry are
outcomes unless the timing or measurement-quality gate fails.

## Allocation and analysis

The tuning path may load only dev. Log attempted and successful held-out
and reserved scenario reads, with timestamp, split, scenario, digest and
run identifier. Use ten blocks per scenario with the four controllers
randomized within each block using the allocation seed. Use the same
workloads and explicit seeds within a block and fresh testbed state per run.
The reserve is for one confirmation after any tuning informed by held-out
results. A second look includes changing settings, scoring, invalid-run
rules or interpretation thresholds after inspecting held-out data. Replay
with an unchanged protocol and settings is reproduction.

Settle windows start ten seconds after each event and end at the next event
or the run end. Report pre-event, transition and settled phases separately.
Primary outcomes are:

1. Detection time from a capacity drop to the first estimated decrease.
   Convergence is the first estimate within 10% of truth that stays there
   for at least two seconds. Censor unobserved events and report counts.
   Static convergence is undefined.
2. Peak call latency in the ten seconds after a drop.
3. False decreases after a jitter or loss event while capacity is constant.
   Report counts and exposure-normalized rates.

Secondary outcomes are settled MAPE, shaped rate overshoot integral,
utilization loss, rate changes and reversals per minute, settled shaped-rate
standard deviation, recovery time, transition p95/p99 call and game latency,
peak modem queue delay, bulk throughput, estimator CPU/memory and probe
overhead. In square-wave runs identify reversals within settled phases
separately from changes caused by the scheduled transitions.

Compute metrics per run first. Summarize medians and bootstrap 95% percentile
intervals with 10,000 fixed-seed resamples of run blocks. Compare controllers
within each block before bootstrapping their differences. Report how many
observations contribute to every metric, including censored convergence.
Development results and simulator outputs are separate from held-out
testbed results. Primary claims use the held-out testbed cohort.
