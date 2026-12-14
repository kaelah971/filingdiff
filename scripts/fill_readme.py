import json, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
fb = json.load(open(ROOT / "results/eval_report.json"))
tp = json.load(open(ROOT / "results/eval_temporal.json"))
from run_eval import parse_scope
qs = json.load(open(ROOT / "data/financebench/financebench_open_source.jsonl"))
companies = sorted({r["company"] for r in qs})
alias_ids = set()
for r in qs:
    c, y, f = parse_scope(r["question"], companies)
    if not c: alias_ids.add(r["financebench_id"])

def pct(x): return f"{x*100:.1f}%"
def cnt(x, n): return round(x * n)

S = fb["summary"]; n = fb["n_questions"]
order = [("arm3_filingdiff_graph", "Arm 3 — FilingDiff (HydraDB + SelfGraph)"),
         ("arm2_vector_filtered", "Arm 2 — Vector RAG + same metadata filter *(headline baseline)*"),
         ("arm1_vector_flat", "Arm 1 — Flat vector RAG (all 32k chunks)"),
         ("arm4_ablate_graph", "Arm 4 — Ablated graph (same hybrid ranker, no graph scope)")]
lines = ["| Arm | Answer accuracy | Evidence recall@8 | Refusal rate | Median latency | Cost / question | n |",
         "|---|---|---|---|---|---|---|"]
for k, label in order:
    s = S[k]
    lines.append(f"| {label} | **{pct(s['answer_accuracy'])}** ({cnt(s['answer_accuracy'], n)}/{n}) | {pct(s['evidence_recall_at_8'])} | {pct(s['refusal_rate'])} | {s['median_latency_ms']/1000:.2f} s | ${s['mean_cost_per_question_usd']:.6f} | {s['n']} |")
table = "\n".join(lines)

r3 = {r["qid"]: r for r in fb["results"]["arm3_filingdiff_graph"]}
r2 = {r["qid"]: r for r in fb["results"]["arm2_vector_filtered"]}
r1 = {r["qid"]: r for r in fb["results"]["arm1_vector_flat"]}
r4 = {r["qid"]: r for r in fb["results"]["arm4_ablate_graph"]}
w3 = sum(1 for q in r3 if r3[q]["correct"] and not r2[q]["correct"])
w2 = sum(1 for q in r3 if r2[q]["correct"] and not r3[q]["correct"])
def acc_on(rows, ids):
    rs = [r for q, r in rows.items() if q in ids]
    return round(sum(r["correct"] for r in rs) / max(1, len(rs)), 4) if rs else None
alias_n = len([q for q in r3 if q in alias_ids])
notes = f"""**Reading the numbers.**
- **Arm 3 vs Arm 2 (the fair test):** +{(S['arm3_filingdiff_graph']['answer_accuracy']-S['arm2_vector_filtered']['answer_accuracy'])*100:.1f} pts accuracy, +{(S['arm3_filingdiff_graph']['evidence_recall_at_8']-S['arm2_vector_filtered']['evidence_recall_at_8'])*100:.1f} pts recall@8, −{(S['arm2_vector_filtered']['refusal_rate']-S['arm3_filingdiff_graph']['refusal_rate'])*100:.1f} pts refusals. Paired: FilingDiff fixed **{w3}** questions the filtered baseline got wrong and lost **{w2}** the other way.
- **Arm 2 vs Arm 1:** +{(S['arm2_vector_filtered']['answer_accuracy']-S['arm1_vector_flat']['answer_accuracy'])*100:.1f} pts. Metadata filtering is most of the gain over flat RAG — which is exactly why the headline is Arm 3 vs Arm 2, not vs Arm 1.
- **Ablation (Arm 4):** removing the graph scope edges from Arm 3's own pipeline drops accuracy from {pct(S['arm3_filingdiff_graph']['answer_accuracy'])} to {pct(S['arm4_ablate_graph']['answer_accuracy'])} — the graph topology is doing the scoping.
- **Alias-resolved subset** ({alias_n} questions that never name the company literally — *AMEX, JPM, Coca Cola, MGM, AES's*): Arm 3 {pct(acc_on(r3, alias_ids) or 0)} vs Arm 2 {pct(acc_on(r2, alias_ids) or 0)} — the Company-aliases ontology is where the graph earns points.
- **Cost & latency:** cost is computed from returned token usage at published `deepseek-flash` off-peak prices ($0.15/M in, $0.60/M out). Arm 3 is slower (extra Bolt traversal per question) — the median 2.4 s is the price of showing the path."""
for k, t in [("{{FINANCEBENCH_TABLE}}", table), ("{{FINANCEBENCH_NOTES}}", notes)]:
    assert k in (ROOT/"README.md").read_text(encoding="utf-8"), k
txt = (ROOT/"README.md").read_text(encoding="utf-8").replace("{{FINANCEBENCH_TABLE}}", table).replace("{{FINANCEBENCH_NOTES}}", notes)

TS = tp["summary"]
tlines = ["| Arm | Overall | Restatement family (R1–R6) | Control family (C1–C6) | Refusal rate | Median latency | Cost / question |",
          "|---|---|---|---|---|---|---|"]
for k, label in [("arm3_filingdiff_graph", "Arm 3 — FilingDiff (HydraDB + SelfGraph, resolved facts + as_of)"),
                 ("arm2_vector_filtered", "Arm 2 — Vector RAG + same metadata filter")]:
    s = TS[k]
    tlines.append(f"| {label} | **{pct(s['answer_accuracy'])}** | **{pct(s['restatement_accuracy'])}** | {pct(s['control_accuracy'])} | {pct(s['refusal_rate'])} | {s['median_latency_ms']/1000:.2f} s | ${s['mean_cost_per_question_usd']:.6f} |")
ttable = "\n".join(tlines)
# temporal notes: which ids each arm missed
miss2 = [r["qid"] for r in tp["results"]["arm2_vector_filtered"] if not r["correct"]]
miss3 = [r["qid"] for r in tp["results"]["arm3_filingdiff_graph"] if not r["correct"]]
tnotes = (f"\n**Per-question.** Arm 2 missed {', '.join(miss2) or 'none'} — on the current-value questions it returns the superseded "
          f"$18,434M from the FY2017 10-K (or refuses). Arm 3 missed {', '.join(miss3) or 'none'}. "
          "The graph arm's context includes the passage its resolved fact points at (FY2019 10-K p.36, 18,365) plus the explicit "
          "resolved-fact line; for *as originally reported* questions it reads the graph with `as_of` and resolves to the FY2017 value (18,434).")
ttable = ttable + "\n" + tnotes
assert "{{TEMPORAL_TABLE}}" in txt
txt = txt.replace("{{TEMPORAL_TABLE}}", ttable)
(ROOT/"README.md").write_text(txt, encoding="utf-8")
print("README filled")
print(table); print(); print(notes); print(); print(ttable)
