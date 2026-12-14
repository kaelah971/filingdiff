import os, pathlib, psycopg
from dotenv import load_dotenv
load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env")
SQL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS passages (
  id TEXT PRIMARY KEY,
  doc_name TEXT NOT NULL,
  company TEXT,
  fiscal_year INT,
  form_type TEXT,
  filing_date TEXT,
  page_num INT,
  chunk_idx INT,
  text TEXT NOT NULL,
  char_len INT,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX IF NOT EXISTS passages_tsv_idx ON passages USING GIN (tsv);
CREATE INDEX IF NOT EXISTS passages_doc_idx ON passages (doc_name);
CREATE INDEX IF NOT EXISTS passages_scope_idx ON passages (company, fiscal_year, form_type);
CREATE TABLE IF NOT EXISTS eval_runs (
  run_id TEXT PRIMARY KEY, created_at TIMESTAMPTZ DEFAULT now(),
  benchmark TEXT, meta JSONB
);
CREATE TABLE IF NOT EXISTS eval_results (
  run_id TEXT NOT NULL, arm TEXT NOT NULL, qid TEXT NOT NULL,
  question TEXT, gold_answer TEXT, pred_answer TEXT,
  correct BOOLEAN, hit BOOLEAN, refused BOOLEAN,
  latency_ms DOUBLE PRECISION, cost_usd DOUBLE PRECISION,
  path_trace TEXT, raw JSONB,
  PRIMARY KEY (run_id, arm, qid)
);
"""
with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=20) as conn:
    conn.execute(SQL)
    conn.commit()
    print("SCHEMA OK")
    # check pgvector version
    print(conn.execute("select extversion from pg_extension where extname='vector'").fetchone())
