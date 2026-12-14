Four pieces of friction hit while building a ~45k-node graph (61 filings → 32k Passage entities + metric slots) on `selfgraph 0.3.1.dev0` (commit `c727aca6`), Python 3.13, backed by HydraDB `graph-node` v0.5.0 over Bolt. All reproducible.

### 1. `entities.iterate(type="Company")` takes >60 s on a 45k-node graph; `entities.get()` is 3 ms
```python
t = time.time()
async for e in g.entities.iterate(type="Company"):
    print(e.name); break
# -> first entity after 60.8 s (one Company out of 32)
await g.entities.get("company:3m")   # -> 3 ms
```
`iterate(type=…)` looks like the documented way to read a type, but it appears to scan the whole namespace. At 45k nodes it is unusable for lookups that should be 32 point gets. Either an index on type or a doc note ("use `entities.get(id)` when you know the id") would save a lot of time.

### 2. `neighbors(types=[...])` returns 0 neighbours for entity types
```python
a = await g.neighbors("filing:3m-2018-10k", direction="out", limit=5)
# a.neighbors -> 5 items, entity.type == 'Passage' for all of them

b = await g.neighbors("filing:3m-2018-10k", direction="out", limit=5, types=["Passage"])
# b.neighbors -> 0
```
Same with `types=["Filing"]` on a Company with `FILED` out-edges. Either `types` filters something else (relation types? schema aliases?) or it is broken for entity types — the distinction isn't documented.

### 3. `retrieve(query=…, entity_ids=…)` are mutually exclusive
```python
await g.retrieve("what is x", entity_ids=["filing:3m-2018-10k"])
# ValidationError: pass a query or entity_ids, not both
```
The docstring says "give this or entity_ids" which reads as either-or-optional; the error is fine, just consider saying "mutually exclusive" in the docs/type overloads. (I wanted query + scope, which seems like the natural call for graph-scoped retrieval.)

### 4. Schema entities as bare strings fail validation
```python
SelfGraph(store=…, schema={"entities": ["Company", "Filing"], "relations": ["FILED"]})
# ValidationError: entities[2]: expected object
# works: {"entities": [{"name": "Company"}, {"name": "Filing"}], …}
```
Cheap to document, easy to trip on when hand-writing a schema.

### 5. Bulk ingest throughput / query timeout on HydraDB (FYI)
`insert.facts` for one filing's 604 entities + 605 relations took 7 s as the first filing. By filing 27 (~15k entities) one call exceeded the 30 s default `cypher_timeout` and the node terminated it (`Neo.ClientError.Transaction.Terminated … client_query_runtime exceeded query timeout after 29999 ms`). Fix on my side: `cypher_timeout=240`, batches of 220, resumable ingest — 32,092 passages then ingested in 720 s. Worth a sentence in the HydraDB backend page about batching / timeout for large bulk loads.

---

**Context:** FilingDiff — SEC filings as a temporally versioned graph, built for the HydraDB hackathon. If useful I'm happy to open a PR for the doc strings (items 3 and 4) or a failing test for item 2.
