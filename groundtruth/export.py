"""Export a store for the browser viewer.

The viewer runs Relate's WebAssembly build in the page and rebuilds the graph
in an in-memory database from this export, then answers every question with
the same Cypher the Python side uses (QUERIES travels inside the export).

Why an export and not the .rl file itself: Relate's docs describe
`RelateDb.openBundle(bytes)` for opening a fetched `.rl` file in the browser,
but the published packages (relate-db / @relate/relate-wasm 1.6.0) do not
ship it yet. When they do, the viewer can fetch the committed .rl directly;
the store is already written with the JSON codec the browser build reads.
"""
from __future__ import annotations

import json
import os

from . import __version__
from .queries import DEPTH, QUERIES

# Bulky, low-value properties left out of the browser copy.
SKIP_PROPS = {"emails"}


def export_web(conn, out: str, include_history: bool = False) -> dict:
    """Commits (and their AUTHORED/TOUCHED links) stay in the .rl store but are
    left out of the browser copy by default: the viewer reads ownership from OWNS
    and coupling from CO_CHANGES, which are kept."""
    nodes, rels = [], []
    for r in conn.execute("MATCH (n:GT) RETURN n"):
        n = r["n"]
        labels = [l for l in n.labels if l != "GT"]
        if not include_history and "Commit" in labels:
            continue
        props = {k: v for k, v in dict(n).items() if k not in SKIP_PROPS}
        nodes.append({"labels": labels, "props": props})
    keep = {n["props"]["id"] for n in nodes}
    for r in conn.execute("MATCH (a:GT)-[x]->(b:GT) RETURN a.id AS s, type(x) AS t, b.id AS d, properties(x) AS p"):
        if r["s"] in keep and r["d"] in keep:
            rels.append({"s": r["s"], "t": r["t"], "d": r["d"], "p": r["p"] or {}})
    repo = [n["props"]["name"] for n in nodes if "Repo" in n["labels"]]
    data = {
        "format": "groundtruth-web/1",
        "version": __version__,
        "repo": repo[0] if repo else "",
        "depth": DEPTH,
        "queries": QUERIES,
        "nodes": nodes,
        "rels": rels,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), default=str, ensure_ascii=False)
    return {"nodes": len(nodes), "relationships": len(rels), "bytes": os.path.getsize(out)}
