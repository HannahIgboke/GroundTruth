"""The questions Groundtruth answers, as Cypher over one Relate store.

The Cypher lives in QUERIES so the browser viewer runs the *same* statements
against Relate's WebAssembly build (they are exported with the graph).
"""
from __future__ import annotations

import re

from .index_code import is_test_path
from .resolve import resolve

DEPTH = 6

QUERIES = {
    # 1. what the target *is* in code terms: the functions it stands for
    "seed_functions": """
MATCH (s:GT) WHERE s.id IN $ids
OPTIONAL MATCH (s)<-[:USES]-(u:Function)
OPTIONAL MATCH (s)-[:DEFINES]->(d:Function)
WITH s, collect(DISTINCT u) + collect(DISTINCT d) + CASE WHEN s:Function THEN [s] ELSE [] END AS fs
UNWIND fs AS f
RETURN DISTINCT f.id AS id, f.qualname AS qualname, f.path AS path, f.is_test AS is_test""",

    # 2. blast radius, one level at a time: the callers of the current frontier
    #    that have not been seen yet. Run up to DEPTH times; the level a function
    #    first appears at is its distance. (A single CALLS*1..6 path query gives
    #    the same answer but explodes on large graphs: every path is enumerated.)
    "callers": """
MATCH (x:Function)-[:CALLS]->(f:Function)
WHERE f.id IN $frontier AND NOT x.id IN $seen
RETURN DISTINCT x.id AS id, x.qualname AS qualname, x.path AS path, x.is_test AS is_test""",

    # 3. who to ask: main contributors of the files being changed
    "owners": """
MATCH (p:Person)-[o:OWNS]->(f:File) WHERE f.path IN $paths AND p.bot = false
WITH p, sum(o.commits) AS commits, collect(f.path) AS files, max(o.share) AS top_share, max(o.last) AS last_commit
WHERE commits >= 2
RETURN p.name AS name, commits, files, top_share, last_commit
ORDER BY commits DESC LIMIT 5""",

    # 4. hidden coupling: files that change together but are not in the call graph
    "co_changes": """
MATCH (a:File)-[c:CO_CHANGES]-(b:File)
WHERE a.path IN $paths AND NOT b.path IN $paths AND NOT b.path IN $impacted_paths
RETURN DISTINCT b.path AS path, a.path AS with_file, c.count AS times, c.ratio AS ratio
ORDER BY times DESC LIMIT 8""",

    # 5. decisions that constrain the target, its files, or the packages it uses
    "decisions": """
MATCH (d:Decision)-[:ABOUT]->(t:GT) WHERE t.id IN $scope
WITH DISTINCT d
RETURN d.id AS id, d.title AS title, d.status AS status, d.date AS date, d.rationale AS rationale,
       d.source AS source, d.recorded_by AS recorded_by,
       [(d)-[:CHOSE]->(o) | o.name] AS chose,
       [(d)-[:REJECTED]->(o) | o.name] AS rejected,
       [(d)-[:DECIDED_BY]->(p) | p.name] AS decided_by,
       [(d)-[:BACKED_BY]->(e) | e.url] AS evidence,
       [(d)-[:SUPERSEDES]->(o) | o.title] AS supersedes,
       [(n)-[:SUPERSEDES]->(d) | n.title] AS superseded_by,
       [(d)-[:ABOUT]->(t) | coalesce(t.qualname, t.path, t.name)] AS about
ORDER BY d.status, d.date DESC""",

    # 6. conventions that apply here or repo-wide, and who holds them
    "conventions": """
MATCH (c:Convention)-[:APPLIES_TO]->(t:GT) WHERE t.id IN $scope OR t:Repo
WITH DISTINCT c
RETURN c.id AS id, c.text AS text,
       [(p)-[:PREFERS]->(c) | p.name] AS preferred_by,
       [(c)-[:BACKED_BY]->(e) | e.url] AS evidence""",

    # 7. the packages the seed functions depend on (pulls in package decisions)
    "seed_packages": """
MATCH (f:Function)-[:USES]->(p:Package) WHERE f.id IN $fids
RETURN DISTINCT p.id AS id, p.name AS name""",

    # 8. "why": decisions matching a topic, with their full supersede chain
    "why": """
MATCH (d:Decision)
WHERE toLower(d.title) CONTAINS $q OR toLower(coalesce(d.rationale,'')) CONTAINS $q
   OR any(o IN [(d)-[:CHOSE|REJECTED]->(x) | toLower(x.name)] WHERE o CONTAINS $q)
   OR any(t IN [(d)-[:ABOUT]->(x) | toLower(coalesce(x.qualname, x.path, x.name))] WHERE t CONTAINS $q)
RETURN d.id AS id, d.title AS title, d.status AS status, d.date AS date, d.rationale AS rationale,
       [(d)-[:CHOSE]->(o) | o.name] AS chose,
       [(d)-[:REJECTED]->(o) | o.name] AS rejected,
       [(d)-[:DECIDED_BY]->(p) | p.name] AS decided_by,
       [(d)-[:BACKED_BY]->(e) | e.url] AS evidence,
       [(d)-[:SUPERSEDES]->(o) | o.title] AS supersedes,
       [(n)-[:SUPERSEDES]->(d) | n.title] AS superseded_by,
       [(d)-[:ABOUT]->(t) | coalesce(t.qualname, t.path, t.name)] AS about
ORDER BY d.status, d.date DESC""",

    "overview": """
MATCH (n:GT) WITH labels(n) AS ls
UNWIND ls AS l WITH l WHERE l <> 'GT'
RETURN l AS label, count(*) AS count ORDER BY count DESC""",
}

STOP = {"a", "an", "the", "of", "to", "by", "for", "with", "in", "on", "and", "or", "as", "at", "be", "it",
        "is", "are", "we", "our", "so", "that", "this", "again", "use", "using", "add", "make"}
AWAY = r"(?:replace|replacing|remove|removing|drop|dropping|ditch|rip out|get rid of|migrate (?:away )?from|" \
       r"migrating (?:away )?from|switch (?:away )?from|switching (?:away )?from|move (?:away )?(?:from|off)|" \
       r"moving (?:away )?(?:from|off)|instead of|deprecate)"


def _q(conn, name: str, **params) -> list[dict]:
    cypher = QUERIES[name] % {"depth": DEPTH} if "%(depth)" in QUERIES[name] else QUERIES[name]
    return [r.data() for r in conn.execute(cypher, params)]


def _tokens(text: str) -> set[str]:
    out = set()
    for t in re.findall(r"[a-z0-9][a-z0-9._]*", text.lower().replace("-", " ")):
        t = t.rstrip(".")
        if t in STOP:
            continue
        if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.add(t)
    return out


def _mentions(text: str, option: str) -> bool:
    """True when the proposal names the option: the exact phrase, or every
    significant word of it (so 'pin requests to 2.31.0' matches 'requests 2.31.0 pin')."""
    if re.search(rf"(?<![\w.-]){re.escape(option.lower())}(?![\w-])", text.lower()):
        return True
    want = _tokens(option)
    return bool(want) and want <= _tokens(text)


def _moves_away_from(text: str, option: str) -> bool:
    return bool(re.search(rf"{AWAY}\W+(?:\w+\W+){{0,1}}{re.escape(option.lower())}(?![\w-])", text.lower()))


def find_conflicts(decisions: list[dict], proposal: str | None) -> list[dict]:
    """A proposal conflicts with an active decision when it brings back an option
    the decision rejected, or moves away from an option it chose."""
    if not proposal:
        return []
    out = []
    for d in decisions:
        if d["status"] != "active":
            continue
        hit = None
        for opt in d["rejected"]:
            if _mentions(proposal, opt):
                hit = ("revives-rejected-option", opt)
                break
        if not hit:
            for opt in d["chose"]:
                if _moves_away_from(proposal, opt):
                    hit = ("reverses-choice", opt)
                    break
        if hit:
            out.append({"decision": d["title"], "id": d["id"], "kind": hit[0], "option": hit[1],
                        "why": d["rationale"], "decided_by": d["decided_by"], "date": d["date"],
                        "evidence": d["evidence"]})
    return out


def blast_radius(conn, fids: list[str], depth: int = DEPTH) -> list[dict]:
    """Everything that reaches `fids` through CALLS, with its distance in calls."""
    seen, frontier, out = set(fids), list(fids), []
    for distance in range(1, depth + 1):
        if not frontier:
            break
        level = _q(conn, "callers", frontier=frontier, seen=sorted(seen))
        level.sort(key=lambda r: (r["path"], r["qualname"]))
        for r in level:
            r["distance"] = distance
            seen.add(r["id"])
        out.extend(level)
        frontier = [r["id"] for r in level]
    return out


def _slow_test(path: str) -> int:
    return int(any(part in path for part in ("integration_tests/", "integration/", "benchmarks/", "e2e/")))


def check_change(conn, target: str, proposal: str | None = None, max_list: int = 25) -> dict:
    """Blast radius + decisions + owners + conventions for changing `target`."""
    seeds = resolve(conn, target)
    if not seeds:
        return {"target": target, "resolved": [], "error": f"Nothing in the graph matches '{target}'. "
                "Try a package name, a file path, or a function name."}
    ids = [s["id"] for s in seeds]
    seed_fns = _q(conn, "seed_functions", ids=ids)
    fids = [f["id"] for f in seed_fns]
    impact = blast_radius(conn, fids)
    seed_paths = sorted({f["path"] for f in seed_fns} | {s["name"] for s in seeds if "File" in s["labels"]})
    impacted_paths = sorted({i["path"] for i in impact})
    pkgs = _q(conn, "seed_packages", fids=fids) if fids else []
    scope = sorted(set(ids) | set(fids) | {f"file:{p}" for p in seed_paths} | {p["id"] for p in pkgs})

    decisions = _q(conn, "decisions", scope=scope)
    conflicts = find_conflicts(decisions, proposal)
    prod = [i for i in impact if not i["is_test"]]
    tests = [i for i in impact + seed_fns if i.get("is_test")]
    # closest tests first: the ones most likely to exercise the change directly
    # quick offline tests first: integration tests and benchmarks need a network or a long run
    direct_tests = sorted(tests, key=lambda t: (_slow_test(t["path"]), t.get("distance", 0), t["path"], t["qualname"]))

    risk = "low"
    if conflicts:
        risk = "high"
    elif len(prod) > 25 or len(seed_paths) > 5:
        risk = "medium"

    return {
        "target": target,
        "proposal": proposal,
        "resolved": seeds,
        "risk": risk,
        "summary": {
            "functions_changed": len([f for f in seed_fns if not f["is_test"]]),
            "files_changed": len([p for p in seed_paths if not is_test_path(p)]),
            "dependent_functions": len(prod),
            "tests_affected": len(tests),
            "files_reached": len(impacted_paths),
            "active_decisions": sum(1 for d in decisions if d["status"] == "active"),
            "conflicts": len(conflicts),
        },
        "conflicts": conflicts,
        "decisions": decisions,
        "owners": _q(conn, "owners", paths=seed_paths),
        "conventions": _q(conn, "conventions", scope=scope),
        "hidden_coupling": _q(conn, "co_changes", paths=seed_paths, impacted_paths=impacted_paths),
        "changed_functions": [f"{f['path']}::{f['qualname']}" for f in seed_fns if not f["is_test"]][:max_list],
        "dependents": [{"fn": f"{i['path']}::{i['qualname']}", "distance": i["distance"]} for i in prod[:max_list]],
        "tests_to_run": [f"{t['path']}::{t['qualname'].replace('.', '::')}" for t in direct_tests[:max_list]],
        "files": seed_paths,
    }


def why(conn, topic: str) -> list[dict]:
    q = topic.strip().lower()
    hits = _q(conn, "why", q=q)
    if not hits:                       # fall back to any word of the topic
        seen = {}
        for w in re.findall(r"[a-z0-9_.-]{4,}", q):
            for h in _q(conn, "why", q=w):
                seen.setdefault(h["id"], h)
        hits = list(seen.values())
    return hits


def context_for(conn, task: str) -> dict:
    """Everything an agent should know before starting `task` (free text)."""
    names = set(re.findall(r"`([^`]+)`", task))
    words = set(re.findall(r"[A-Za-z_][\w./:-]*\w", task))
    pkgs = {r["name"] for r in conn.execute("MATCH (p:Package) RETURN p.name AS name")}
    targets = [w for w in names | words if w in pkgs or w.endswith(".py") or "::" in w]
    for w in sorted(words - set(targets)):
        if len(w) > 3 and ("_" in w or "." in w or any(c.isupper() for c in w[1:])):
            if resolve(conn, w, limit=1):
                targets.append(w)
    checks = [check_change(conn, t, proposal=task) for t in sorted(set(targets))[:4]]
    topic_decisions = why(conn, task)
    return {
        "task": task,
        "targets": sorted(set(targets)),
        "checks": [{k: c.get(k) for k in ("target", "risk", "summary", "conflicts", "owners",
                                          "tests_to_run", "hidden_coupling")} for c in checks],
        "related_decisions": [{k: d[k] for k in ("id", "title", "status", "date", "chose", "rejected")}
                              for d in topic_decisions[:8]],
        "conventions": checks[0]["conventions"] if checks else _q(conn, "conventions", scope=[]),
    }


def overview(conn) -> dict:
    counts = {r["label"]: r["count"] for r in _q(conn, "overview")}
    rels = {r["t"]: r["n"] for r in (x.data() for x in conn.execute(
        "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n ORDER BY n DESC"))}
    return {"nodes": counts, "relationships": rels}
