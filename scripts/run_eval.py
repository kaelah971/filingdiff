"""FilingDiff evaluation harness — FinanceBench 4-arm head-to-head.

Arms
  arm1_vector_flat      : dense top-8 over all 32k chunks (global pgvector)
  arm2_vector_filtered  : dense top-8 restricted to regex-parsed company/year/form metadata
  arm3_filingdiff_graph : HydraDB/SelfGraph traversal (Company->Filing->Passage) scoping,
                          hybrid (dense+FTS RRF) ranking inside the graph scope,
                          resolved temporal facts injected, explicit refusal boundary
  arm4_ablate_graph     : same hybrid ranking as arm3 but WITHOUT graph scoping (global)
"""
import argparse, asyncio, json, os, re, sys, time, uuid
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
import psycopg
from openai import AsyncOpenAI
from selfgraph import SelfGraph
from graph_common import make_store, company_id, filing_id  # noqa

DATA = ROOT / "data/financebench"
EMB_MODEL = "BAAI/bge-small-en-v1.5"
EVAL_MODEL = os.getenv("EVAL_MODEL", "deepseek-flash")
PRICE_IN = float(os.getenv("PRICE_IN_PER_M", "0.14"))    # USD / 1M prompt tokens (edit .env if pricing differs)
PRICE_OUT = float(os.getenv("PRICE_OUT_PER_M", "0.28"))  # USD / 1M completion tokens
TOP_K = 8

SYSTEM_PROMPT = (
    "You are a financial verification assistant. Answer the user's question strictly "
    "using ONLY the provided SEC filing passages. Cite passage numbers like [1], [2]. "
    "If the provided passages do not contain enough evidence to answer accurately, "
    "respond exactly with: UNVERIFIED_IN_FILINGS."
)
JUDGE_PROMPT = (
    "You grade answers to a financial question.\n"
    "Question: {q}\nGold answer: {gold}\nPredicted answer: {pred}\n\n"
    "Does the Predicted answer match the Gold answer factually and numerically? "
    "Allow rounding within 1% and unit equivalence ($1.2B vs $1,200M). "
    "Ignore extra explanation when the key figure or claim matches. "
    "If the Predicted answer is UNVERIFIED_IN_FILINGS, refuses, or gives a different figure/claim, answer NO.\n"
    "Reply only YES or NO."
)


# ----------------------------------------------------------------------------- scope parsing
def parse_scope(question: str, companies: list[str]):
    ql = question.lower()
    matched = [c for c in companies if c.lower() in ql]
    # normalise "&" / "and" variants
    if not matched:
        ql2 = ql.replace("&", "and")
        matched = [c for c in companies if c.lower().replace("&", "and") in ql2]
    years = set()
    for y in re.findall(r"\bfy\s*'?(\d{4})\b", ql):
        years.add(int(y))
    for short in re.findall(r"\bfy\s*'?(\d{2})\b", ql):
        years.add(2000 + int(short))
    for y in re.findall(r"(?<![a-z0-9])((?:19|20)\d{2})(?![0-9])", ql):
        years.add(int(y))
    forms = []
    if re.search(r"10[\s-]?k\b|annual report", ql): forms.append("10-K")
    if re.search(r"10[\s-]?q\b|quarterly report", ql): forms.append("10-Q")
    if re.search(r"8[\s-]?k\b", ql): forms.append("8-K")
    return matched, sorted(years), forms


def rrf(rankings, k=60):
    score = defaultdict(float)
    for r in rankings:
        for i, pid in enumerate(r):
            score[pid] += 1.0 / (k + i + 1)
    return sorted(score, key=score.get, reverse=True)


class Harness:
    def __init__(self):
        self._conn = None
        self.llm = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"), timeout=120)
        self._emb = None
        self.qvec_cache = {}

    # Neon (serverless) closes idle connections; reopen once and retry instead of 500-ing.
    @property
    def conn(self):
        if getattr(self, "_conn", None) is None or self._conn.closed:
            self._conn = psycopg.connect(
                os.environ["DATABASE_URL"], connect_timeout=30, autocommit=True,
                keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=5)
        return self._conn

    def db(self, fn):
        for attempt in range(2):
            try:
                return fn(self.conn)
            except psycopg.OperationalError:
                try: self._conn.close()
                except Exception: pass
                self._conn = None
                if attempt == 1: raise
        return None

    def execute(self, sql, params=()):
        return self.db(lambda c: c.execute(sql, params))

    def embed_query(self, q):
        if q in self.qvec_cache: return self.qvec_cache[q]
        if self._emb is None:
            from fastembed import TextEmbedding
            self._emb = TextEmbedding(model_name=EMB_MODEL)
        v = next(iter(self._emb.embed([q]))).tolist()
        self.qvec_cache[q] = v
        return v

    def qvec_lit(self, q):
        return "[" + ",".join(f"{x:.6f}" for x in self.embed_query(q)) + "]"

    # ---- SQL helpers ---------------------------------------------------------
    def _rows(self, sql, params):
        def run(c):
            with c.cursor() as cur:
                cur.execute(sql, params)
                cols = [d.name for d in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]
        return self.db(run)

    def dense(self, q, where="", params=(), limit=TOP_K, cand_ids=None):
        qv = self.qvec_lit(q)
        if cand_ids is not None:
            if not cand_ids: return []
            rows = self._rows(
                "SELECT p.id, p.doc_name, p.page_num, p.text, (e.embedding <=> %s::vector) AS dist "
                "FROM passages p JOIN passage_embeddings e ON e.id=p.id "
                "WHERE p.id = ANY(%s) ORDER BY dist LIMIT %s", (qv, list(cand_ids), limit))
        else:
            rows = self._rows(
                "SELECT p.id, p.doc_name, p.page_num, p.text, (e.embedding <=> %s::vector) AS dist "
                "FROM passages p JOIN passage_embeddings e ON e.id=p.id "
                f"{where} ORDER BY dist LIMIT %s", (qv, *params, limit))
        return rows

    def lexical(self, q, limit=TOP_K, cand_ids=None):
        if cand_ids is not None:
            if not cand_ids: return []
            rows = self._rows(
                "SELECT p.id, p.doc_name, p.page_num, p.text, ts_rank_cd(p.tsv, plainto_tsquery('english', %s)) AS score "
                "FROM passages p WHERE p.id = ANY(%s) AND p.tsv @@ plainto_tsquery('english', %s) "
                "ORDER BY score DESC LIMIT %s", (q, list(cand_ids), q, limit))
        else:
            rows = self._rows(
                "SELECT p.id, p.doc_name, p.page_num, p.text, ts_rank_cd(p.tsv, plainto_tsquery('english', %s)) AS score "
                "FROM passages p WHERE p.tsv @@ plainto_tsquery('english', %s) "
                "ORDER BY score DESC LIMIT %s", (q, q, limit))
        return rows

    def hybrid(self, q, cand_ids=None, limit=TOP_K):
        d = self.dense(q, limit=30, cand_ids=cand_ids)
        l = self.lexical(q, limit=30, cand_ids=cand_ids)
        by_id = {r["id"]: r for r in d + l}
        order = rrf([[r["id"] for r in d], [r["id"] for r in l]])[:limit]
        return [by_id[i] for i in order if i in by_id]

    # ---- arms ---------------------------------------------------------------
    def arm1(self, q, scope):
        return self.dense(q, limit=TOP_K), {"scope": "global"}

    def arm2(self, q, scope):
        comp, years, forms = scope
        clauses, params = [], []
        if comp:
            clauses.append("p.company = ANY(%s)"); params.append(comp)
        if years:
            clauses.append("p.fiscal_year = ANY(%s)"); params.append(years)
        if forms:
            clauses.append("p.form_type = ANY(%s)"); params.append(forms)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        note = "metadata_filter"
        rows = self.dense(q, where=where, params=tuple(params), limit=TOP_K)
        if not rows and clauses:
            # standard fallback: relax year/form, keep company
            rows = self.dense(q, where="WHERE p.company = ANY(%s)", params=(comp,), limit=TOP_K) if comp else []
            note = "fallback_company_only"
            if not rows:
                rows = self.dense(q, limit=TOP_K); note = "fallback_global"
        return rows, {"scope": note, "where": where, "params": [str(p) for p in params]}

    def arm4(self, q, scope):
        return self.hybrid(q, cand_ids=None), {"scope": "global_hybrid_ablated"}

    # ---- graph arm ----------------------------------------------------------
    async def graph_filings(self, g, company):
        cid = company_id(company)
        try:
            res = await g.neighbors(cid, direction="out", limit=200)
        except Exception:
            return []
        out, seen = [], set()
        for n in res.neighbors:
            e = n.entity
            if e.type == "Filing" and e.id not in seen:
                seen.add(e.id); out.append(e)
        return out

    async def graph_passage_ids(self, g, fid):
        res = await g.neighbors(fid, direction="out", limit=3000)
        out = []
        for n in res.neighbors:
            e = n.entity
            if e.type == "Passage":
                pr = e.properties or {}
                out.append(f"{pr.get('doc_name')}:p{pr.get('page_num')}:c{pr.get('chunk_idx')}")
        return out

    async def resolve_facts(self, g, company, question, as_of=None):
        """Resolved temporal state: MetricSlot -> HAS_VALUE (max_count=1, supersede) -> MetricValue."""
        facts = []
        try:
            cid = company_id(company)
            res = await g.neighbors(cid, direction="out", limit=300, as_of=as_of)
            slots = [n.entity for n in res.neighbors if n.entity.type == "MetricSlot"]
        except Exception:
            return []
        ql = question.lower()
        syn = {
            "cash_from_operations": ["cash from operations", "cash from operating", "operating cash flow", "operating activities", "cash provided by operating"],
            "net_income": ["net income", "net earnings", "net profit", "profit"],
            "operating_income": ["operating income", "operating profit", "income from operations"],
            "revenue": ["revenue", "revenues", "net sales", "sales"],
            "capex": ["capital expenditure", "capital expenditures", "capex", "purchases of property"],
            "rnd_expense": ["r&d", "research and development", "research & development"],
            "diluted_eps": ["diluted eps", "diluted earnings per share", "earnings per share", "eps"],
            "total_assets": ["total assets"],
            "total_liabilities": ["total liabilities"],
            "long_term_debt": ["long-term debt", "long term debt"],
            "diluted_shares": ["diluted shares", "diluted weighted"],
            "cost_of_sales": ["cost of sales", "cost of revenue", "cost of goods"],
            "gross_profit": ["gross profit", "gross margin"],
            "accounts_receivable": ["accounts receivable"],
            "cash_and_equivalents": ["cash and cash equivalents", "cash and equivalents"],
            "inventory": ["inventories", "inventory"],
        }
        for s in slots:
            metric = str(s.properties.get("metric", "")).lower()
            period = str(s.properties.get("period", "")).lower()
            terms = [metric.replace("_", " ")] + syn.get(metric, [])
            if metric and any(t in ql for t in terms):
                yr = re.search(r"(20\d{2})", period)
                if period and yr and not re.search(rf"(?<![0-9]){yr.group(1)}(?![0-9])", ql):
                    continue
                try:
                    vr = await g.neighbors(s.id, direction="out", limit=10, as_of=as_of)
                    for n in vr.neighbors:
                        e = n.entity
                        if e.type == "MetricValue":
                            facts.append({"slot": s.name, "metric": metric, "period": s.properties.get("period"),
                                          "value": e.properties.get("value"), "unit": e.properties.get("unit"),
                                          "source_doc": e.properties.get("source_doc"),
                                          "source_page": e.properties.get("source_page"),
                                          "superseded": e.properties.get("superseded_values")})
                except Exception:
                    pass
        return facts

    async def graph_companies(self, g):
        if getattr(self, "_gcomp", None) is None:
            out = []
            for name in getattr(self, "company_names", []):
                try:
                    e = await g.entities.get(company_id(name))
                    out.append((e.name, [e.name] + list(e.aliases or [])))
                except Exception:
                    out.append((name, [name]))
            self._gcomp = out
        return self._gcomp

    async def resolve_company_graph(self, g, question):
        ql = question.lower()
        for name, names in await self.graph_companies(g):
            # longest aliases first so 'Coca Cola' / 'American Water' win over shorter ones
            for a in sorted(names, key=len, reverse=True):
                if re.search(rf"(?<![a-z0-9]){re.escape(a.lower())}(?![a-z0-9])", ql):
                    return name, a
        return None, None

    async def fact_source_rows(self, facts):
        out = []
        for f in facts or []:
            doc, pg = f.get("source_doc"), f.get("source_page")
            if not doc or pg is None: continue
            rows = self._rows("SELECT id, doc_name, page_num, text FROM passages WHERE doc_name=%s AND page_num=%s ORDER BY chunk_idx LIMIT 1",
                              (doc, int(pg)))
            for r in rows: r["_from_fact"] = True
            out.extend(rows)
        return out

    async def arm3(self, g, q, scope, as_of=None):
        comp, years, forms = scope
        resolved_alias = None
        if not comp:
            gc, ga = await self.resolve_company_graph(g, q)
            if gc:
                comp = [gc]; resolved_alias = ga
        if not comp:
            return self.hybrid(q, cand_ids=None), {"scope": "graph_no_company_fallback_global", "path": "GLOBAL (no company resolved)"}
        company = comp[0]
        filings = await self.graph_filings(g, company)
        sel = filings
        if forms:
            f2 = [f for f in sel if str(f.properties.get("form_type")) in forms]
            if f2: sel = f2
        year_note = ""
        if years and sel:
            exact = [f for f in sel if f.properties.get("fiscal_year") in years]
            if exact:
                sel = exact
            else:
                later = sorted([f for f in sel if (f.properties.get("fiscal_year") or 0) >= min(years)],
                               key=lambda f: f.properties.get("fiscal_year") or 0)
                if later:
                    sel = [later[0]]; year_note = "comparative_year"
                else:
                    year_note = "year_not_found"
        if not sel:
            return self.hybrid(q, cand_ids=None), {"scope": "graph_no_filing_fallback_global", "path": "GLOBAL"}
        cand_ids = []
        for f in sel:
            cand_ids.extend(await self.graph_passage_ids(g, f.id))
        docs = sorted({f.name for f in sel})
        path = f"Company({company}) -[:FILED]-> Filing({', '.join(docs)}) -[:HAS_PASSAGE]-> {len(cand_ids)} passages"
        if not cand_ids:
            return self.hybrid(q, cand_ids=None), {"scope": "graph_no_passages_fallback_global", "path": path}
        rows = self.hybrid(q, cand_ids=cand_ids)
        facts = await self.resolve_facts(g, company, q, as_of=as_of)
        if facts:
            frows = await self.fact_source_rows(facts)
            seen = {r["id"] for r in frows}
            rows = frows + [r for r in rows if r["id"] not in seen]
            rows = rows[:TOP_K]
            if frows:
                path += " -> resolved_fact_page(" + frows[0]["doc_name"] + " p." + str(frows[0]["page_num"]) + ")"
        return rows, {"scope": "graph", "path": path, "year_note": year_note, "docs": docs,
                      "candidates": len(cand_ids), "facts": facts, "company": company,
                      "resolved_alias": resolved_alias}

    # ---- generation + judge -------------------------------------------------
    async def generate(self, q, rows, facts=None):
        if not rows and not facts:
            return "UNVERIFIED_IN_FILINGS", 0.0, 0.0, 0, 0
        blocks = []
        for i, r in enumerate(rows, 1):
            blocks.append(f"[{i}] {r['doc_name']} | Page {r['page_num']}\n{r['text']}")
        fact_block = ""
        if facts:
            fl = []
            for f in facts:
                fl.append(f"- {f['slot']}: {f['value']} {f.get('unit') or ''} "
                          f"(source {f.get('source_doc')} p{f.get('source_page')})")
            fact_block = ("\n\nRESOLVED FACTS FROM THE KNOWLEDGE GRAPH (authoritative for the question date; "
                          "the graph has already retired superseded values, so if a fact is listed here use THIS value "
                          "even when another passage shows an older figure):\n" + "\n".join(fl))
        passage_block = "\n\n".join(blocks) if blocks else "(no passages retrieved — answer from the resolved facts above)"
        user = f"Question: {q}{fact_block}\n\nSEC filing passages:\n" + passage_block
        t0 = time.perf_counter()
        resp = await self.llm.chat.completions.create(
            model=EVAL_MODEL, temperature=0, max_tokens=400,
            extra_body={"thinking": {"type": "disabled"}},
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}])
        lat = (time.perf_counter() - t0) * 1000
        ans = (resp.choices[0].message.content or "").strip()
        u = resp.usage
        cost = (u.prompt_tokens / 1e6) * PRICE_IN + (u.completion_tokens / 1e6) * PRICE_OUT if u else 0.0
        return ans, lat, cost, (u.prompt_tokens if u else 0), (u.completion_tokens if u else 0)

    async def judge(self, q, gold, pred):
        if "UNVERIFIED_IN_FILINGS" in pred:
            return False
        try:
            resp = await self.llm.chat.completions.create(
                model=EVAL_MODEL, temperature=0, max_tokens=10,
                extra_body={"thinking": {"type": "disabled"}},
                messages=[{"role": "user", "content": JUDGE_PROMPT.format(q=q, gold=gold, pred=pred)}])
            return (resp.choices[0].message.content or "").strip().upper().startswith("YES")
        except Exception:
            return False


def hit(gold_doc, gold_pages, rows):
    for r in rows:
        if r["doc_name"] == gold_doc and (not gold_pages or r["page_num"] in gold_pages):
            return True
    return False


async def run(args):
    _txt = (DATA / "financebench_open_source.jsonl").read_text().strip()
    rows_q = json.loads(_txt) if _txt.startswith("[") else [json.loads(l) for l in _txt.splitlines()]
    H = Harness()
    have = {r[0] for r in H.execute("select distinct doc_name from passages").fetchall()}
    qs = [r for r in rows_q if r["doc_name"] in have]
    if args.limit: qs = qs[:args.limit]
    companies = sorted({r["company"] for r in rows_q})
    H.company_names = companies
    run_id = args.run_id or f"run-{uuid.uuid4().hex[:8]}"
    H.execute("INSERT INTO eval_runs(run_id, benchmark, meta) VALUES (%s,%s,%s) ON CONFLICT (run_id) DO NOTHING",
                   (run_id, "financebench_open_source", json.dumps({"n": len(qs), "excluded_missing_docs": 150 - len([r for r in rows_q if r['doc_name'] in have]), "model": EVAL_MODEL})))
    print(f"run_id={run_id} questions={len(qs)} excluded={150-len([r for r in rows_q if r['doc_name'] in have])}", flush=True)

    arms = ["arm1_vector_flat", "arm2_vector_filtered", "arm3_filingdiff_graph", "arm4_ablate_graph"]
    if args.arms: arms = [a for a in arms if a.split("_")[0] in args.arms or a in args.arms]

    results = {a: [] for a in arms}
    async with SelfGraph(store=make_store("hydradb"), level="light") as g:
        for qi, row in enumerate(qs):
            q, gold = row["question"], row["answer"]
            gold_doc = row["doc_name"]
            gold_pages = [ev["evidence_page_num"] for ev in row["evidence"] if isinstance(ev, dict) and "evidence_page_num" in ev]
            scope = parse_scope(q, companies)
            for arm in arms:
                t0 = time.perf_counter()
                if arm == "arm1_vector_flat":
                    rows, meta = H.arm1(q, scope)
                elif arm == "arm2_vector_filtered":
                    rows, meta = H.arm2(q, scope)
                elif arm == "arm3_filingdiff_graph":
                    rows, meta = await H.arm3(g, q, scope)
                else:
                    rows, meta = H.arm4(q, scope)
                ret_ms = (time.perf_counter() - t0) * 1000
                ans, llm_ms, cost, ptok, ctok = await H.generate(q, rows, meta.get("facts"))
                ok = await H.judge(q, gold, ans)
                rec = {"qid": row["financebench_id"], "question": q, "gold": gold, "pred": ans, "correct": ok,
                       "hit": hit(gold_doc, gold_pages, rows), "refused": "UNVERIFIED_IN_FILINGS" in ans,
                       "latency_ms": round(ret_ms + llm_ms, 1), "retrieval_ms": round(ret_ms, 1),
                       "cost_usd": round(cost, 6), "prompt_tokens": ptok, "completion_tokens": ctok,
                       "retrieved": [(r["doc_name"], r["page_num"]) for r in rows], "meta": meta}
                results[arm].append(rec)
                with H.conn.cursor() as cur:
                    cur.execute("""INSERT INTO eval_results (run_id, arm, qid, question, gold_answer, pred_answer, correct, hit, refused,
                                   latency_ms, cost_usd, path_trace, raw) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                   ON CONFLICT (run_id, arm, qid) DO UPDATE SET pred_answer=EXCLUDED.pred_answer, correct=EXCLUDED.correct,
                                   hit=EXCLUDED.hit, refused=EXCLUDED.refused, latency_ms=EXCLUDED.latency_ms, cost_usd=EXCLUDED.cost_usd,
                                   raw=EXCLUDED.raw""",
                                (run_id, arm, rec["qid"], q, gold, ans, ok, rec["hit"], rec["refused"], rec["latency_ms"],
                                 rec["cost_usd"], meta.get("path") or meta.get("scope"), json.dumps(rec)))
            if (qi + 1) % 10 == 0:
                print(f"[{qi+1}/{len(qs)}] " + " ".join(f"{a.split('_')[0]}={sum(r['correct'] for r in results[a])/(qi+1):.2f}" for a in arms), flush=True)

    summary = {}
    for arm in arms:
        rs = results[arm]
        n = len(rs) or 1
        lats = sorted(r["latency_ms"] for r in rs)
        summary[arm] = {
            "n": len(rs),
            "evidence_recall_at_8": round(sum(r["hit"] for r in rs) / n, 4),
            "answer_accuracy": round(sum(r["correct"] for r in rs) / n, 4),
            "refusal_rate": round(sum(r["refused"] for r in rs) / n, 4),
            "median_latency_ms": round(lats[len(lats)//2], 1) if lats else None,
            "mean_cost_per_question_usd": round(sum(r["cost_usd"] for r in rs) / n, 6),
        }
    report = {"benchmark": "FinanceBench open_source_150 (open-source subset, docs available)",
              "model": EVAL_MODEL, "embedding_model": EMB_MODEL, "top_k": TOP_K,
              "run_id": run_id, "n_questions": len(qs),
              "excluded_questions_missing_pdf": 150 - len([r for r in rows_q if r["doc_name"] in have]),
              "price_assumption_usd_per_m": {"input": PRICE_IN, "output": PRICE_OUT},
              "summary": summary, "results": results}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--arms", nargs="*")
    ap.add_argument("--run-id")
    ap.add_argument("--output", type=Path, default=ROOT / "results/eval_report.json")
    args = ap.parse_args()
    asyncio.run(run(args))
