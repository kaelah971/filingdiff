import os, re, json
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / '.env')
from selfgraph import SelfGraph, HydraDBStore, SQLiteStore

SCHEMA = {
    "entities": [{"name": n} for n in ["Company", "Filing", "Passage", "MetricSlot", "MetricValue", "RiskFactor", "Guidance"]],
    "relations": [
        {"type": "FILED", "from": {"types": ["Company"]}, "to": {"types": ["Filing"]}},
        {"type": "HAS_PASSAGE", "from": {"types": ["Filing"]}, "to": {"types": ["Passage"]}},
        {"type": "HAS_SLOT", "from": {"types": ["Company"]}, "to": {"types": ["MetricSlot"]}},
        {"type": "HAS_VALUE", "from": {"types": ["MetricSlot"], "max_count": 1}, "to": {"types": ["MetricValue"]}},
        {"type": "FROM_PASSAGE", "from": {"types": ["MetricValue"]}, "to": {"types": ["Passage"]}},
    ],
}

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

def company_id(name): return f"company:{slug(name)}"
def filing_id(doc): return f"filing:{slug(doc)}"
def passage_id(doc, page, ci): return f"passage:{slug(doc)}-p{page}-c{ci}"

def make_store(kind=None):
    kind = (kind or os.getenv("GRAPH_STORE", "hydradb")).lower()
    if kind == "sqlite":
        return SQLiteStore(os.getenv("SQLITE_PATH", "data/filingdiff.sqlite"))
    return HydraDBStore(os.getenv("HYDRADB_URI", "bolt://127.0.0.1:7687"),
                        auth=(os.getenv("HYDRADB_USER", "neo4j"), os.getenv("HYDRADB_TOKEN", "local-development-token-32-bytes")))

def open_graph(store=None):
    return SelfGraph(store=store or make_store(), schema=SCHEMA, contradiction="supersede", level="light", cypher_timeout=240.0)
