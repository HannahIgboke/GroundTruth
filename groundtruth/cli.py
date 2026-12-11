"""`groundtruth` command line.

  groundtruth index PATH [--name NAME]      build/refresh code + history layers
  groundtruth seed FILE.yaml                load decisions & conventions
  groundtruth check TARGET [-p PROPOSAL]    blast radius, decisions, owners, tests
  groundtruth why TOPIC                     decision history for a topic
  groundtruth context "TASK"                briefing for an agent before a task
  groundtruth decide "TITLE" ...            record a decision
  groundtruth query "CYPHER"                read-only Cypher against the store
  groundtruth stats                         what is in the graph
  groundtruth export-web OUT.json           export for the browser viewer
  groundtruth mcp                           run the MCP server (stdio)
  groundtruth demo                          open the browser viewer (serves web/ locally)

All commands take --store PATH (default: $GROUNDTRUTH_STORE or .groundtruth/graph.rl).
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def _print_json(obj):
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def _render_check(r: dict) -> str:
    if r.get("error"):
        return r["error"]
    s = r["summary"]
    icon = {"high": "!!", "medium": "! ", "low": "ok"}[r["risk"]]
    L = [f"[{icon}] {r['target']}  risk: {r['risk'].upper()}"]
    if r.get("proposal"):
        L.append(f"     proposal: {r['proposal']}")
    L.append(f"     {s['functions_changed']} functions in {s['files_changed']} files change  ->  "
             f"{s['dependent_functions']} dependent functions, {s['tests_affected']} tests, "
             f"{s['files_reached']} files reached")
    if r["conflicts"]:
        L.append("\nCONFLICTS WITH PAST DECISIONS")
        for c in r["conflicts"]:
            verb = "rejected" if c["kind"] == "revives-rejected-option" else "chose"
            L.append(f"  x {c['decision']}  ({c['date']}, {', '.join(c['decided_by']) or 'unknown'})")
            L.append(f"    that decision {verb} '{c['option']}': {c['why'][:300]}")
            for e in c["evidence"][:3]:
                L.append(f"    evidence: {e}")
    act = [d for d in r["decisions"] if d["status"] != "superseded" and not any(c["id"] == d["id"] for c in r["conflicts"])]
    if act:
        L.append("\nDECISIONS THAT APPLY")
        for d in act:
            L.append(f"  - {d['title']}  [{d['status']}, {d['date']}]")
    old = [d for d in r["decisions"] if d["status"] == "superseded"]
    for d in old:
        L.append(f"  ~ superseded: {d['title']}  ->  {', '.join(d['superseded_by'])}")
    if r["owners"]:
        L.append("\nWHO TO ASK")
        for o in r["owners"]:
            L.append(f"  - {o['name']}: {o['commits']} commits on {', '.join(o['files'][:3])} (last {o['last_commit']})")
    if r["hidden_coupling"]:
        L.append("\nUSUALLY CHANGES TOGETHER (not visible in the call graph)")
        for h in r["hidden_coupling"][:5]:
            L.append(f"  - {h['path']}  ({h['times']}x with {h['with_file']})")
    if r["tests_to_run"]:
        L.append("\nTESTS TO RUN FIRST")
        for t in r["tests_to_run"][:10]:
            L.append(f"  pytest {t}")
    if r["conventions"]:
        L.append("\nCONVENTIONS")
        for c in r["conventions"]:
            by = f"  ({', '.join(c['preferred_by'])})" if c["preferred_by"] else ""
            L.append(f"  - {c['text']}{by}")
    return "\n".join(L)


def _render_why(hits: list[dict]) -> str:
    if not hits:
        return "No recorded decisions match."
    L = []
    for d in hits:
        mark = "~" if d["status"] == "superseded" else "*"
        L.append(f"{mark} {d['title']}  [{d['status']}, {d['date']}]  {', '.join(d['decided_by'])}")
        if d["chose"]:
            L.append(f"    chose: {', '.join(d['chose'])}")
        if d["rejected"]:
            L.append(f"    rejected: {', '.join(d['rejected'])}")
        L.append(f"    {d['rationale']}")
        for s in d["supersedes"]:
            L.append(f"    supersedes: {s}")
        for s in d["superseded_by"]:
            L.append(f"    superseded by: {s}")
        for e in d["evidence"]:
            L.append(f"    evidence: {e}")
        L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="groundtruth", description="Your project's code, decisions and people in one Relate graph.")
    ap.add_argument("--store", help="path to the .rl store")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("index"); p.add_argument("path"); p.add_argument("--name")
    p.add_argument("--roots", nargs="*", help="source roots inside a monorepo, e.g. libs/core libs/langchain_v1")
    p.add_argument("--max-commits", type=int, default=5000); p.add_argument("--no-git", action="store_true")
    p = sub.add_parser("seed"); p.add_argument("file")
    p = sub.add_parser("check"); p.add_argument("target"); p.add_argument("-p", "--proposal"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("why"); p.add_argument("topic", nargs="+"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("context"); p.add_argument("task", nargs="+")
    p = sub.add_parser("decide"); p.add_argument("title")
    p.add_argument("--why", default=""); p.add_argument("--about", nargs="*", default=[])
    p.add_argument("--chose", nargs="*", default=[]); p.add_argument("--rejected", nargs="*", default=[])
    p.add_argument("--evidence", nargs="*", default=[]); p.add_argument("--by")
    p.add_argument("--supersedes"); p.add_argument("--status", default="active")
    p = sub.add_parser("query"); p.add_argument("cypher"); p.add_argument("--params", default="{}")
    sub.add_parser("stats")
    p = sub.add_parser("export-web"); p.add_argument("out")
    p.add_argument("--with-history", action="store_true", help="include commits (the viewer does not need them)")
    sub.add_parser("mcp")
    p = sub.add_parser("demo", help="open the browser viewer")
    p.add_argument("--port", type=int, default=8000); p.add_argument("--no-browser", action="store_true")
    p.add_argument("--data", help="export file in web/data/ to show, e.g. langchain.json")
    a = ap.parse_args(argv)

    if a.cmd == "demo":
        from .demo import serve as serve_demo
        return serve_demo(a.port, not a.no_browser, a.data)

    if a.cmd == "mcp":
        from .mcp_server import serve
        return serve(a.store)

    from .store import open_store
    from . import queries

    if a.cmd == "index":
        from . import index_code, index_git
        t = time.time()
        code = index_code.index_repo(a.path, a.name, a.roots)
        url = index_git.remote_url(a.path)
        try:
            branch = index_git._git(a.path, "rev-parse", "--abbrev-ref", "HEAD").strip()
        except Exception:
            branch = ""
        with open_store(a.store) as conn:
            st = index_code.write(conn, code, url, branch)
            print(f"code:    {st}")
            if not a.no_git:
                hist = index_git.index_history(a.path, {f["path"] for f in code["nodes"]["File"]}, a.max_commits,
                                               paths=a.roots)
                print(f"history: {index_git.write(conn, hist)}")
        print(f"indexed in {time.time() - t:.1f}s")
    elif a.cmd == "seed":
        from .decisions import load_seed
        with open_store(a.store) as conn:
            out = load_seed(conn, a.file)
        for d in out["decisions"] + out["conventions"]:
            warn = f"  (unresolved: {d['unresolved']})" if d["unresolved"] else ""
            print(f"  + {d['id']}  -> {len(d['linked'])} links{warn}")
    elif a.cmd == "decide":
        from .decisions import record_decision
        with open_store(a.store) as conn:
            _print_json(record_decision(conn, a.title, a.why, a.about, a.chose, a.rejected, a.evidence,
                                        a.by, a.supersedes, a.status, recorded_by="cli"))
    else:
        with open_store(a.store, read_only=True) as conn:
            if a.cmd == "check":
                r = queries.check_change(conn, a.target, a.proposal)
                _print_json(r) if a.json else print(_render_check(r))
            elif a.cmd == "why":
                r = queries.why(conn, " ".join(a.topic))
                _print_json(r) if a.json else print(_render_why(r))
            elif a.cmd == "context":
                _print_json(queries.context_for(conn, " ".join(a.task)))
            elif a.cmd == "query":
                _print_json([r.data() for r in conn.execute(a.cypher, json.loads(a.params))])
            elif a.cmd == "stats":
                _print_json(queries.overview(conn))
            elif a.cmd == "export-web":
                from .export import export_web
                info = export_web(conn, a.out, include_history=a.with_history)
                print(f"wrote {a.out}: {info}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
