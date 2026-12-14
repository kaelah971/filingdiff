import json, os, pathlib, time
from dotenv import load_dotenv
import psycopg
from pgvector.psycopg import register_vector

ROOT = pathlib.Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
DATA = ROOT / "data/financebench"
EMB_MODEL = "BAAI/bge-small-en-v1.5"

def clean(t): return t.replace("\x00", " ").encode("utf-8", "ignore").decode("utf-8", "ignore")

def main():
    t0 = time.time()
    conn = psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS passage_embeddings (id TEXT PRIMARY KEY, embedding vector(384))")
    conn.execute("CREATE INDEX IF NOT EXISTS passages_embedding_hnsw ON passage_embeddings USING hnsw (embedding vector_cosine_ops)")
    conn.commit()
    rows = []
    for line in open(DATA / "parsed_passages.jsonl"):
        p = json.loads(line)
        rows.append((p["id"], p["doc_name"], p["company"], p["fiscal_year"], p["form_type"], p["filing_date"],
                     p["page_num"] - 1, p["page_num"], p["chunk_idx"], clean(p["text"]), len(p["text"])))
    existing = conn.execute("select count(*) from passages").fetchone()[0]
    print("rows:", len(rows), "existing:", existing, flush=True)
    if existing < len(rows):
        with conn.cursor() as cur:
            with cur.copy("COPY passages (id, doc_name, company, fiscal_year, form_type, filing_date, page_num, pdf_page, chunk_idx, text, char_len) FROM STDIN") as cp:
                for r in rows: cp.write_row(r)
        conn.commit()
    print("passages committed:", conn.execute("select count(*) from passages").fetchone()[0], f"{time.time()-t0:.1f}s", flush=True)

    from fastembed import TextEmbedding
    emb = TextEmbedding(model_name=EMB_MODEL)
    have = {r[0] for r in conn.execute("select id from passage_embeddings").fetchall()}
    todo = [(r[0], r[9]) for r in rows if r[0] not in have]
    print("to embed:", len(todo), flush=True)
    B = 512
    for i in range(0, len(todo), B):
        batch = todo[i:i+B]
        vecs = list(emb.embed([t for _, t in batch], batch_size=32))
        with conn.cursor() as cur:
            with cur.copy("COPY passage_embeddings (id, embedding) FROM STDIN") as cp:
                for (pid, _), v in zip(batch, vecs):
                    cp.write_row((pid, "[" + ",".join(f"{x:.6f}" for x in v.tolist()) + "]"))
        conn.commit()
        print(f"  embedded {min(i+B, len(todo))}/{len(todo)} ({time.time()-t0:.0f}s)", flush=True)
    print("embedded total:", conn.execute("select count(*) from passage_embeddings").fetchone()[0], flush=True)
    print(f"DONE {time.time()-t0:.0f}s", flush=True)

if __name__ == "__main__":
    main()
