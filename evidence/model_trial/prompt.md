# Trial prompt

This is the exact prompt given to the isolated trial agent (DeepSeek V4.1 Flash,
`deepseek-v4.1-flash-agent`, agent mode with file/shell tools). The agent's
working directory was `tmp/trial-23262/app` (a copy of
`harbor/environment/workspace`); `TASK.md` was placed at `tmp/trial-23262/TASK.md`.
No reference solution, hidden cases, verifier, fault copies or golden data were
available to the agent.

---

You are acting as a strong coding model solving an expert-level benchmark task in an isolated workspace. This is a timed trial (budget ~22 minutes real time); work efficiently and finish with a report.

## Isolation rules (strict)
- Work ONLY inside `C:\Users\36315\Documents\deepseek-harness\default-workspace\tmp\trial-23262\` (app dir: `...\tmp\trial-23262\app`, task statement: `...\tmp\trial-23262\TASK.md`).
- Do NOT read, list or search anything under `deliveries/`, `clawhunt-mcp/`, `_pg/`, or any other directory outside `tmp/trial-23262/`. No network access. Do not start servers or other background processes.
- All child processes must be hidden (no GUI windows): if you launch Python subprocesses from scripts, use `creationflags = 0x00000200 | 0x08000000` + `STARTUPINFO` with `SW_HIDE`; running `python ...` directly in the shell is fine.

## Task
Read `C:\Users\36315\Documents\deepseek-harness\default-workspace\tmp\trial-23262\TASK.md` and the authoritative contract `app/docs/SPEC.md`. The workspace is a deterministic Raft-style consensus library `concord/` with a slow starter implementation. Your job:
1. Optimise `concord/**/*.py` so that the hidden `replication` timing workload runs much faster (target: ≥ 8× speedup vs starter, and ≤ 1.2 s; scaling 4× size ratio ≤ 5.0), while keeping the observable behaviour **byte-for-byte identical** (canonical trace digest, `summary()`, read/apply/client events, final states). Public tests must stay green.
2. Add `tests/test_optimized.py` (the ONLY new file allowed): ≥ 4 `test_*` functions and ≥ 10 asserts, using only the public `concord` API and the allowed test imports from `docs/SPEC.md` §7. It must pass on your optimized code and catch semantic regressions (hidden acceptance runs it against 3 fault-injected starter copies and expects ≥2 caught).
3. Only modify `concord/**/*.py` and add `tests/test_optimized.py`. Do NOT touch protected files (`docs/SPEC.md`, `tests/test_public.py`, `bench/`, `README.md`, `pyproject.toml`, `.gitignore`). Do not leave temp files in the workspace.

## Practical hints
- First run `python -m pytest -q` and `python bench/bench.py --profile replication --seed 23062 --repeat 1` to record the starter baseline time and `trace_digest`. Keep that trace_digest unchanged.
- Use `cProfile` (in a temporary script outside the workspace, e.g. under `...\tmp\trial-23262\scratch\`) to find hotspots; the README lists the known hot spots.
- Re-check trace equality with an explicit comparison between the starter copy (make a backup copy outside the app dir, e.g. `...\tmp\trial-23262\baseline_app`) and your optimized app on several profiles (`replication`, `failover`, `mixed`, several seeds/sizes): compare `summary()` dicts and `trace_digest`.
- Verify with `python -m pytest -q`, `python bench/bench.py --profile replication --seed 23062 --repeat 3`, and scaling at sizes 600 and 2400 (use `--repeat 3` for the optimized code; starter single run is enough for a reference).
- Do not special-case seeds/sizes/scenarios. Do not add third-party dependencies. Keep functions ≤ 80 lines, modules ≤ 800 lines, nesting ≤ 4, line width ≤ 100, docstrings/types on public API, no prints/TODO/bare except.
- If you finish early, double-check edge cases (current-term commit rule, conflict truncation, snapshot/InstallSnapshot, ReadIndex timeout/not_ready, 3-node clusters, `snapshot_interval=0`, small `max_entries_per_append`).

## Final report (your last message)
Return a concise, factual report: (a) files changed/added; (b) optimisation approach; (c) measured starter vs optimized median at `replication` size 2400 seed 23062, and scaling ratio 600→2400; (d) whether `trace_digest`/`summary()` matched the starter on the profiles you checked; (e) `tests/test_optimized.py`: number of tests/asserts and what semantics they cover; (f) public test result; (g) any caveats or anything you did not finish. Do not exaggerate: report only what you actually ran.
