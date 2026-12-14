import argparse, asyncio, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from graph_common import *

def clean_text(t):
    t = t.replace("\x00", " ")
    return t.encode("utf-8", "ignore").decode("utf-8", "ignore")

def build_facts(rows):
    ents = {}
    rels = []
    seen_company, seen_filing = set(), set()
    for p in rows:
        doc = p["doc_name"]
        cid, fid = company_id(p["company"]), filing_id(doc)
        pid = passage_id(doc, p["page_num"], p["chunk_idx"])
        if cid not in seen_company:
            seen_company.add(cid)
            ents[cid] = {"id": cid, "type": "Company", "name": p["company"], "properties": {"slug": slug(p["company"])}}
        if fid not in seen_filing:
            seen_filing.add(fid)
            ents[fid] = {"id": fid, "type": "Filing", "name": doc,
                         "properties": {"form_type": p["form_type"], "fiscal_year": p["fiscal_year"],
                                        "filing_date": p["filing_date"], "company": p["company"]}}
            rels.append({"from_entity": cid, "type": "FILED", "to_entity": fid})
        ents[pid] = {"id": pid, "type": "Passage", "name": f"{doc} p{p['page_num']}",
                     "properties": {"text": clean_text(p["text"]), "page_num": p["page_num"], "chunk_idx": p["chunk_idx"],
                                    "doc_name": doc}}
        rels.append({"from_entity": fid, "type": "HAS_PASSAGE", "to_entity": pid})
    return {"entities": list(ents.values()), "relations": rels}

async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", default=None)
    ap.add_argument("--store", default=None)
    ap.add_argument("--batch", type=int, default=400)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    rows = [json.loads(l) for l in open(ROOT / "data/financebench/parsed_passages.jsonl")]
    if args.doc: rows = [r for r in rows if r["doc_name"] == args.doc]
    if args.limit: rows = rows[:args.limit]
    docs = sorted({r["doc_name"] for r in rows})
    print(f"docs={len(docs)} passages={len(rows)}", flush=True)
    t0 = time.time()
    async with open_graph(make_store(args.store)) as g:
        done = set()
        if args.resume:
            try:
                async for f in g.entities.iterate(type="Filing"):
                    done.add(f.name)
            except Exception as e:
                print("resume lookup failed:", repr(e)[:200], flush=True)
            print(f"already ingested filings: {len(done)}", flush=True)
        for i, doc in enumerate(docs):
            if doc in done:
                continue
            t1 = time.time()
            drow = [r for r in rows if r["doc_name"] == doc]
            facts = build_facts(drow)
            # chunks
            for j in range(0, len(facts["relations"]), args.batch):
                pass
            # entities and relations must be sent together per chunk to satisfy FK order
            E, R = facts["entities"], facts["relations"]
            # send all entities first in slices, then relations in slices
            ES = args.batch
            for j in range(0, len(E), ES):
                await g.insert.facts({"entities": E[j:j+ES], "relations": []}, source_id=f"ingest-{doc}-{j}")
            for j in range(0, len(R), args.batch):
                await g.insert.facts({"entities": [], "relations": R[j:j+args.batch]}, source_id=f"ingest-{doc}-r{j}")
            print(f"[{i+1}/{len(docs)}] {doc}: ents={len(E)} rels={len(R)} {time.time()-t1:.1f}s (total {time.time()-t0:.0f}s)", flush=True)
    print(f"INGEST DONE {time.time()-t0:.1f}s", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
