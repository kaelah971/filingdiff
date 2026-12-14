"""Benchmark B — temporal supersession suite. Arm 2 (filtered vector RAG) vs Arm 3 (FilingDiff graph, resolved facts, as_of)."""
import asyncio, json, re, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
from selfgraph import SelfGraph
from run_eval import Harness, parse_scope, EVAL_MODEL, TOP_K
from graph_common import make_store

async def main():
    suite = json.load(open(ROOT / "data/financebench/temporal_suite.json"))
    rows_all = json.load(open(ROOT / "data/financebench/financebench_open_source.jsonl"))
    companies = sorted({r["company"] for r in rows_all})
    H = Harness()
    results = {"arm2_vector_filtered": [], "arm3_filingdiff_graph": []}
    async with SelfGraph(store=make_store("hydradb"), level="light", cypher_timeout=240) as g:
        for item in suite:
            q = item["question"]; gold = item["answer"]
            scope = parse_scope(q, companies)
            if item.get("company") and item["company"] not in scope[0]:
                scope = ([item["company"]], scope[1], scope[2])
            as_of = None
            if "originally" in q.lower():
                y = re.search(r"(20\d{2})", q)
                if y: as_of = f"{int(y.group(1))+1}-12-31"
            for arm in results:
                t0 = time.perf_counter()
                if arm == "arm2_vector_filtered":
                    rows, meta = H.arm2(q, scope)
                else:
                    rows, meta = await H.arm3(g, q, scope, as_of=as_of)
                ret = (time.perf_counter() - t0) * 1000
                ans, llm_ms, cost, pt, ct = await H.generate(q, rows, meta.get("facts"))
                ok = await H.judge(q, gold, ans)
                results[arm].append({"qid": item["id"], "family": item["family"], "question": q, "gold": gold, "pred": ans,
                                     "correct": ok, "refused": "UNVERIFIED_IN_FILINGS" in ans, "as_of": as_of,
                                     "latency_ms": round(ret + llm_ms, 1), "cost_usd": round(cost, 6),
                                     "facts": meta.get("facts"), "path": meta.get("path"), "scope": meta.get("scope"),
                                     "retrieved": [(r["doc_name"], r["page_num"]) for r in rows][:8]})
                print(f"{item['id']} {arm.split('_')[0]} {'OK ' if ok else 'x  '} {ans[:110].replace(chr(10),' ')}", flush=True)
    summary = {}
    for arm, rs in results.items():
        n = len(rs); lats = sorted(r["latency_ms"] for r in rs)
        summary[arm] = {"n": n, "answer_accuracy": round(sum(r["correct"] for r in rs) / n, 4),
                        "refusal_rate": round(sum(r["refused"] for r in rs) / n, 4),
                        "median_latency_ms": round(lats[n // 2], 1),
                        "mean_cost_per_question_usd": round(sum(r["cost_usd"] for r in rs) / n, 6),
                        "restatement_accuracy": round(sum(r["correct"] for r in rs if r["family"] == "restatement") / max(1, sum(1 for r in rs if r["family"] == "restatement")), 4),
                        "control_accuracy": round(sum(r["correct"] for r in rs if r["family"] == "control") / max(1, sum(1 for r in rs if r["family"] == "control")), 4)}
    out = {"benchmark": "Temporal supersession suite (constructed from verified cross-filing restatement + unchanged controls)",
           "model": EVAL_MODEL, "top_k": TOP_K, "n_questions": len(suite), "summary": summary, "results": results,
           "caveat": "Only one genuine restated line item was found across 41 10-Ks of 12 multi-filing companies (statement-metric extraction + manual verification); the restatement family probes that fact from both time directions."}
    (ROOT / "results/eval_temporal.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(summary, indent=1))

asyncio.run(main())
