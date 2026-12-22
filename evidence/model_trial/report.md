# Trial agent report (verbatim)

> Closing message of the isolated trial agent (DeepSeek V4.1 Flash, agent mode),
> 2026-12-22. The agent worked only in `tmp/trial-23262/app` and never saw the
> reference solution, hidden scenarios, verifier or fault copies.

## Final Report

**(a) Files changed / added**
- Modified: `concord/log.py`, `concord/replica.py`, `concord/cluster.py`
- Added: `tests/test_optimized.py` (only new file)
- Protected files verified SHA-256-identical to the pre-change backup; no caches/scratch files left in the app directory.

**(b) Optimisation approach**
- `ReplicatedLog`: entries are now indexed positionally in O(1) (`entry_at`, `term_at`, `suffix`, `truncate_from`, `compact_to`); term lookups use `bisect` over monotonic entry terms instead of linear scans.
- Leader commit advancement: replaced the per-reply full-log rescan + per-peer count with the equivalent quorum-th largest value of `{last_log_index} ∪ {match_index[peer]}`, then current-term/snapshot checks (`_advance_commit`).
- Follower merge (`_store_entries`): batch merge that skips already-compacted prefix, finds the first conflicting/append position, truncates once, and appends the remaining suffix.
- Cluster transport: pending messages bucketed by `due` tick instead of rescanning the whole pending list every tick; delivery still sorts each bucket by `seq`.
- No trace/JSON format or public API changes; no seed/size/scenario special-casing.

**(c) Measured performance (this machine, final runs)**
- `replication` size 2400 seed 23062: **baseline 7.5247 s** (single run) → **optimised median 0.5464 s** (`times_s`: 0.548, 0.5404, 0.5464) → **≈13.8× speedup**, under the 1.2 s target.
- Scaling (seed 23064, repeat 3): size 600 median **0.1393 s** → size 2400 median **0.5685 s** → **ratio ≈ 4.08×** (earlier run: 0.1279 → 0.5415, ratio 4.23×). Starter ratio was ≈13.2×.
- failover/mixed medians: 0.0754 s / 0.0525 s.

**(d) Behaviour equivalence**
- `trace_digest`, all trace counts/counters, and the **full `summary()` dict** matched the starter oracle on: replication (2400, seed 23062), failover (seed 23063), mixed (seed 23065), scaling size 600 and 2400 (seed 23064). Digests: `c0b2c765…3ec5` (replication), `f04a4b67…ac79` (failover), `58bbc6dd…537a` (mixed), `ff87e045…4424` / `289730cd…f57c` (scaling 600/2400) — all identical to starter.

**(e) `tests/test_optimized.py`**
- **8 test functions, 130 assert statements**, using only `pytest`, `json`, and public `concord` symbols.
- Coverage: quorum commit safety (leader + one peer of five cannot commit, ghost entry never applied, read times out); leader failover and conflicting-suffix truncation; snapshot compaction with `state_digest` replay plus InstallSnapshot catch-up; ReadIndex `not_leader`/`not_ready`/timeout/`ok`/pending-read semantics; SET/ADD/DEL results, non-int ADD reset, validation/partition errors, follower redirects; `ReplicatedLog` index/term/suffix/truncate/compact lookups; and a mixed golden-trace scenario pinning the exact trace digest while independently checking per-term leader uniqueness, apply replay vs `kv`, snapshot digests, read-value consistency, and final states.
- Passes on both the optimised implementation and the untouched starter.
- Local defect check (4 hand-made starter mutants): quorum off-by-one, election up-to-date check removed, ReadIndex confirmation quorum ignored, conflict truncation skipped — all **4/4 caught** (2–4 failing tests each). These are locally constructed proxies, not the hidden mutants.

**(f) Test / lint results**
- `python -m pytest -q`: **28 passed** (20 public + 8 new).
- `python -m ruff check concord tests`: **All checks passed**.
- Custom checks: no line >100, no trailing whitespace/tabs, all modules/functions have docstrings, all functions ≤80 lines, modules ≤800 lines, files end with newline.

**(g) Caveats**
- Timings are single-machine wall-clock and vary by roughly ±5% between runs; the reported scaling ratio ranged 4.08–4.23 across two runs.
- `ReplicatedLog` term lookups assume non-decreasing log terms, which is the Raft invariant explicitly stated in `docs/SPEC.md` §4.6; logs produced through the protocol always satisfy it.
- No temp files or new modules remain in `app/`.

---

## Harness notes (added by the task author, not by the trial agent)

- **Timeline (local +08:00)**: trial launched 20:36, first edit 20:41:07, last edit 20:49:27,
  trial report received ~20:52; verifier scoring ran at 20:54:57
  (`generated_at=2026-12-22T12:54:57Z` in `verifier_result.json`).
- **Score by our hidden verifier** (fresh run after the trial, see
  `verifier_result.json` / `verifier_summary.txt`): **100.00/100, resolved=true,
  reward=1**; correctness 35 (public 20/20, hidden 18/18 with 7 installs and 203
  snapshot events, independent checks clean), performance 35 (speedup **12.72×**,
  median **0.61 s**, scaling **3.24×**, workload outputs identical to oracle),
  code quality 10, test quality 10 (8 functions / 130 asserts / 3 of 3 hidden
  faults caught), scope 5, conventions 5.
- The trial agent's own `pytest` count (28) includes the 20 protected public
  tests; the hidden verifier separately counts 8 `test_*` functions and 130
  `assert` statements in `tests/test_optimized.py`.
- The agent's local mutants are its own proxies; the verifier ran its
  `tests/test_optimized.py` against the three hidden fault copies
  (`fault_quorum_too_small`, `fault_vote_ignores_log`,
  `fault_read_quorum_too_small`) and all three were caught.
- The trial ran while other work was using the same machine, so its reported
  baseline (7.52 s) and verifier candidate median (0.61 s) are slightly slower
  than the idle-machine evidence in `evidence/bench.txt`; the speedup ratio is
  affected less because both sides were measured on the same loaded machine.
- No starter drift: the protected starter files in the trial workspace are
  byte-identical to the delivered starter. Only the tier wording in `TASK.md`
  (outside the app workspace) was noise-adjusted after the trial; the gates
  (≥8×, ≤1.2 s, ≤5.0×), scope, rubric structure and all requirements were
  unchanged while the trial ran.
