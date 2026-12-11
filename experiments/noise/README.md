# Noise study and thresholds (T6.3)

| Module | What | Status |
| --- | --- | --- |
| `check_consistency.py` | `pruefstand.yaml` gate block equals the SPEC §5.6 defaults (S3) | done |
| `analyze.py` | sigma_d per metric x gated slice (cluster-aware, pooled per kind and arm), MDE table with the 1.5 delta check and the cluster quota (S2 core, D1275) | core done |
| `replay.py` | A/A replay of the full gate with a measured sigma_d, Wilson CIs (S2b core, D1275) | core done |
| `noop.py`, `run_noise.py` | no-op (`reindex`, `reorder`, `rebuild`), churn (`prompt_synonym` = N04, `quant_swap` = N09, `temp03`) and repeat variants of `rag.gpu.yaml`, and the per-arm run plan (`runs/noise/<arm>/plan.json`, D1277, D1279) | plan done; running needs T6.2b |
| `cause_switches.py`, `configs/scenario_*.yaml` | the five tier-2 cause switches: run plan (judge plan AI12-10), scenario gate configs (target metric alone on `overall`), MDE pre-check, offline check of a recorded pair (D1278) | plan and check done; runs need T6.2b |
| `outputs.py` | paired diffs with the gate's pairing and slices, `mde.csv` rows (one per metric x slice x split), writers for `results/noise/{sigma,mde,replay,timings}.csv` and `paired_diffs.parquet` (< 1 MB) (S5, D1280) | writers done; the files need the runs |
| `cut.py`, `execute.py`, `shell.py`, `collect.py` | the approved block-3 cut (ref, temp03 x 2, quant_swap x 1 (blocked while N09 is pending), the cache-hit repeat, three cause switches), its runner on the tier-2 stack (`pruefstand-lock uv run python experiments/noise/execute.py --collection <name>`; resume, infra discard and one retry) and the collector into `results/noise/` (`collect.py --noop KIND BASE CAND` for no-op pairs from runs made anyway) (D1524) | ready; runs need block 3 |

Tests: `uv run pytest experiments/noise/tests -q` (offline).
