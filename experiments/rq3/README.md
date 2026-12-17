# RQ3: the gate benchmark (T7.2)

Pre-registration: [`PREREGISTRATION.md`](PREREGISTRATION.md), committed before any RQ3 run.

| Module | What | Status |
| --- | --- | --- |
| `baselines.py` | variant 2 `naive_gate` (overall mean drop > `max_drop`; hard fails and absolute checks from the production report) and variant 3 `no_slice_gate` (production statistics on `overall` only) | done (offline) |
| `score.py` | `summarise`: detection (FAIL only) on should-detect `statistical` mutations, WARN apart, below-delta rows, `deterministic` and `normaliser` rows, false block / false warn on no-ops, Wilson 95 % CIs, per variant and tier | core done (offline) |
| `decide.py` | `decide_entry`: the three variants on one `BASE` / entry pair (one fresh generator per variant), `likely_cause` expected / got / ok (naive: no cause), minutes and cost from the entry manifest; infra error, `judge_fallback` or incomplete runs come back as `Rerun` (never scored); M16 `corpus_mismatch` abort = FAIL in every variant | done (offline) |
| `replay.py`, `replay_cli.py` | A/A replay arm: three variants on the same mean-zero pairs (`noise.replay.aa_pair`), sigma_d from `results/noise/mde.csv`, rows to `results/rq3/replay.csv` with the pre-registration SHA | done (runs need the T6.3 sigma_d and a baseline run) |
| `run_all.py`, `true_effect.py`, `dose_response.py` | executor bench runs, the true-effect reference, dose-response | open (need T6.2b, T6.3) |

Tests: `uv run pytest experiments/rq3/tests -q` (offline, no network, no GPU).
