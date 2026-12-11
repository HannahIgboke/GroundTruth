"""Opening the Relate store and writing to it in batches.

Groundtruth keeps the whole project graph in ONE Relate single-file store
(`*.rl`): code, git history, decisions, people and conventions. The file is
committed next to the code, so the graph travels with the repo.

New stores are created with Relate's JSON snapshot codec. JSON is the codec
Relate's browser (wasm32) build reads, so the same file can be opened in a
page once bundle loading ships in the published npm package, and it keeps the
committed file friendly to inspection.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterable, Iterator

import relate

# Every Groundtruth node carries the :GT label and a unique `id`, so any node
# can be found with one indexed lookup regardless of its layer.
SCHEMA = [
    "CREATE CONSTRAINT gt_id IF NOT EXISTS FOR (n:GT) REQUIRE n.id IS UNIQUE",
    "CREATE INDEX fn_name IF NOT EXISTS FOR (n:Function) ON (n.name)",
    "CREATE INDEX file_path IF NOT EXISTS FOR (n:File) ON (n.path)",
    "CREATE INDEX pkg_name IF NOT EXISTS FOR (n:Package) ON (n.name)",
]

BATCH = 5000


def default_store() -> str:
    return os.environ.get("GROUNDTRUTH_STORE", ".groundtruth/graph.rl")


@contextmanager
def open_store(path: str | None = None, read_only: bool = False) -> Iterator[relate.Connection]:
    """Open a Groundtruth store. Writers get the JSON codec on first creation."""
    path = path or default_store()
    if not read_only:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        os.environ.setdefault("RELATE_SNAPSHOT_FORMAT", "json")
    conn = relate.connect(path, read_only=read_only)
    try:
        if not read_only:
            for stmt in SCHEMA:
                conn.execute(stmt)
        yield conn
    finally:
        conn.close()


def batched(rows: list, size: int = BATCH) -> Iterable[list]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def merge_nodes(conn, label: str, rows: list[dict]) -> int:
    """MERGE nodes by id and set their properties. `label` may be 'A:B'."""
    if not rows:
        return 0
    q = f"UNWIND $rows AS r MERGE (n:GT:{label} {{id: r.id}}) SET n += r"
    for chunk in batched(rows):
        conn.execute(q, {"rows": chunk})
    return len(rows)


def merge_rels(conn, rel: str, rows: list[dict]) -> int:
    """MERGE relationships between existing nodes. rows: {src, dst, props?}."""
    if not rows:
        return 0
    q = (
        "UNWIND $rows AS r "
        "MATCH (a:GT {id: r.src}) MATCH (b:GT {id: r.dst}) "
        f"MERGE (a)-[x:{rel}]->(b) SET x += coalesce(r.props, {{}})"
    )
    for chunk in batched(rows):
        conn.execute(q, {"rows": chunk})
    return len(rows)


def rows(cursor) -> list[dict]:
    return [r.data() for r in cursor]
