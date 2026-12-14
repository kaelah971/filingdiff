import asyncio, json, sys
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from graph_common import *
from selfgraph import SelfGraph

async def main():
    rows = [json.loads(l) for l in open(ROOT / "data/financebench/parsed_passages.jsonl")]
    docs = defaultdict(int)
    for r in rows: docs[r["doc_name"]] += 1
    store = make_store(sys.argv[1] if len(sys.argv) > 1 else None)
    bad = []
    async with SelfGraph(store=store, level="light", cypher_timeout=240) as g:
        for doc, n in sorted(docs.items()):
            fid = filing_id(doc)
            try:
                p = await g.neighbors(fid, direction="out", limit=3000)
                npass = sum(1 for x in p.neighbors if x.entity.type == "Passage")
                inc = await g.neighbors(fid, direction="in", limit=10)
                filed = any(x.entity.type == "Company" for x in inc.neighbors)
            except Exception as e:
                npass, filed = -1, False
            # passages may come in multiple neighbor relations? count via entity props not possible; compare to expected count
            if not filed or npass < n:
                bad.append((doc, n, npass, filed))
            print(f"{doc}: passages {npass}/{n} filed={filed}", flush=True)
    print("\nBAD:", bad)
    (ROOT / "data/financebench/graph_bad_docs.json").write_text(json.dumps(bad))
asyncio.run(main())
