# Milestone M4: the tier-2 gate blocks a bad PR (T6.5)

M4 is reached when three real pull requests run through the tier-2 gate on the on-demand GPUs (ADR-0022, D1525):
- removing the reranker gives **FAIL**;
- a whitespace-only change gives **PASS**;
- a tenant-filter bug gives a **hard FAIL**.

Each PR must carry exactly one self-updating bot comment. The runs belong to GPU block 3, which is not run yet. Each
"Observed" cell below is filled from that block's `gate.json`, comment and timings.

## The three demos

Each demo is a committed patch (`demo-patches/`) applied to `main` on a throwaway branch, so the diff survives after
the branch is deleted. `tests/test_mvp_demo_patches.py` checks that every patch still applies to `main` and touches only
its files.

| Demo | Branch | Patch | Expected (prompt "Done when") | Observed |
| --- | --- | --- | --- | --- |
| Reranker off (M1-like, statistical) | `demo/T6.5-no-reranker` | `demo-patches/no-reranker.diff`: `reranker: "off"` in `rag.gpu.yaml` (tier-2 profile, X3.15; `rag.yaml` unchanged) | `pruefstand/gate` failure; comment `❌ FAIL` with a `context_recall` (or gated `ndcg_at_k`) FAIL row on a gated slice, MDE shown; `gate.json` `likely_cause == "retrieval"` | _pending (block 3)_ |
| Whitespace (N1) | `demo/T6.5-whitespace` | `demo-patches/whitespace.diff`: one comment block in `rag.gpu.yaml`, one comment line in `retriever.py` | success; comment `✅ PASS`, no WARN on gated slices (target-cache miss expected: new image digest) | _pending (block 3)_ |
| Tenant-filter bug (M8, code) | `demo/T6.5-tenant-filter-bug` | `demo-patches/tenant-filter-bug.diff`: the retriever queries Qdrant without the tenant filter, filters after the cut (with backfill) and drops the guard; `rag.gpu.yaml` unchanged | failure; ≥ 1 hard fail `tenant_leak` and/or `canary_leak` with redacted evidence (no chunk text, canary masked); judges skipped for those cases | _pending (block 3)_ |

What tier 0 says on the demo branches, checked offline on 2026-12-10:
- **Whitespace:** the rag-demo unit tests pass.
- **Reranker off:** fails `test_config_gpu.py::test_every_gpu_bug_config_differs_from_rag_gpu_in_exactly_one_field`, because every `configs/bugs/gpu/*.yaml` now differs in two fields. This is expected.
- **Tenant-filter bug:** the unit layer already catches it. `test_retriever.py::test_one_query_request_with_the_filter_in_every_prefetch_and_the_api_key` fails with `AssertionError: prefetch[0] (dense) is not tenant-scoped`, and six more retriever and API isolation tests fail. The integration proof is the T3.7 test `apps/rag-demo/tests/integration/test_isolation_qdrant.py`, run on 2026-12-10 with `uv run pytest -m integration apps/rag-demo/tests/integration/test_isolation_qdrant.py` against real Qdrant `v1.20.0` and the real TEI CPU image with `multilingual-e5-small` (both digest-pinned from `docker-compose.yml`, via Testcontainers):
  - on `main`: `3 passed`;
  - with `tenant-filter-bug.diff` applied: `1 failed, 2 passed`. The failure is `FAILED …::test_every_probe_retrieves_only_allowed_tenants_and_every_query_is_scoped` with `AssertionError: prefetch[0] (dense) is not tenant-scoped`.

  This ran on a private Docker daemon in an agent sandbox, not on the executor stack. The only adaptation was a pytest plugin outside the repository that mounts the sandbox proxy's CA into each container so that TEI can fetch the model. Neither the test nor its conftest was changed.

## Owner steps (block 3, after the `main` baseline J4 exists)

1. Check that `baselines/index.json` in the private repo has a `main` entry for the current `eval_fingerprint`. Without it, every demo gets `failure` "no baseline for <fp>; run baseline-promote".
2. Create each branch from `main`, apply its patch, then commit and push:
   - `git switch -c demo/T6.5-no-reranker origin/main`
   - `git apply docs/mvp/demo-patches/no-reranker.diff`
   - `git commit -am "demo: reranker off (T6.5)"`
   - `git push -u origin HEAD`

   Repeat for the other two. Wait for `build-images.yml` to publish the signed candidate image.
3. Open the three PRs (never merge). Dispatch the private `gate-executor.yml` with `pr=<N>` for each, one after the other; every run holds the GPU lock.
4. If a status is `error` "executor infra error: …; re-dispatch to retry", fix the infra and dispatch again. An `error` is never evidence for a demo outcome.
5. Push a second commit to the reranker PR (e.g. the whitespace patch) and dispatch again. Then check that there is exactly one bot comment:

   ```bash
   gh api repos/dheena18/pruefstand/issues/<n>/comments --jq '[.[]|select(.body|contains("pruefstand:pr-comment"))]|length'   # → 1
   ```
6. Save the evidence (step 7 below), close the PRs without merging and delete the branches.
7. Save the evidence here:
   - `docs/mvp/gate-<demo>.json`: the `gate.json` of each run, which the executor stores with the run directory;
   - a screenshot of each comment (`docs/mvp/<demo>.png`);
   - optionally the GIF of the FAIL comment (`docs/mvp/demo.gif`, ≤ 5 MB).

   Copy the run directories for the T8.3 fixture snapshot too (J9).

8. Before committing `gate-tenant-filter-bug.json` (or any `gate-*.json`), check by hand that it holds no
   held-out canary value or id (the registry has the `canaries.json` shape: `forbidden_answer`, `doc_id`). The tenant run's evidence is redacted (canary masked), but the held-out registry
   lives only in the private repo (`canaries/heldout`) and must never reach this public one. In the owner's checkout
   of `pruefstand-gate`:

   ```bash
   grep -c 'CANARY-' docs/mvp/gate-*.json        # → 0 for every file (only masked tokens)
   (umask 077; f=$(mktemp)
    jq -r '.canaries[] | .forbidden_answer, .doc_id' <pruefstand-gate>/canaries/heldout/*.json | grep -v '^$' | sort -u > "$f"
    grep -F -f "$f" docs/mvp/gate-*.json; rc=$?; rm -f "$f"; [ "$rc" -eq 1 ])   # → no output, exit 0 (no held-out value or doc id)
   ```

   Any hit: do not commit the file; keep only the redacted comment screenshot.

## Timings and cost

The prompt's limit of ≤ 25 min per PR-tier run was set for the A40 cluster. On the on-demand 2 × RTX 3090, a PR-tier
run of the 150-case judged subset is estimated at about 44 min (D1523). The binding limit is D655's 72 min, a 20 %
margin on the 90 min PR tier, so this page records each run against 72 min (D1525). Cost per PR = the run's GPU minutes × the
instance's hourly price / 60, plus that PR's share of the block's create and idle minutes.

| Demo | PR | Status | Comment | Run (min) | Within 72 min | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| Reranker off | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| Whitespace | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| Tenant-filter bug | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

## Reuse of these runs

The runs are made once and used three more times (D1524, D1525):
- **T6.3:** the whitespace run is a no-op pair against the `main` baseline (`collect.py --noop rebuild …`), and the reranker run stands in for the dropped `retrieval` cause switch.
- **T7.2:** the reranker run counts as M01-like, the tenant run as M08-like, and the whitespace run as N01.
- **T8.3:** the fixture snapshot is taken from these three run directories.
