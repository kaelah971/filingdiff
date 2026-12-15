# FilingDiff

**Ask a filing. Get the figure, the page, and the path through the graph.**

FilingDiff is an SEC-filing verification workbench built for **Prove It: the HydraDB Hackathon**. It turns 61 real 10-K / 10-Q / 8-K / earnings PDFs (32,092 passages) into a temporally versioned knowledge graph on **HydraDB** using **SelfGraph**, answers analyst questions with the exact source pages, resolves restated figures by filing date (`supersede` + `as_of`), and ships the reproducible benchmark that tests whether the graph pulls its weight.

- **Landing page:** https://filingdiff.38.49.217.165.sslip.io  ·  **App:** https://filingdiff.38.49.217.165.sslip.io/app
- **Rerun every number:** `make eval` (FinanceBench, 4 arms) and `make eval-temporal` (temporal supersession suite)

---

## The landing page and the four tabs

**Every test-result card is drillable.** `See the N answers →` opens the full list of questions for that version — question, official answer, what the model answered, the pages it looked at, the graph path, latency and cost — with filters for Correct / Wrong / Said can’t verify.

**Answers read like answers, and citations open the filing.** Each verified answer shows the sentence, the figure written the way an analyst reads it (`Cash from operations · FY2017` → `$18,365 million`), and a direct link to the source PDF at that page. The cited excerpt is focused on the answer figure (only that figure is highlighted); the other retrieved pages and the raw graph path sit in expandable sections instead of being dumped on screen.

**Question vs. filter conflicts are surfaced, not hidden.** If the question text names a company or year that differs from the Company / Fiscal year / Filing type dropdowns (e.g. question says *3M · FY2018*, filters say *AMD · FY2022*), the app shows an amber notice before and above the answer and offers a one-click **"Search 3M · FY2018 instead"** button. The filter wins the search — the notice explains that and fixes it in one tap.


The root `/` is a landing page: plain-English explanation, a real restated-figure example, three one-click questions (deep-linked as `/app?q=…&company=…`, which auto-run), and a link to the test results. The workbench lives at `/app`.


| Tab | What it does |
|---|---|
| **Ask & verify** | Company / fiscal-year / form scope → HydraDB traversal `Company → Filing → Passage` → plain-language answer with clickable `[n]` citations, a formatted figure card, and a focused excerpt from the cited page with a link that opens the real filing PDF at that page. Other retrieved pages and the graph-path ribbon are collapsed. Refuses with `UNVERIFIED_IN_FILINGS` when the evidence is absent. |
| **What changed** | Reads the graph at two points in **valid time** (`as_of`), deterministic diff of restated facts (old → new, with both source pages), newly added facts, and filings filed in the window. |
| **Add a filing** | Paste a new filing / earnings release with a filing date → SelfGraph writes it into HydraDB → a newer value for the same metric+period **supersedes** the old one. Query the new truth immediately. |
| **Test results** | Live view of `results/eval_report.json` and `results/eval_temporal.json` — all four arms, accuracies, recall, refusals, latency, cost. |

---

## Architecture

```
                  ┌───────────────────────────── HydraDB (graph-node, Bolt :7687) ─────────────────────────────┐
                  │  (Company)-[:FILED]->(Filing)-[:HAS_PASSAGE]->(Passage{text,page,doc})                       │
                  │  (Company)-[:HAS_SLOT]->(MetricSlot{metric,period})                                           │
                  │        -[:HAS_VALUE {max_count:1, event_time=filing_date}]->(MetricValue{value,source_doc,page})│
                  │  Company.aliases (ontology: AMEX→American Express, JPM→JPMorgan, "Coca Cola"→Coca-Cola …)     │
                  └───────────────▲──────────────────────────────────────────────▲───────────────────────────────┘
                                  │ SelfGraph Python SDK                         │ SelfGraph Python SDK
              Python API service (FastAPI :8000)                         Eval harness (`make eval`)
              /api/query /api/diff /api/ingest /api/benchmark           4 arms · same chunks · same LLM · same prompt
                                  ▲
                       Next.js 16 UI (:3000, /api/* proxied to :8000)  — 4 tabs, no auth
                                  ▲
     Caddy (HTTPS, Let's Encrypt)  →  https://filingdiff.38.49.217.165.sslip.io
```

The public entrypoint is a Caddy reverse proxy on the VPS with automatic HTTPS (`scripts/setup_caddy.sh`, `scripts/Caddyfile`); the hostname is a `sslip.io` wildcard DNS name that starts with the product name and resolves to the VPS (no tunnel dependency).

The API reconnects to Postgres automatically (Neon closes idle connections) and runs under a small supervisor loop, so a dropped connection cannot take the demo down. The UI is phone-first: no horizontal overflow at 430 px, controls stack, and the results table becomes cards.

**Neon Postgres (pgvector)** holds the 32,092 parsed chunks + 384-d embeddings (`BAAI/bge-small-en-v1.5`) so the vector arms are a fair, same-text baseline and the local machine stays light. **HydraDB is the graph**: traversal, scope resolution, aliases, and temporal state all live there.

### Schema (`contradiction="supersede"`)

| Entity | Key properties |
|---|---|
| `Company` | name, aliases |
| `Filing` | doc_name, form_type, fiscal_year, filing_date |
| `Passage` | text, page_num, chunk_idx, doc_name |
| `MetricSlot` | metric, period (one per company × metric × period) |
| `MetricValue` | value, unit, source_doc, source_page, filing_date |

`HAS_VALUE` is cardinality-1 from the slot (`max_count: 1`): when a later filing reports a different value for the same slot, SelfGraph retires the old edge and keeps its history. `retrieve(as_of=…)` / `neighbors(as_of=…)` read the graph at any valid time.

---

## Benchmark A — FinanceBench open-source 150 (4 arms)

Run: `make eval` → `results/eval_report.json`

| Arm | Answer accuracy | Evidence recall@8 | Refusal rate | Median latency | Cost / question | n |
|---|---|---|---|---|---|---|
| Arm 3 — FilingDiff (HydraDB + SelfGraph) | **45.6%** (52/114) | 57.9% | 49.1% | 2.46 s | $0.000418 | 114 |
| Arm 2 — Vector RAG + same metadata filter *(headline baseline)* | **42.1%** (48/114) | 54.4% | 52.6% | 1.27 s | $0.000398 | 114 |
| Arm 1 — Flat vector RAG (all 32k chunks) | **26.3%** (30/114) | 40.4% | 70.2% | 1.20 s | $0.000394 | 114 |
| Arm 4 — Ablated graph (same hybrid ranker, no graph scope) | **27.2%** (31/114) | 40.4% | 68.4% | 1.87 s | $0.000394 | 114 |

**Protocol.** Same parsed chunks, same prompt, same model (`deepseek-flash`, temperature 0), same LLM judge (numeric tolerance 1 %, unit equivalence), top-k = 8.

- **Arm 1 — flat vector RAG:** dense top-8 over all 32 k chunks.
- **Arm 2 — vector RAG + same scope filter (primary baseline):** dense top-8 restricted with `WHERE company = … AND fiscal_year = … AND form_type = …` parsed from the question — the honest "metadata-filtered vector DB" baseline.
- **Arm 3 — FilingDiff (HydraDB + SelfGraph):** resolves the company entity through the graph (name **and ontology aliases**), walks `Company → FILED → Filing → HAS_PASSAGE` to enumerate the exact candidate passages, ranks them with a hybrid dense + Postgres-FTS RRF, injects the **resolved metric state** from the graph (`MetricSlot → HAS_VALUE`), and refuses when nothing is found.
- **Arm 4 — ablated graph:** the same hybrid ranker as Arm 3 with the graph scope edges removed (global).

**Corpus note (honest):** 23 of FinanceBench's 84 filings could not be downloaded (HTTP 403 / connection resets from company IR sites). 36 of the 150 questions depend on those filings and are excluded on both sides; the benchmark scores the remaining **114 questions over 61 filings**. Excluded IDs are listed in the report metadata.

**Reading the numbers.**
- **Arm 3 vs Arm 2 (the fair test):** +3.5 pts accuracy, +3.5 pts recall@8, −3.5 pts refusals. Paired: FilingDiff fixed **6** questions the filtered baseline got wrong and lost **2** the other way.
- **Arm 2 vs Arm 1:** +15.8 pts. Metadata filtering is most of the gain over flat RAG — which is exactly why the headline is Arm 3 vs Arm 2, not vs Arm 1.
- **Ablation (Arm 4):** removing the graph scope edges from Arm 3's own pipeline drops accuracy from 45.6% to 27.2% — the graph topology is doing the scoping.
- **Where the +3.5 pts come from — resolved graph facts.** On the **20 questions where the graph held a matching resolved fact** (`MetricSlot → HAS_VALUE`, injected together with its source page), Arm 3 scored **80.0% (16/20)** vs Arm 2 **55.0% (11/20)** — **+25 pts**. On the **82 questions where the graph offered neither a resolved fact nor an alias**, the two arms are **identical: 31/82 (37.8%) each**. Scoping by traversal and filtering by metadata are equivalent there; the graph's edge is concentrated exactly where it does graph-specific work.
- **Alias resolution** (14 questions that never name the company literally — *AMEX, JPM, Coca Cola, MGM, AES's*): Arm 3 and Arm 2 tie at **42.9% (6/14)**. The ontology fixes the scope and the path trace (see *American Express* path), but on these mostly calculation-heavy questions that does not translate into accuracy.
- **Cost & latency:** cost is computed from returned token usage at published `deepseek-flash` off-peak prices ($0.15/M in, $0.60/M out). Arm 3 is slower (extra Bolt traversal per question) — the median 2.4 s is the price of showing the path.

---

## Benchmark B — Temporal supersession suite

Run: `make eval-temporal` → `results/eval_temporal.json`

| Arm | Overall | Restatement family (R1–R6) | Control family (C1–C6) | Refusal rate | Median latency | Cost / question |
|---|---|---|---|---|---|---|
| Arm 3 — FilingDiff (HydraDB + SelfGraph, resolved facts + as_of) | **100.0%** | **100.0%** | 100.0% | 0.0% | 3.01 s | $0.000455 |
| Arm 2 — Vector RAG + same metadata filter | **75.0%** | **50.0%** | 100.0% | 0.0% | 1.90 s | $0.000433 |

**Per-question.** Arm 2 missed R1, R2, R3 — on the current-value questions it returns the superseded $18,434M from the FY2017 10-K (or refuses). Arm 3 missed none. The graph arm's context includes the passage its resolved fact points at (FY2019 10-K p.36, 18,365) plus the explicit resolved-fact line; for *as originally reported* questions it reads the graph with `as_of` and resolves to the FY2017 value (18,434).

**What this suite is — and isn't.** We extracted 16 standard statement metrics (revenue, operating income, net income, diluted EPS, assets, CFO, capex, R&D, …) from every 10-K of the 12 multi-filing companies (41 filings, 859 line items) and compared every pair of filings that report the same fiscal year. Genuine restatements are **rare**: after verification exactly **one** genuine restated line item exists in this corpus — **Amazon FY2017 cash from operations: $18,434M in the FY2017 10-K → $18,365M in the FY2019 10-K**. (Apparent conflicts in Corning, 3M and Best Buy were definitional — pre-NCI vs attributable net income; "total capex" vs cash-flow additions — and were removed from the graph rather than counted as wins.) The restatement family (R1–R6) probes that fact from both time directions: *current* value, *as originally reported*, and the *delta*. The control family (C1–C6) asks unchanged metrics to check that the graph does not invent supersessions. The suite is constructed, not an official split; it is reported separately from FinanceBench.

---

## What the graph does that a vector index cannot

1. **Path and provenance, not a similarity score.** Every answer carries the actual traversal (`Company(3M) -[:FILED]-> Filing(3M_2018_10K) -[:HAS_PASSAGE]-> 604 passages`) and verbatim page proofs.
2. **Entity resolution through the ontology.** 16 of 114 FinanceBench questions name companies as `AMEX`, `JPM`, `Coca Cola`, `AES`, `MGM` — the literal metadata-filter string match misses them; HydraDB `Company.aliases` resolves 14 of them (`resolve_company_graph`, 15 ms for four lookups) to the right Company → Filing scope. Accuracy on that subset tied the baseline (6/14 each) — the win is a correct path and scope, not a higher score.
3. **Temporal truth resolution.** `MetricSlot → HAS_VALUE {max_count: 1}` with filing-date `event_time` retires restated values. The graph answers "what is the current value" and "what did the filing say at the time" (`as_of`) from the same structure — and `Filing Diff` is computed from resolved graph state, not from a paragraph diff.
4. **Scope by traversal, not string parsing.** Filing selection walks the graph; comparative-year questions fall back to the earliest later filing that contains the year (`comparative_year` note in the path meta).

---

## What broke (and what we changed)

- **HydraDB ingest degrades as the graph grows.** Passage-level `insert.facts` slowed from ~7 s (604 passages) to >30 s per call by filing 27; the node killed one transaction at its 30 s query timeout. Fix: `cypher_timeout=240`, smaller batches (220), and a resumable `--resume` ingest that skips filings already present. Full 32,092-passage ingest: **720 s** locally, **211 s** on the VPS.
- **`graph.diff()` is system-time, not filing-time.** Diffing 2022–2024 returned nothing because facts were *stored* today. Filing-period diff was rebuilt on `neighbors(as_of=…)` (valid time).
- **`selfgraph` on PyPI (0.3.0) is behind its own README** — no `SQLiteStore`; installed from the pinned `main` commit `c727aca6` (`0.3.1.dev0`). Real API differs from the docs in several places we had to discover by introspection: `retrieve(query, entity_ids=…)` are mutually exclusive; `neighbors(types=["Passage"])` returned 0 for entity types (we filter entities client-side); `entities.iterate(type=…)` scans the whole graph at 45 k nodes (we use 32 direct `entities.get` lookups); schema entities must be objects (`[{"name": "Company"}]`), not bare strings.
- **LLM extraction is fallible.** The Corning conflict was pre-NCI vs attributable net income; the 3M conflict was two net-income rows in one 10-K; Best Buy's "capex" differs by definition between its two filings. All three were verified against the page text and repaired/dropped (see `scripts/ingest_temporal_facts.py`).
- **Fairness limit of the vector arms.** `deepseek-flash` runs with thinking disabled for latency; single-hop extraction works well, multi-step numerical reasoning questions are the main residual failure (documented, not hidden).
- **36/150 FinanceBench questions excluded** (PDFs unavailable, see above).

---

## Go-to-market

- **Who.** Equity-research and credit analysts at boutique funds, family offices and mid-market advisory firms (5–50 seats) priced out of $15k–25k/seat/yr terminals yet accountable for every number in an investment memo.
- **The pain.** Cross-year SEC checking is manual `Ctrl+F` across 200-page PDFs. Generic chat tools blend fiscal years and cannot tell a restated figure from the original — a compliance liability, not a rounding error.
- **Pricing.** Analyst Pro **$149/seat/month** (graph-verified QA with page citations, unlimited filing ingestion) · Team Desk **$499/month for 5 seats** (shared watchlists, alerts when a new 10-Q supersedes guidance, JSON/CSV audit exports).
- **Why they switch.** Auditor-grade provenance plus filing-diff in one action; one afternoon of manual filing cross-checking pays for a seat for a year. The temporal-suite finding (restatements are rare but expensive to find) is the wedge for the alert product.
- **Status.** Hackathon build. No paying customers yet; no fabricated metrics.

---

## Repo layout

```
scripts/
  download_pdfs.py        parse_financebench.py (PyMuPDF, page-normalised to FinanceBench)
  ingest_hydradb.py       Tier-1 structural graph (Company/Filing/Passage) — resumable
  ingest_temporal_facts.py 844 extracted metric facts → 705 MetricSlots → supersede
  add_aliases.py          Company ontology aliases
  ingest_neon.py          chunk + embedding store (pgvector, bge-small-en-v1.5)
  run_eval.py             4-arm FinanceBench harness (results/eval_report.json)
  eval_temporal.py        temporal supersession suite (results/eval_temporal.json)
  temporal_extract.py     statement line-item extraction (DeepSeek)
server/app.py             FastAPI: query · diff · ingest · benchmark
web/                      Next.js 16 App Router UI (plain CSS design system)
Makefile                  setup / download / parse / db-up / ingest / eval / eval-temporal / api / app
```

## Reproduce from scratch

```bash
make setup                 # python venv + requirements (pinned selfgraph commit) + npm ci
make download parse        # FinanceBench 150 + PDFs → data/financebench/
make db-up                 # HydraDB graph-node on bolt://127.0.0.1:7687 (native binary or Docker)
make ingest                # structural graph + temporal metric facts (≈ 13 min full)
make ingest-neon           # 32 k chunks + embeddings into Neon/pgvector
make eval eval-temporal    # every number in this README
make api                   # FastAPI on :8000
make app                   # Next.js on :3000
```

Environment: `.env` with `DATABASE_URL` (Neon), `DEEPSEEK_API_KEY`, `EVAL_MODEL=deepseek-flash`, `HYDRADB_URI`, `HYDRADB_TOKEN`.
