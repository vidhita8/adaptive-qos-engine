# Capacity estimator design

The controller keeps an independent state machine for upload and download.
A decision includes the input observation, previous and updated capacity
estimate, recommended shaped rate, observability, state, and reason. The
caller also records the rate actually applied. An estimate is multiplied by
the Step 3 operating ratio during normal operation. DEGRADED preserves the
current shaping rate. SAFE uses a separately configured emergency rate.

A router can measure download arrival at its input. Router WAN transmit
bytes are a proxy for upload delivery because the modem may later drop
them. This affects throughput-based decreases in the upload direction.
A demand-limited link leaves the current capacity unidentified. Cautious
upward probing while utilization is high is needed to reveal spare
capacity when the modem queue is empty.

The reflector and prober use a common kernel monotonic clock in the
emulation. One-way timing depends on that shared clock. RTT-only simplifies
deployment while making directional attribution less reliable. The probe
timestamps include userspace scheduling and socket handling. The prober
records its send lateness and the harness must validate it before scoring.
The prototype has one reflector. An external route shift or reflector
load spike could look like congestion, especially in RTT-only mode.
Probe request and reply overhead is counted at the IP layer.

Probe traffic reserves UDP port 29990, outside the generated dataset
allocator range, and uses socket mark 0x70. The HTB probe class is selected
by its reserved source or destination port. The flow collector drops
packets on this port before flow classification. Harness fairness and
workload aggregates must likewise exclude the probe stream.

The testbed suite will determine whether the initial algorithm meets the
drop, recovery, stability, and false-decrease targets. The fluid queue is
a model for unit tests and later development tuning. Its delivery signal
has ideal visibility into the bottleneck and does not replicate the
upload-counter limitation.

## Running the benchmark

The VM testbed requires Linux network namespaces, iproute2, nftables,
iperf3, and sudo access. The benchmark creates and tears down its own
testbed namespaces and refuses to run while any namespaces exist.
The prober runs with round-robin scheduling at priority 10. A VM whose
probe sends exceed 25 ms lateness cannot contribute that block to scored
aggregates. The benchmark retains invalid runs and tries replacement
blocks. iproute2 6.1 on the current VM does not expose a netem PRNG seed.
The harness records this limitation and the seed used for blocked run
ordering. Packet-level emulation is nondeterministic.

Run the synthetic checks with `make estimator-test`. After committing
the protocol and split, use `make estimator-dev` for tuning. Use
`make estimator ESTIMATOR_OUTPUT=experiments/results/estimator/new-run`
for the complete dev and held-out workflow with a fresh result directory.
At 10 repetitions and four controllers per scenario, a full run takes
many hours in real time. The run manifest records the implementation
hashes and the benchmark checks those hashes before each trial.
Reserve access is available only through the separate confirmation phase.

The call/game UDP measurements are distinct from the capacity probes.
The report records accepted timing blocks, per-run metrics, and paired
intervals, with plots from the first complete timing-valid block per
scenario.

For VM timing troubleshooting, pass ESTIMATOR_OPTIONS="--probe-cpu 3"
on a VM with at least four visible CPUs. The benchmark keeps its workload
and telemetry processes on the other available vCPUs, while the prober
runs on CPU 3 with round-robin priority 10. This isolates guest workload
scheduling. Host-level pauses can still interrupt all guest CPUs. The
same 25 ms limit and block replacement rules apply.

Timing diagnostics on the UTM guest
-----------------------------------

Run this preflight on an idle host before starting the long workload.

    sudo taskset -c 3 chrt -r 10 python3 experiments/estimator_clock_check.py

It tests 750 absolute wakeups at 10 Hz. A delay above 25 ms produces a
nonzero exit. This measures guest scheduling only. The benchmark checks
actual send times under load.

With an otherwise idle network, simultaneous checks on CPUs 0 to 3
missed 4, 3, 6 and 3 deadlines respectively. The longest delay was 146 ms.
The foreground run produced zero valid blocks for either dev scenario.
The 100 to 20 Mbps block ended in a throughput worker timeout.
A separate development replay with batched HTB commands completed but
missed 125 of 750 deadlines. Step 7 validation remains incomplete.
