# X thread — FilingDiff (post from @ your account)

**1/**
I built FilingDiff for the Prove It: the HydraDB hackathon.

61 SEC filings (32,092 passages) turned into a temporally versioned graph. Ask a question → get the figure, the page, and the exact path the graph walked to find it.

Live: https://percentage-qualification-ata-amanda.trycloudflare.com (landing) · /app (the tool)
Code: https://github.com/kaelah971/filingdiff

**2/**
The benchmark, FinanceBench open-source 150 (114 scoreable — 23 filings' IR sites returned 403, 36 questions excluded both sides). Same chunks, same model (deepseek-flash, temp 0), same prompt, same judge:

• FilingDiff (HydraDB traversal + resolved facts): 45.6% acc · 57.9% recall@8
• Vector + same company/year filter: 42.1% · 54.4%
• Flat vector RAG: 26.3% · 40.4%
• Ablated graph (same ranker, no scope edges): 27.2%

**3/**
The honest read: metadata filtering does most of the work over flat RAG (26 → 42). The fair comparison is vs the *filtered* baseline, +3.5 pts.

And that +3.5 is concentrated: on the 20 questions where the graph held a resolved metric fact, FilingDiff scored 80% vs 55%. On the other 82 questions the two arms are identical (31/82 each).

**4/**
Where the graph is actually different: temporal truth.

Amazon restated FY2017 cash from operations: $18,434M in the FY2017 10-K → $18,365M in the FY2019 10-K.

MetricSlot → HAS_VALUE {max_count: 1} retires the old value on supersede. `as_of` reads the old truth; today reads the new one.

Filtered vector RAG on the restatement questions: 50%. FilingDiff: 100%. Controls (unchanged metrics): both 100%.

**5/**
What broke:

• HydraDB ingest slowed 7s → 30s+ as the graph grew; hit the 30s query timeout at filing 27. Fix: cypher_timeout=240, batches of 220, resumable ingest (32k passages in 720s).
• graph.diff() is system time, not filing time → filing diff rebuilt on neighbors(as_of=…).
• selfgraph PyPI 0.3.0 is behind its own README (no SQLiteStore); pinned main. retrieve(query, entity_ids=…) are mutually exclusive; neighbors(types=["Passage"]) returned 0; entities.iterate(type=…) took 60s at 45k nodes vs 3ms for entities.get. Filed: https://github.com/hydra-db/selfgraph/issues/1595

**6/**
The part I didn't want to find: I thought I had 4 restatements across 41 10-Ks. Three were definitional — Corning/3M pre-NCI vs attributable net income, Best Buy "total capex" vs cash-flow additions. Dropped them instead of banking fake wins. Genuine restatements in this corpus: exactly 1.

**7/**
The app: Ask & Verify (path ribbon + verbatim page proofs + UNVERIFIED_IN_FILINGS refusal), Filing Diff (valid-time diff), Live Ingest (paste a filing → supersede), Benchmark Proof (reads the eval JSON). `make eval` reruns every number.

Built on HydraDB graph-node (Bolt) + SelfGraph, Neon/pgvector for the fair vector baseline, DeepSeek for QA/judging, Next.js 16.
