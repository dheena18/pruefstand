# Private executor workflows (source)

The `*.yml` files of this directory run in the **private** repo `dheena18/pruefstand-gate`, not here:
`scripts/sync_executor.sh` copies them into its `.github/workflows/` (only `*.yml`; this README stays here).
They are written by T6.2b (`gate-executor.yml` with `workflow_dispatch` only, `baseline-promote.yml`,
`nightly.yml`, `backup.yml`; `docs/engineering/ci-cd.md` §1.2) and checked by `scripts/check_workflows.py`.

Checked by `scripts/workflow_private.py` (the private rules of the T6.2b test table,
`scripts/tests/test_check_workflows_private.py`, D1093), not by the public guard. The `run:` steps on the A40
runner call the `gate-orchestrator` command (subcommands `dispatch`, `promote-poll`, `nightly`, `backup-check`);
the hosted `guard` job of `nightly.yml` calls `python3 -m gate_orchestrator night-guard`. That CLI is the T6.2a
slice "orchestrator CLI" (D1095); it must be merged and installed on the runner before an `executor-*` tag that
carries these files is synced.

## Installing in the private repo (on-demand GPU, D1521)

The private repo can run these workflows before the GPU controller (ADR-0022) exists. A missing or stale
controller state means "gpu offline", and every GPU job degrades instead of failing:

| Workflow | While the GPU is offline |
| --- | --- |
| `gate-executor.yml` | a gated PR gets `pending` "gated: awaiting GPU (gpu offline); dispatch again when it is online" |
| `baseline-promote.yml` | `main <sha7>: gpu offline (...); retried next poll`; nothing recorded |
| `nightly.yml` | `skipped: nightly disabled` (until `PRUEFSTAND_NIGHTLY=enabled`), else `skipped: gpu offline`; job `success` |
| `backup.yml` | runs as before (needs no GPU) |

Owner steps; the lead and agents never touch the private repo:

1. Merge D1520 and D1521 on public `main`. Install the orchestrator from that commit on the runner (the T6.2a CLI slice).
2. Leave `PRUEFSTAND_NIGHTLY` unset in the executor's runner env, so nightlies stay disabled.
3. Tag `main` (`executor-<YYYYMMDD>`, annotated). Run `scripts/sync_executor.sh <tag>`, with `--init` only when the private repo has no branch at all, and merge its PR. Then run the VM step the script prints.
4. Check with one `workflow_dispatch` each:
   - `backup.yml` with job `backup-check`: the heartbeat has `gpu_online: "false"`;
   - `nightly.yml`: `last_nightly_status` is `skipped: nightly disabled`;
   - `gate-executor.yml` on a gated PR: the status is the pending text above.
   - `baseline-promote.yml` needs no dispatch: its cron logs the retry line.
