"""Thresholds, seeds and sizes for the hidden CONCORD acceptance run."""

from __future__ import annotations

# Performance workload (hidden seed and hidden size; same generator semantics
# as bench/workload.py's ``replication`` profile).
TIMING_SEED = 923062
TIMING_SIZE = 2400
SCALING_SEED = 923062
SCALING_SMALL = 600
SCALING_LARGE = 2400
TIMING_RUNS = 3
CANDIDATE_RUNS = 5
SCALING_RUNS = 5

# Blocking performance gates (BC-2).
MIN_SPEEDUP = 8.0
MAX_MEDIAN_SECONDS = 1.2
MAX_SCALING_RATIO = 5.0

# Rubric performance tiers on top of the BC-2 base score (22).  The gates are
# deliberately a little below the reference numbers so that normal machine
# noise cannot flip the reference solution out of the top tier.
SPEEDUP_TIER_10 = 9.0
SPEEDUP_TIER_12 = 11.0
SCALING_TIER = 4.9

# Correctness / test-quality constants.
PUBLIC_TEST_COUNT = 20
MIN_TEST_FUNCTIONS = 4
MIN_TEST_ASSERTS = 10
FAULT_NAMES = (
    "fault_quorum_too_small",
    "fault_vote_ignores_log",
    "fault_read_quorum_too_small",
)
MIN_FAULTS_CAUGHT = 2

# Rubric points.
POINTS = {
    "correctness": 35,
    "performance": 35,
    "code_quality": 10,
    "test_quality": 10,
    "scope": 5,
    "conventions": 5,
}
PERF_BASE = 22
PERF_TIER_10 = 5
PERF_TIER_12 = 5
PERF_SCALING = 3
