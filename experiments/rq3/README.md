# RQ3: the gate benchmark (T7.2)

Pre-registration: [`PREREGISTRATION.md`](PREREGISTRATION.md), committed before any RQ3 run.

| Module | What | Status |
| --- | --- | --- |
| `baselines.py` | variant 2 `naive_gate` (overall mean drop > `max_drop`; hard fails and absolute checks from the production report) and variant 3 `no_slice_gate` (production statistics on `overall` only) | done (offline) |
| `score.py` | `summarise`: detection (FAIL only) on should-detect `statistical` mutations, WARN apart, below-delta rows, `deterministic` and `normaliser` rows, false block / false warn on no-ops, Wilson 95 % CIs, per variant and tier | core done (offline) |
| `replay.py`, `replay_cli.py` | A/A replay arm: three variants on the same mean-zero pairs (`noise.replay.aa_pair`), sigma_d from `results/noise/mde.csv`, rows to `results/rq3/replay.csv` with the pre-registration SHA | done (runs need the T6.3 sigma_d and a baseline run) |
| `true_effect.py` | true-effect reference (P3.3, D1320): delta_true per `statistical` mutation over 3 seeds with matched `BASE` re-runs, paired cluster-bootstrap CI, should-detect flag, `results/rq3/true_effect.csv` (`true_effect_csv.read_should_detect` feeds `score.py`) | analysis done (offline); the reference runs need the executor path |
| `run_all.py`, `dose_response.py` | executor bench runs, dose-response | open (need the GPU executor path) |

**Open design question (dose-response, S3).** The prompt compares the variants "at a matched false-block rate (about 5 %)" but does not fix which knob each variant is tuned with (alpha of the production and no-slices gates, `max_drop` of the naive gate?) nor on which no-op data the 5 % is matched (the A/A replay arm or the real no-op runs). The GPU budget plan may cut the dose-response runs; the analysis is written once the owner decides both.

Tests: `uv run pytest experiments/rq3/tests -q` (offline, no network, no GPU).
