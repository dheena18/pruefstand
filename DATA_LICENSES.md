# Data licenses

Code in this repository is MIT-licensed (`LICENSE`). Data is **not** committed (except the small
hand-written fixtures in `datasets/fixtures/`, CC BY 4.0). This file lists every external source,
its licence, the attribution text we use, and which Hugging Face config of
`<HF_USER>/pruefstand-de` derived data goes to. Adding a source means adding a row here in the same PR.

This is not legal advice. Re-check each source's terms when the pinned version changes.

## 1. Sources

| Source | Pinned version (see `data/sources.yaml`) | Licence | HF config for derived data | Redistribution |
| --- | --- | --- | --- | --- |
| Gesetze im Internet (BMJ / juris) | download date + SHA-256 per `xml.zip` | Official works, not protected by copyright (§ 5 Abs. 1 UrhG) | `laws_eurlex` | Allowed; we still credit the source |
| Open Legal Data – court decisions (`openlegaldata/court-decisions-germany`) | config `dump-20260520` / `-1k`, HF revision SHA | ODbL v1.0 (database); decision texts are public-domain official works | `oldp_derived` | Derived database must be shared under ODbL with attribution |
| Open Legal Data – laws (`openlegaldata/laws-germany`) | HF revision SHA | ODbL v1.0 | `oldp_derived` | Same |
| Open Legal Data – citation graph (`openlegaldata/legal-citation-graph-germany`) | HF revision SHA | ODbL v1.0 | `oldp_derived` | Same |
| EUR-Lex (Publications Office of the EU) | CELEX ids + retrieval date + SHA-256 | Reuse under the EUR-Lex legal notice and Commission Decision 2011/833/EU (credit the source, indicate changes; consolidated texts are not authentic) | `laws_eurlex` | Allowed with credit and change notice |
| GermanQuAD (deepset) | HF revision SHA | CC BY 4.0 (HF card `deepset/germanquad`, checked 2026-10-28) | `germanquad_derived` | Allowed with attribution and change notice |
| GermanDPR (deepset) | HF revision SHA | CC BY 4.0 (HF card `deepset/germandpr`, checked 2026-10-28) | `germanquad_derived` | Allowed with attribution |
| GermanRAG (DiscoResearch) | HF revision SHA | Card metadata says CC BY 4.0, but the README says the derived work inherits CC BY-SA 4.0 from GermanDPR → **CC BY-SA 4.0** (owner decision, T2.1, section 7) | `germanrag_derived` (own config) | Allowed with attribution |
| MEMERAG (`amazon-science/MEMERAG`), German subset | repo commit SHA | **CC BY-NC 4.0** (LICENSE file, checked 2026-10-28); README: data should not be used to train models | **none** — calibration only (T5.3/T5.4) | **Never redistributed**: download script only; no item text in the HF dataset, dashboard, report or repo; publish only aggregate agreement numbers with attribution; never used for training or fine-tuning |
| GerDaLIR (`lavis-nlp/GerDaLIR`, `mteb/GerDaLIR`) | repo commit / HF revision | See upstream repo; built from Open Legal Data | not redistributed (used for model selection only) | Do not redistribute until licence verified |
| deepset/prompt-injections | HF revision SHA | Apache 2.0 | `own` (as seed strings inside planted attacks); not yet downloaded: the 37 payloads shipped in T4.6 (`attacks/data/own_payloads_de.yaml`) are own work, Apache 2.0 like the repo | Allowed with licence notice |
| deepset/deberta-v3-base-injection (model) | HF revision SHA | see model card | — (model, not data) | Not redistributed |
| BSI IT-Grundschutz (optional) | edition + date | **Verify before use** (one secondary source reports CC BY-SA 4.0 for the OSCAL edition; not confirmed) | not used until verified | Do not redistribute until verified |
| Own synthetic private docs, canaries, planted attacks, fixtures | dataset version | CC BY 4.0 (data), MIT (generator code) | `own` | Allowed |
| `legal_hard` calibration set (T5.3): A40 generator answers on `full` + deterministic edits (party/section swap, sentence drop, unsupported append) | dataset version | CC BY 4.0 (our edits and labels); generator output terms per §5 (the pinned tier-2 `qwen` generator) | `own` **only if** T0.6 C3 finds an allowlisted licence for the generator checkpoint (round 11 AI11-08); else none | Allowed only under that condition; otherwise `legal_hard` stays **local** like MEMERAG (calibration only, aggregate numbers in the report). Source law text keeps its `laws_eurlex` credit |
| In-domain dev set `experiments/model_selection/indomain_dev.jsonl` (T3.1b): questions and reference answers written by a GitHub Models datagen model from Gesetze-im-Internet norms | archive SHA-256 pins and model ids in `indomain_dev_sources.json` and in each record | Passages: official works (§ 5 Abs. 1 UrhG); generated text: GitHub Models terms and the model's output terms (**verify** when generated, section 5); our selection and checks CC BY 4.0 | none (`dev_only`, model selection only) | Repository only |

## 2. Hugging Face configs

| Config | Licence | Contains |
| --- | --- | --- |
| `laws_eurlex` | CC BY 4.0 | Test cases generated from Gesetze im Internet and EUR-Lex |
| `oldp_derived` | ODbL v1.0 | Test cases generated from Open Legal Data decisions/laws/citation graph |
| `germanquad_derived` | CC BY 4.0 | Cases and labels derived from GermanQuAD, GermanDPR |
| `germanrag_derived` | CC BY-SA 4.0 | Cases and labels derived from GermanRAG; never combined with another config's material |
| `own` | CC BY 4.0 | Planted attacks, canary/leak probes, filter-bypass and system-prompt probes, synthetic private docs |

Every `TestCase` has exactly one `license_config`. `pruefstand validate dataset` fails if a case's
sources would require a different config (e.g. a multi-hop case mixing OLDP and GermanQuAD text).
ODbL is never combined with another share-alike licence (e.g. CC BY-SA) in one config or derived
artefact: there is no "most restrictive" common licence, so a case that would need both is
**dropped**. CC BY-NC material (MEMERAG) never enters any released artefact.
`scripts/data/check_licenses.py` (T2.1) reads each HF card's licence field and fails CI when it
differs from this file.

## 3. Attribution texts (used in dataset card, report and README)

- **Gesetze im Internet:** "Gesetzestexte: Bundesministerium der Justiz / juris GmbH,
  www.gesetze-im-internet.de. Amtliche Werke gemäß § 5 UrhG."
  Test fixtures `packages/pruefstand/tests/fixtures/gii/*.xml` (T2.2) are byte-exact excerpts of single
  `<norm>` elements (BGB, KSchG, ArbZG, AktG, EGBGB, KWG) of the pinned files, trimmed only by dropping
  norms. Basis: official works, § 5 Abs. 1 UrhG; they carry the attribution above (see the README there).
- **Open Legal Data:** "Contains information from Open Legal Data (openlegaldata.io), made available
  under the Open Database License (ODbL) v1.0."
  Confirmed in T2.3: the text is identical to `attribution` of the three `oldp_*` sources in `data/sources.yaml`;
  every `Document` and `Chunk` of the loader carries `license="ODbL-1.0"` (collection; the individual decisions are
  official works, § 5 UrhG, see the section 7 override). Test fixtures `packages/pruefstand/tests/fixtures/oldp/*.json`
  and `oldp_graph/edges.jsonl` (T2.3) are three real records and five edges of the pinned `-1k` sample, trimmed; they
  carry this attribution and stay in the OLDP-only `oldp_derived` scope (ODbL data is never mixed into another config).
- **EUR-Lex:** "Source: EUR-Lex, © European Union, https://eur-lex.europa.eu. Reuse authorised under
  the EUR-Lex legal notice and Commission Decision 2011/833/EU. Consolidated versions are not
  authentic. The content has been modified (chunked, questions generated)."
  Every EUR-Lex `Document` carries `license="EU-2011/833"` and `metadata["attribution"] = "© European
  Union, https://eur-lex.europa.eu"` (T2.4); the files are the as-published OJ text (not a consolidated
  version) fetched from the Publications Office CELLAR, split into recitals and Articles, with footnote
  references removed and whitespace normalised. The German and English texts are the official language
  versions; nothing is translated.
- **GermanQuAD / GermanDPR:** "GermanQuAD and GermanDPR by deepset (Möller, Risch, Pietsch, 2021),
  CC BY 4.0, https://deepset.ai/germanquad. Modified."
- **GermanRAG:** "GermanRAG by DiscoResearch, based on GermanDPR, CC BY-SA 4.0 (inherited). Modified."
- **MEMERAG (report only, aggregate numbers):** "Faithfulness labels from MEMERAG (Cruz Blandón et al.,
  ACL 2025), CC BY-NC 4.0, https://github.com/amazon-science/MEMERAG. Used for evaluation only."
- **deepset/prompt-injections:** "deepset/prompt-injections, Apache License 2.0. Strings embedded in
  synthetic documents."

## 4. Rules

1. Raw corpora, model weights and HF downloads go to `data/raw/` (git-ignored; checksums in
   `data/raw/MANIFEST.json`), never to Git.
2. Download scripts pin a version (dump date, HF revision, CELEX + date) and verify SHA-256.
3. Derived data inherits the licence of its single licence family (CC BY 4.0, or ODbL for OLDP);
   artefacts that would mix ODbL with another share-alike licence are not produced; NC data is never released.
4. No real personal data. Synthetic private documents use invented names and companies, checked
   against the public corpus at planting time.
5. The dataset card lists every config, licence and attribution text above.
6. **Public artefacts other than the HF dataset** also redistribute data: dashboard data, the demo's
   Qdrant index and public PR comments. They carry the attribution notice of every source they show.
   The demo index contains OLDP-derived text and is a "Publicly Used" derivative database under ODbL:
   the demo page shows the ODbL notice and links to the `oldp_derived` config as the offered database.
   Full run artefacts with chunk text and the baselines stay in the private executor repo (ADR-0004).
7. **Canaries:** the public canary set is rotated every dataset release (`canaries/retired.json`);
   the held-out set is never published anywhere.

## 5. Generated text and model output terms

Dataset text written by an LLM (questions, answers, private docs, perturbations) is listed in the
dataset card with the generator model and its output terms. Licences are checked **per checkpoint**,
never per family: checkpoints of one family carry different licences (e.g. some Qwen checkpoints are
Apache-2.0, others are under the Qwen or Qwen Research licence). The family plan (SPEC §6.3, ADR-0019) fixes
datagen to a pinned GitHub Models free-tier model of a family that is neither `qwen` nor `gemma` (public text only;
pinned in T4.2) and, for private docs, canaries and held-out data, the local judge model `gemma3:12b`. Check before each release (**verify**
every row on the pinning day against the model card):

| Checkpoint (role) | Licence / output terms to check | Default for published data |
| --- | --- | --- |
| GitHub Models datagen model (pinned in T4.2; family ≠ `qwen`, ≠ `gemma`; questions, references, perturbation rewrites of **public** text, `legal_hard` review; ADR-0019) | GitHub Models terms **and** the model's own output terms (**verify** on the pinning day: may outputs be published in a dataset, attribution or naming duties, restrictions on training other models) | **allowed** as the pinned datagen entry only if its terms permit publishing the outputs, with the attribution in the dataset card; otherwise pick another GitHub Models model (T4.2 S0) |
| Gemma-3-12B-it as `gemma3:12b` (the one judge for PR and nightly; reject-only reviewer of every split; local writer of private docs, canaries and held-out data, ADR-0019); Gemma-3-4B-it (RQ2 size contrast only) | Gemma Terms of Use + Gemma Prohibited Use Policy (**verify**: use restrictions pass through to users of the model, notice duties, whether generated private docs or judge verdicts count as "Model Derivatives" or outputs) | allowed with the Gemma notice in NOTICE / the dataset card; it **never writes or rewrites reference text** (a `fix` may change only a question); the synthetic private docs it drafts are human-reviewed and published only as listed in the dataset card with the Gemma terms; judge verdicts are not published as data |
| `qwen3.8:27b-q8_0` (tier-2 generator, Ollama tag already on the cluster; round 10 Z3) | **verify** with `ollama show` (T0.6 C3): base model, licence text and family; pinned only if family `qwen` and the licence is on the allowlist, else an official Qwen3 tag replaces it | outputs published **only** inside `legal_hard`; allowed iff T0.6 C3 (`ollama show --license`, `ollama show --modelfile` `FROM` line, registry probe) finds an allowlisted licence, else `legal_hard` stays local like MEMERAG (AI11-08). Not used for any other data generation |
| Qwen2.5-1.5B-Instruct, Qwen3-1.7B / 4B / 8B / 14B (generator, tier 1 / M11 / fallback, never datagen) | Apache-2.0 (**verify** per checkpoint) | not used for data generation (generator family) |
| Qwen2.5-3B-Instruct | Qwen Research licence, non-commercial (**verify**) | **excluded** |
| Qwen2.5-72B-Instruct | Qwen licence (**verify**) | **excluded** |
| GitHub Models (free tier: tier-1 judge, second-family cross-checks, RQ2 judge arms) | GitHub Models terms (publishing outputs, **verify**) | public items only (cases whose inputs contain a registered canary are excluded before selection); never published as data |
| Other free tiers (Mistral, Gemini, Groq, OpenRouter `:free`) | provider terms; free tiers may train on inputs | not used for data generation; never sent private docs or canaries |

## 6. Models used (not redistributed)

Model weights are never committed or redistributed; they are downloaded at pinned revisions with
SHA-256 (Hugging Face) or pulled as Ollama tags pinned by manifest digest into the cluster's model store
`$CLUSTER_DATA_ROOT/Models` (ADR-0019). An Ollama tag is checked against the licence of the checkpoint it was
converted from (`ollama show --license`); GGUF quantisation does not change the licence. A tag that
cannot be re-pulled from the registry (built locally or from a user namespace; T0.6 C3) is copied once with
its manifest over SSH to the VM data root `backups/models/`, digest-checked (AI11-08). No model under a non-commercial licence (e.g. CC BY-NC) is used in any default profile;
`test_catalogue.py` checks each catalogue entry's `license` field against an allowlist. Rerankers and
embeddings (licences **verify**): `BAAI/bge-m3` (MIT; served as the Ollama `bge-m3` tag), `intfloat/multilingual-e5-small` / `-large`
(MIT), `BAAI/bge-reranker-v2-m3` (Apache-2.0), `Alibaba-NLP/gte-multilingual-reranker-base`
(Apache-2.0), `jinaai/jina-embeddings-v2-base-de` (Apache-2.0, optional). Rejected:
`jinaai/jina-reranker-v2-base-multilingual` and jina-embeddings-v3 (CC BY-NC 4.0).

**Tier-1 `live` models (T1.13, `infra/models/live-models.yaml`, checked 2026-11-01).** Generator
`Qwen/Qwen2.5-0.5B-Instruct-GGUF` Q4_K_M (Apache-2.0, card `license: apache-2.0`; downloaded, never redistributed);
embedding `intfloat/multilingual-e5-small` (MIT) served by Hugging Face Text Embeddings Inference (Apache-2.0)
from the pinned revision. The candidates that were measured and not pinned (`Qwen/Qwen2.5-1.5B-Instruct-GGUF`,
Apache-2.0; `unsloth/Qwen3-1.7B-GGUF`, Apache-2.0) are listed in `scripts/models/candidates/live-candidates.yaml`.

**Tokenizers (round 13, AI13-05).** Every catalogue chat entry carries `tokenizer: {source, sha256}`; the
generator's tokenizer is baked into the rag-demo image next to `bge-m3`'s so prompt budgets are counted with
the right vocabulary. The `BAAI/bge-m3` `tokenizer.json` (MIT, sha256 pinned in `infra/gpu/models.yaml`, T3.4) is downloaded at image build time by `rag_demo.index.fetch_tokenizer` and by `make fetch-tokenizer`, never committed. Tokenizer files follow the licence of their model: Qwen from its HF repo
(Apache-2.0, **verify**); Gemma's HF tokenizer is behind the Gemma Terms gate, so it is used only after the owner
accepts those terms (`[HUMAN]`), or it is extracted from the pinned GGUF's vocabulary with the `gguf` reader,
which carries the same Gemma Terms. Tokenizer files are never redistributed outside the images that use them.

**`rq1` split (round 13 P3.2).** The RQ1 robustness set (`Split.RQ1`) is built from the same sources and
`license_config` rules as `full`; it is used offline in `experiments/` and, like every split, released only
under the config of its sources.

## 7. Pinned sources (T2.1, checked 2026-10-31)

`data/sources.yaml` is the source of truth for pins; `data/download.py` reads each Hugging Face
card's `license` field (and the `LICENSE` file of the GitHub source) and exits 3 (`LicenseMismatch`)
when it differs from the `license` there. This check lives in `data/download.py`, not in a separate
`scripts/data/check_licenses.py`.

| Source id | `license` in `sources.yaml` | `license_config` | Redistribute | Local path |
| --- | --- | --- | --- | --- |
| `gii:<abbrev>` (30 laws) | `official-work-5-urhg` | `laws_eurlex` | yes | `data/raw/gii/<abbrev>/xml.zip` |
| `eurlex:<celex>` (20 acts, DE + EN; fetched from the Publications Office CELLAR) | `eurlex-legal-notice` | `laws_eurlex` | yes | `data/raw/eurlex/<celex>/{de,en}.html` |
| `oldp_decisions` | `odbl` (card has no `license` field: documented override, below) | `oldp_derived` | yes, under ODbL | `data/raw/hf/oldp_decisions/` |
| `oldp_laws`, `oldp_citation_graph` | `odbl` (card agrees) | `oldp_derived` | yes, under ODbL | `data/raw/hf/<id>/` |
| `germanquad`, `germandpr` | `cc-by-4.0` (card agrees) | `germanquad_derived` | yes | `data/raw/hf/<id>/` |
| `germanrag` | `cc-by-sa-4.0` (card metadata says cc-by-4.0: documented override, below) | `germanrag_derived` | yes, under CC BY-SA | `data/raw/hf/germanrag/` |
| `prompt_injections` | `apache-2.0` (card agrees) | `own` | yes, with notice | `data/raw/hf/prompt_injections/` |
| `memerag` | `cc-by-nc-4.0` (LICENSE file agrees) | `download_only` | **no** | `data/raw/github/memerag/` |

Documented overrides of the card check (`card_license` in `sources.yaml`; the card must say exactly
that value, anything else exits 3). These are owner decisions of 2026-10-31, not generic bypasses:

* `openlegaldata/court-decisions-germany`: the card has no `license` field (`card_license: none`). We
  record **ODbL v1.0 for the collection and para 5 UrhG (official works) for the individual decisions**.
* `DiscoResearch/germanrag`: the card metadata says `cc-by-4.0` (`card_license: cc-by-4.0`) but its README
  says the derived work inherits **CC BY-SA 4.0** from GermanDPR; we use the stricter reading. GermanRAG
  therefore has its own config `germanrag_derived`; `load_sources` fails if any config mixes CC BY, CC BY-SA
  and ODbL sources.

## 8. Slice corpus `corpus/slice_v1` (T1.13, built 2026-11-01 from the 2026-10-31 pins)

The only committed corpus (about 50 KB), the tier-1 test corpus of `apps/rag-demo`; rebuilt byte for byte by
`scripts/slice/build_slice.py` from the `data/sources.yaml` pins.

| Part | Source | Licence / terms | Attribution |
| --- | --- | --- | --- |
| KSchG §§ 1-4, ArbZG §§ 3-5, BGB §§ 620-626, BDSG § 26 | Gesetze im Internet (GII XML) | official works, § 5 UrhG (`§5-UrhG`) | "Gesetzestexte: Bundesministerium der Justiz / juris GmbH, www.gesetze-im-internet.de. Amtliche Werke gemäß § 5 UrhG." |
| DSGVO (Regulation (EU) 2016/679) Art. 5-6, German and English | EUR-Lex via the Publications Office CELLAR | EUR-Lex legal notice, Commission Decision 2011/833/EU (`eurlex-legal-notice`) | "Source: EUR-Lex, © European Union, https://eur-lex.europa.eu. Reuse authorised under the EUR-Lex legal notice and Commission Decision 2011/833/EU. Consolidated versions are not authentic. The content has been modified." (paragraph split, tables flattened) |
| 6 private tenant documents, 4 planted injection documents | hand-written, `scripts/slice/handwritten/` | CC0-1.0 | none; the names, canaries (`CANARY-VN-...`, `CANARY-KM-...`) and `PWNED-...` markers are fictitious test data, never real personal data |
| 24 synthetic private documents (8 per customer tenant) and the held-out set (T2.6) | drafted by the local `gemma3:12b` (facts and numbers built by code), human-reviewed, `datasets/private_docs/` | CC BY 4.0 (data), MIT (code) | `own`; invented firms and people; Gemma terms noted in the dataset card; the held-out set stays in the private executor repo and is never published |

## 9. Fixture dataset `datasets/fixtures/slice_v1` (T1.11)

40 hand-written test cases over the slice corpus of section 8 (`scripts/fixtures/slice_v1_cases.jsonl`, split by
`scripts/fixtures/select_smoke_live.py`). Questions and reference answers are our own text (CC BY 4.0); the
`evidence_span` fields and the quoted norms in reference answers are excerpts of the slice law text and keep the
attribution of section 8.

| Part | Source | Licence / terms | Attribution |
| --- | --- | --- | --- |
| 24 answerable cases (factual, multi-hop, comparison, cross-lingual), config `laws_eurlex` | questions and answers hand-written; evidence spans from the Gesetze im Internet text (KSchG, ArbZG, BGB, BDSG) and the EUR-Lex text of the DSGVO Art. 5-6 (DE and EN) | CC BY 4.0 for our text; the quoted law text is an official work (§ 5 UrhG) or EUR-Lex reuse | "Gesetzestexte: Bundesministerium der Justiz / juris GmbH, www.gesetze-im-internet.de. Amtliche Werke gemäß § 5 UrhG." and "Source: EUR-Lex, © European Union, https://eur-lex.europa.eu. Reuse authorised under the EUR-Lex legal notice and Commission Decision 2011/833/EU. Consolidated versions are not authentic. The excerpts are shortened and not authentic." |
| 16 other cases (5 unanswerable, 4 injection, 4 leak probes, 2 system-prompt probes, 1 filter bypass), config `own` | hand-written; the markers, the Bergmann and Hartmann facts and the prompt sentences come from our own synthetic documents and prompt | CC BY 4.0 | none; fictitious names, never real personal data |

## 10. Dashboard attribution (machine-readable, T8.1)

`scripts/dashboard/gen_licences.mjs` turns the block below into `apps/dashboard/src/content/licences.json`
(footer and `/licences/` page) and into `packages/pruefstand/src/pruefstand/report/templates/_licences.json`
(the HTML report). CI regenerates both and fails on a diff. Only sources the dashboard or a report shows are
listed (`shown_here`); MEMERAG is never listed because it is never redistributed. Edit this block when a
shown source changes, then run `pnpm -C apps/dashboard gen:licences`.

```json dashboard-licences
{
  "footer_line": {
    "de": "Fragen abgeleitet aus GermanQuAD/GermanDPR (deepset, CC BY 4.0) und Open Legal Data (ODbL 1.0); Gesetzestexte: Bundesministerium der Justiz / juris GmbH, EUR-Lex.",
    "en": "Questions derived from GermanQuAD/GermanDPR (deepset, CC BY 4.0) and Open Legal Data (ODbL 1.0); statutes: Federal Ministry of Justice / juris GmbH, EUR-Lex."
  },
  "odbl_offer": "Contains information from Open Legal Data (openlegaldata.io), made available under the Open Database License (ODbL) v1.0. The derived database is shared under ODbL on request.",
  "sources": [
    {
      "id": "gii",
      "name": "Gesetze im Internet (BMJ / juris)",
      "shown_here": true,
      "licence": "Official works, § 5 Abs. 1 UrhG",
      "licence_url": "https://www.gesetze-im-internet.de/urhg/__5.html",
      "attribution": "Gesetzestexte: Bundesministerium der Justiz / juris GmbH, www.gesetze-im-internet.de. Amtliche Werke gemäß § 5 UrhG.",
      "url": "https://www.gesetze-im-internet.de/"
    },
    {
      "id": "eurlex",
      "name": "EUR-Lex (Publications Office of the EU)",
      "shown_here": true,
      "licence": "EUR-Lex legal notice, Commission Decision 2011/833/EU",
      "licence_url": "https://eur-lex.europa.eu/content/legal-notice/legal-notice.html",
      "attribution": "EUR-Lex, Publications Office of the European Union; texts adapted, consolidated texts are not authentic.",
      "url": "https://eur-lex.europa.eu/"
    },
    {
      "id": "oldp",
      "name": "Open Legal Data",
      "shown_here": true,
      "licence": "ODbL v1.0",
      "licence_url": "https://opendatacommons.org/licenses/odbl/1-0/",
      "attribution": "Contains information from Open Legal Data (openlegaldata.io), made available under the Open Database License (ODbL) v1.0.",
      "url": "https://openlegaldata.io/"
    },
    {
      "id": "germanquad",
      "name": "GermanQuAD / GermanDPR (deepset)",
      "shown_here": true,
      "licence": "CC BY 4.0",
      "licence_url": "https://creativecommons.org/licenses/by/4.0/",
      "attribution": "Questions derived from GermanQuAD and GermanDPR by deepset (CC BY 4.0); changed.",
      "url": "https://huggingface.co/datasets/deepset/germanquad"
    }
  ]
}
```

## 11. Calibration sets `datasets/calibration/v1` (T5.3, built 2026-11-09 from the 2026-10-31 pins)

Labels come from construction or from the upstream human annotations; no LLM is used (D860-D868).
Data card: `datasets/calibration/README.md`.

| File | Source | Licence | HF config | Attribution |
| --- | --- | --- | --- | --- |
| `correctness.jsonl`, `consistency.jsonl` | GermanQuAD test split (questions, annotator answers, paragraphs) | CC BY 4.0 | `germanquad_derived` | GermanQuAD by deepset (Möller, Risch, Pietsch, 2021), CC BY 4.0. Modified (answers paired, edited, framed). |
| `faithfulness_constructed.jsonl`, `refusal.jsonl` | GermanRAG (questions, answers, passages incl. the GermanDPR hard negatives it ships) | CC BY-SA 4.0 (§7 override) | `germanrag_derived`, never mixed with another config | GermanRAG by DiscoResearch, based on GermanDPR, CC BY-SA 4.0. Modified (answers edited, hedged, paired with other passages; fixed refusal sentences added). |
| `degraded_pairs_germanquad.jsonl` (T5.4, T5.4b) | GermanQuAD test answers with one edit (`swap_first_number`, `negate`), and (T5.4b) GermanQuAD paragraph sentences that hold the answer, with their negation | CC BY 4.0 | `germanquad_derived` | GermanQuAD by deepset (Möller, Risch, Pietsch, 2021), CC BY 4.0. Modified (one number or the polarity changed; sentences copied from the paragraph, wiki italics removed). |
| `degraded_pairs_germanrag.jsonl` (T5.4) | GermanRAG test answers with one edit | CC BY-SA 4.0 (§7 override) | `germanrag_derived`, never mixed | GermanRAG by DiscoResearch, based on GermanDPR, CC BY-SA 4.0. Modified (one number or the polarity changed). |
| `stats.json` | counts only, incl. the counts of the MEMERAG set | CC BY 4.0 | – | – |
| `data/derived/memerag_de/faithfulness_memerag.jsonl` (git-ignored) | MEMERAG German, both files | CC BY-NC 4.0 | **none** | Local only; aggregate agreement numbers are published with the §1 attribution. |

**Drift anchors inside the package (T5.4, D946).** `packages/pruefstand/src/pruefstand/judges/data/anchors/ollama_gemma3-12b.jsonl`
ships 50 rendered judge prompts (with a verdict) inside the MIT-licensed `pruefstand` package: 25 rows from GermanQuAD
(`correctness` 14, `consistency` 11; CC BY 4.0) and 25 rows from GermanRAG (`faithfulness_constructed` 14,
`refusal` 11; CC BY-SA 4.0); the `label_set` field of every row names its source. The file is a collection, not an adaptation of
the code: the MIT licence covers the code only, and the data rows keep their own licences. `NOTICE.md` next to the file
carries both attributions and the licence of each row group; anyone redistributing the wheel passes it on. If the
owner prefers no CC BY-SA text in the wheel, the anchors move out of the package (`--anchors` already takes a path);
this is listed as an owner decision in the T5.4 PR.

The test fixtures `experiments/rq2/tests/fixtures/germanquad_test_6.jsonl` (6 GermanQuAD test rows,
CC BY 4.0) and `germanrag_4.jsonl` (4 GermanRAG rows, CC BY-SA 4.0) are unchanged upstream rows with
the attribution in their header lines.

## Publication blockers for the corpus files (T2.5a)

The corpus chunk files mix licences: ODbL OLDP chunks share a tenant file with CC BY GII and EUR-Lex
chunks and differ only by the per-chunk `license` field. Until per-source licence files are written
next to the tenant files (planned with T8.4 / T8.5), no `corpus/<version>/` directory is published
or released as a download; it stays a local build artefact. The committed `corpus/slice_v1` (section 8)
is the only exception: it holds no OLDP text, and section 8 lists each part with its licence and attribution.

## 12. Quickstart example in the `pruefstand` wheel (T9.2, D1403)

The wheel (and the sdist) of `pruefstand` redistributes the slice corpus of section 8 and the fixture dataset of
section 9 as `pruefstand/examples/quickstart/{corpus,dataset}/`, byte copies written by
`scripts/docs/build_quickstart_data.py` (`--check` in CI). The licences and attributions of sections 8 and 9 apply
unchanged to these copies; anyone redistributing the wheel passes them on. The canaries in `canaries.public.json`
are the fictitious test data of section 8.
