import asyncio, json, os, re, sys
from collections import defaultdict
from pathlib import Path
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parents[1]; load_dotenv(ROOT/".env")
import psycopg
from openai import AsyncOpenAI

PROMPT = """You compare two excerpts from two SEC 10-K filings of the same company (an earlier filing A and a later filing B).
Both report fiscal year <YEAR> among other years.
Report ONLY line items where the value shown for fiscal <YEAR> DIFFERS between A and B, or where a line item present in A is absent in B (and vice versa).
Ignore differences caused by different row labels (e.g. 'net income' vs 'net income attributable to...') — match the same accounting line item only.
Return ONLY JSON: {"differences":[{"line_item":"...", "value_in_A":<number>, "value_in_B":<number>, "note":"..."}]}
If there are no real differences return {"differences":[]}."""

async def main():
    conn=psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    rows=json.load(open(ROOT/"data/financebench/financebench_open_source.jsonl"))
    docs={r["doc_name"]:{"company":r["company"],"period":int(r["doc_period"])} for r in rows if r["doc_type"]=="10k"}
    have={r[0] for r in conn.execute("select distinct doc_name from passages").fetchall()}
    byc=defaultdict(list)
    for d,v in docs.items():
        if d in have: byc[v["company"]].append((v["period"], d))
    pairs=[]
    for c,l in byc.items():
        l=sorted(l)
        for i in range(len(l)):
            for j in range(i+1,len(l)):
                y0,d0=l[i]; y1,d1=l[j]
                # overlap years: covered by d1 = y1, y1-1, y1-2
                overlaps=[y for y in range(y1-2, y1+1) if y==y0 or (y0<=y and y0>=y1-2)]
                # earlier filing covers y0, y0-1, y0-2; later covers y1, y1-1, y1-2
                covA={y0,y0-1,y0-2}; covB={y1,y1-1,y1-2}
                ov=sorted(covA & covB)
                if ov: pairs.append((c,d0,d1,ov))
    print("overlapping filing pairs:", [(c,b,ov) for c,a,b,ov in pairs], flush=True)

    def stmt_pages(doc):
        hdr=re.compile(r"consolidated\s+(statements?|balance)|statements of (operations|income|earnings|financial position)", re.I)
        out={}
        for pid,pg,txt in conn.execute("SELECT id,page_num,text FROM passages WHERE doc_name=%s ORDER BY page_num",(doc,)):
            if hdr.search(txt[:420]): out.setdefault(pg,[]).append(txt)
        return {pg:" ".join(v)[:6000] for pg,v in sorted(out.items())[:3]}

    client=AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com", timeout=180)
    sem=asyncio.Semaphore(4)
    async def cmp(c,dA,dB,ov):
        pA, pB = stmt_pages(dA), stmt_pages(dB)
        bodyA="\n\n".join(f"[A p{pg}]\n{t}" for pg,t in pA.items())
        bodyB="\n\n".join(f"[B p{pg}]\n{t}" for pg,t in pB.items())
        out=[]
        for y in ov:
            async with sem:
                try:
                    r=await client.chat.completions.create(model=os.environ.get("EVAL_MODEL","deepseek-flash"), temperature=0, max_tokens=1200,
                        extra_body={"thinking":{"type":"disabled"},"response_format":{"type":"json_object"}},
                        messages=[{"role":"system","content":PROMPT.replace("<YEAR>",str(y))},
                                  {"role":"user","content":f"Company: {c}\nFiling A: {dA} (FY{docs[dA]['period']})\nFiling B: {dB} (FY{docs[dB]['period']})\n\n{bodyA}\n\n----- FILING B -----\n\n{bodyB}"}])
                    d=json.loads(r.choices[0].message.content)
                    for x in d.get("differences",[]): x.update({"company":c,"year":y,"docA":dA,"docB":dB})
                    out.extend(d.get("differences",[]))
                except Exception as e:
                    print("ERR",c,dA,dB,y,repr(e)[:150], flush=True)
        return out
    res=[]
    for c,dA,dB,ov in pairs:
        r=await cmp(c,dA,dB,ov); res.extend(r)
        print(f"{c} {dA} vs {dB} ov={ov}: {len(r)} diffs", flush=True)
        for x in r: print("   ", json.dumps(x)[:300], flush=True)
    (ROOT/"data/financebench/temporal_statement_diffs.json").write_text(json.dumps(res, indent=1))
asyncio.run(main())
