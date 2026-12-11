"""Turn whatever a human or an agent types into graph nodes.

Accepts ids (`fn:…`, `file:…`, `pkg:…`, `dec:…`), package names (`requests`),
file paths (`httpie/client.py`, or a unique suffix like `client.py`),
`path::qualname`, qualified names (`Session.update_headers`) and bare
function names (`collect_messages`). Test functions only match when asked
for explicitly, so a bare name resolves to production code first.
"""
from __future__ import annotations

PREFIXES = ("fn:", "file:", "pkg:", "dec:", "person:", "conv:", "opt:", "commit:", "repo:")


def resolve(conn, target: str, limit: int = 10) -> list[dict]:
    t = (target or "").strip()
    if not t:
        return []
    ret = "RETURN n.id AS id, labels(n) AS labels, coalesce(n.qualname, n.path, n.name, n.title, n.text) AS name"

    def q(cypher, **p):
        return [r.data() for r in conn.execute(f"{cypher} {ret} LIMIT {limit}", p)]

    if t.startswith(PREFIXES):
        return q("MATCH (n:GT {id: $t})", t=t)
    if t.lower() in ("repo", "repository", "*", "whole repo"):
        return q("MATCH (n:Repo)")
    hits = q("MATCH (n:Package) WHERE toLower(n.name) = toLower($t)", t=t)
    if hits:
        return hits
    if "::" in t:
        return q("MATCH (n:GT {id: $id})", id=f"fn:{t}")
    if t.endswith(".py") or "/" in t:
        hits = q("MATCH (n:File {path: $t})", t=t)
        return hits or q("MATCH (n:File) WHERE n.path ENDS WITH $s", s="/" + t.lstrip("/"))
    hits = q("MATCH (n:Function) WHERE n.qualname = $t AND n.is_test = false", t=t)
    if hits:
        return hits
    hits = q("MATCH (n:Function) WHERE n.name = $t AND n.is_test = false", t=t)
    if hits:
        return hits
    hits = q("MATCH (n:Function) WHERE n.qualname = $t OR n.name = $t", t=t)
    if hits:
        return hits
    return q("MATCH (n:Decision) WHERE toLower(n.title) CONTAINS toLower($t)", t=t)
