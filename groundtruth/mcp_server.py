"""Groundtruth MCP server (stdio, JSON-RPC 2.0, no SDK dependency).

Like Relate's own MCP surface, this is a small hand-rolled server: the tool
surface is tiny and an SDK would only add version churn for whoever runs it.

Each tool call opens the Relate store, does its work and closes it again, so
the CLI, the viewer export and several agents can share one .rl file.

Register it with an MCP client, e.g. Claude Code:
    claude mcp add groundtruth -- python -m groundtruth.cli --store .groundtruth/graph.rl mcp
"""
from __future__ import annotations

import json
import sys
import traceback

from . import __version__
from .store import open_store, default_store

PROTOCOL = "2025-06-18"

INSTRUCTIONS = """Groundtruth is this repository's memory: code structure, git history, \
team decisions (with their reasons and evidence), owners and conventions, in one Relate graph.

Use it like a careful senior engineer would:
1. BEFORE changing a function, file or dependency, call `check_change` with the target and a \
one-line `proposal`. If it reports conflicts with past decisions, stop and explain them to \
the user before editing. Run the `tests_to_run` it suggests.
2. When asked "why is it like this?", call `why` before guessing.
3. When the user makes or approves a decision (chooses an approach, rejects an alternative, \
reverses an earlier decision), call `record_decision`, linking it to the code it affects \
(`about`) and to the decision it replaces (`supersedes`).
4. At the start of a larger task, `context_for` gives a briefing in one call."""

TOOLS = [
    {
        "name": "check_change",
        "description": "Before editing: blast radius of changing a function, file or package (dependent "
                       "functions, affected tests, files reached), past decisions that constrain it and any "
                       "the proposal would contradict, the people who know that code, files that usually "
                       "change with it, team conventions, and the tests to run first.",
        "inputSchema": {"type": "object", "properties": {
            "target": {"type": "string", "description": "Package name (requests), file path (httpie/client.py), "
                                                         "function name (collect_messages) or path::qualname."},
            "proposal": {"type": "string", "description": "One line describing the intended change, "
                                                           "e.g. 'replace requests with httpx'. Enables conflict detection."}},
            "required": ["target"]},
    },
    {
        "name": "why",
        "description": "Decision history for a topic, package, file or function: what was chosen, what was "
                       "rejected and why, who decided, what superseded what, and the evidence links.",
        "inputSchema": {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]},
    },
    {
        "name": "record_decision",
        "description": "Record a decision the user made or approved, linked to the code it affects. Use "
                       "`supersedes` with the id of an earlier decision when this one replaces it.",
        "inputSchema": {"type": "object", "properties": {
            "title": {"type": "string", "description": "Short statement of the decision."},
            "rationale": {"type": "string", "description": "Why. Include the trade-off."},
            "about": {"type": "array", "items": {"type": "string"},
                      "description": "Code it affects: packages, file paths, function names."},
            "chose": {"type": "array", "items": {"type": "string"}},
            "rejected": {"type": "array", "items": {"type": "string"}},
            "evidence": {"type": "array", "items": {"type": "string"}, "description": "URLs: issues, PRs, docs."},
            "decided_by": {"type": "string", "description": "Person who made the call."},
            "supersedes": {"type": "string", "description": "Id of the decision this replaces (dec:...)."},
            "status": {"type": "string", "enum": ["active", "proposed", "open"]}},
            "required": ["title", "rationale"]},
    },
    {
        "name": "context_for",
        "description": "Briefing before starting a task described in free text: the code it touches, risks, "
                       "conflicting decisions, owners, tests and conventions.",
        "inputSchema": {"type": "object", "properties": {"task": {"type": "string"}}, "required": ["task"]},
    },
    {
        "name": "query_graph",
        "description": "Read-only Cypher against the Groundtruth graph (Relate). Labels: File, Function, Test, "
                       "Package, Commit, Person, Decision, Option, Evidence, Convention, Repo. Relationships: "
                       "DEFINES, CALLS, IMPORTS, IMPORTS_PACKAGE, USES, AUTHORED, TOUCHED, OWNS, CO_CHANGES, "
                       "ABOUT, CHOSE, REJECTED, SUPERSEDES, DECIDED_BY, BACKED_BY, PREFERS, APPLIES_TO.",
        "inputSchema": {"type": "object", "properties": {
            "cypher": {"type": "string"}, "params": {"type": "object"}}, "required": ["cypher"]},
    },
]


class Server:
    def __init__(self, store: str | None):
        self.store = store or default_store()
        self.client = "agent"

    # -- tools ---------------------------------------------------------------
    def call(self, name: str, args: dict):
        from . import queries
        from .decisions import record_decision
        if name == "record_decision":
            with open_store(self.store) as conn:
                return record_decision(conn, recorded_by=f"agent:{self.client}", source="recorded by agent",
                                       **{k: v for k, v in args.items() if v not in (None, "", [])})
        with open_store(self.store, read_only=True) as conn:
            if name == "check_change":
                return queries.check_change(conn, args["target"], args.get("proposal") or None)
            if name == "why":
                return queries.why(conn, args["topic"])
            if name == "context_for":
                return queries.context_for(conn, args["task"])
            if name == "query_graph":
                rows = [r.to_dict() for r in conn.execute(args["cypher"], args.get("params") or {})]
                return {"rows": rows[:200], "truncated": len(rows) > 200}
        raise KeyError(f"unknown tool: {name}")

    # -- protocol ------------------------------------------------------------
    def handle(self, msg: dict):
        method, mid = msg.get("method"), msg.get("id")
        if method == "initialize":
            info = (msg.get("params") or {}).get("clientInfo") or {}
            self.client = info.get("name", "agent")
            return {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", PROTOCOL),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "groundtruth", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            p = msg.get("params") or {}
            try:
                out = self.call(p.get("name"), p.get("arguments") or {})
                return {"content": [{"type": "text", "text": json.dumps(out, indent=1, default=str, ensure_ascii=False)}],
                        "isError": False}
            except Exception as e:  # tool errors go back to the model, not the transport
                return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        if mid is None:          # notifications (initialized, cancelled, ...)
            return None
        raise LookupError(method)


def serve(store: str | None = None) -> int:
    srv = Server(store)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        try:
            result = srv.handle(msg)
            if mid is None:
                continue
            resp = {"jsonrpc": "2.0", "id": mid, "result": result}
        except LookupError as e:
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {e}"}}
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
        sys.stdout.write(json.dumps(resp, default=str) + "\n")
        sys.stdout.flush()
    return 0
