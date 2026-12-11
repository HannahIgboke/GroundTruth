"""Decision & convention layer.

Nodes:  (:Decision {title, rationale, status, date, source, recorded_by})
        (:Option {name})            something that was chosen or rejected
        (:Evidence {url, title})    the issue, PR, commit or doc behind it
        (:Convention {text})        a standing team rule or preference
Edges:  (Decision)-[:ABOUT]->(File|Function|Package|Repo)
        (Decision)-[:CHOSE]->(Option)   (Decision)-[:REJECTED]->(Option)
        (Decision)-[:SUPERSEDES]->(Decision)
        (Decision)-[:DECIDED_BY]->(Person)
        (Decision|Convention)-[:BACKED_BY]->(Evidence)
        (Person)-[:PREFERS]->(Convention)-[:APPLIES_TO]->(File|Function|Package|Repo)

Decisions are linked to the *code they constrain*, so a blast-radius walk
over the code layer surfaces them automatically.
"""
from __future__ import annotations

import datetime as dt
import re

from .index_git import person_key
from .resolve import resolve

STATUSES = {"active", "superseded", "proposed", "open"}


def slug(text: str, n: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n].strip("-")


def _ensure_person(conn, name: str) -> str:
    pid = f"person:{person_key(name)}"
    conn.execute("MERGE (p:GT:Person {id: $id}) ON CREATE SET p.name = $name, p.commits = 0, p.bot = false",
                 {"id": pid, "name": name})
    return pid


def _link_targets(conn, src: str, rel: str, targets: list[str]) -> tuple[list[str], list[str]]:
    linked, missing = [], []
    for t in targets or []:
        hits = resolve(conn, t, limit=5)
        if not hits:
            missing.append(t)
            continue
        for h in hits:
            conn.execute(f"MATCH (a:GT {{id: $a}}) MATCH (b:GT {{id: $b}}) MERGE (a)-[:{rel}]->(b)",
                         {"a": src, "b": h["id"]})
            linked.append(h["id"])
    return linked, missing


def _link_evidence(conn, src: str, evidence: list) -> None:
    for ev in evidence or []:
        if isinstance(ev, str):
            ev = {"url": ev}
        conn.execute(
            "MATCH (d:GT {id: $src}) "
            "MERGE (e:GT:Evidence {id: $url}) SET e.url = $url, e.title = coalesce($title, e.title, $url) "
            "MERGE (d)-[:BACKED_BY]->(e)",
            {"src": src, "url": ev["url"], "title": ev.get("title")})


def record_decision(conn, title: str, rationale: str = "", about: list[str] | None = None,
                    chose: list[str] | None = None, rejected: list[str] | None = None,
                    evidence: list | None = None, decided_by: str | None = None,
                    supersedes: str | None = None, status: str = "active", date: str | None = None,
                    source: str = "recorded", recorded_by: str = "human", id: str | None = None) -> dict:
    """Create or update a decision and wire it into the graph."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {sorted(STATUSES)}")
    did = id or f"dec:{slug(title)}"
    date = date or dt.date.today().isoformat()
    conn.execute(
        "MERGE (d:GT:Decision {id: $id}) "
        "SET d.title = $title, d.rationale = $rationale, d.status = $status, d.date = $date, "
        "    d.source = $source, d.recorded_by = $recorded_by",
        {"id": did, "title": title, "rationale": rationale, "status": status, "date": date,
         "source": source, "recorded_by": recorded_by})
    for rel, names in (("CHOSE", chose), ("REJECTED", rejected)):
        for name in names or []:
            conn.execute(
                "MATCH (d:GT {id: $d}) MERGE (o:GT:Option {id: $oid}) SET o.name = $name "
                f"MERGE (d)-[:{rel}]->(o)",
                {"d": did, "oid": f"opt:{slug(name)}", "name": name})
    linked, missing = _link_targets(conn, did, "ABOUT", about or [])
    _link_evidence(conn, did, evidence or [])
    if decided_by:
        pid = _ensure_person(conn, decided_by)
        conn.execute("MATCH (d:GT {id: $d}) MATCH (p:GT {id: $p}) MERGE (d)-[:DECIDED_BY]->(p)", {"d": did, "p": pid})
    superseded = None
    if supersedes:
        old = supersedes if supersedes.startswith("dec:") else f"dec:{slug(supersedes)}"
        res = conn.execute(
            "MATCH (d:GT {id: $d}) MATCH (o:Decision {id: $o}) "
            "MERGE (d)-[:SUPERSEDES]->(o) SET o.status = 'superseded' RETURN o.title AS title",
            {"d": did, "o": old}).fetchall()
        superseded = res[0]["title"] if res else None
        if not res:
            missing.append(f"supersedes:{supersedes}")
    return {"id": did, "title": title, "status": status, "linked": linked, "unresolved": missing,
            "superseded": superseded}


def record_convention(conn, text: str, applies_to: list[str] | None = None, preferred_by: list[str] | None = None,
                      evidence: list | None = None, id: str | None = None, source: str = "recorded") -> dict:
    cid = id or f"conv:{slug(text)}"
    conn.execute("MERGE (c:GT:Convention {id: $id}) SET c.text = $text, c.source = $source",
                 {"id": cid, "text": text, "source": source})
    linked, missing = _link_targets(conn, cid, "APPLIES_TO", applies_to or [])
    for name in preferred_by or []:
        pid = _ensure_person(conn, name)
        conn.execute("MATCH (p:GT {id: $p}) MATCH (c:GT {id: $c}) MERGE (p)-[:PREFERS]->(c)", {"p": pid, "c": cid})
    _link_evidence(conn, cid, evidence or [])
    return {"id": cid, "linked": linked, "unresolved": missing}


def load_seed(conn, path: str) -> dict:
    """Load decisions and conventions from a YAML seed file (in file order)."""
    import yaml
    data = yaml.safe_load(open(path, encoding="utf-8"))
    out = {"decisions": [], "conventions": []}
    for d in data.get("decisions", []):
        out["decisions"].append(record_decision(conn, **d))
    for c in data.get("conventions", []):
        out["conventions"].append(record_convention(conn, **c))
    if data.get("demo"):
        # viewer presets live on the Repo node, so the store carries its own demo
        import json
        conn.execute("MATCH (r:Repo) SET r.demo = $demo", {"demo": json.dumps(data["demo"])})
    return out
