"""End-to-end tests on a tiny throwaway git repo: index -> seed -> check -> decide -> why.

Run with:  pip install -e ".[test]" && pytest
"""
import json
import os
import subprocess
import textwrap

import pytest

from groundtruth import index_code, index_git
from groundtruth.decisions import record_convention, record_decision
from groundtruth.queries import check_change, find_conflicts, why
from groundtruth.store import open_store

FILES = {
    "shop/http.py": """
        import requests

        def fetch(url):
            return requests.get(url, timeout=None).json()
    """,
    "shop/util.py": """
        def logged(fn):
            return fn
    """,
    "shop/prices.py": """
        from shop.http import fetch
        from shop.util import logged

        @logged
        def price(sku):
            return fetch(f"https://api/{sku}")["price"]

        def total(skus):
            return sum(price(s) for s in skus)
    """,
    "shop/cart.py": """
        from shop import prices

        class Cart:
            def __init__(self):
                self.items = []

            def checkout(self):
                return prices.total(self.items)
    """,
    "tests/test_cart.py": """
        from shop.cart import Cart

        def test_checkout_empty():
            assert Cart().checkout() == 0
    """,
}


def _git(repo, *args, author="Ada Lovelace <ada@example.com>"):
    name, email = author[:-1].split(" <")
    env = {**os.environ, "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


@pytest.fixture()
def store(tmp_path):
    repo = tmp_path / "shop"
    repo.mkdir()
    _git(repo, "init", "-q")
    for path, src in FILES.items():
        f = repo / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(textwrap.dedent(src))
    (repo / "shop/__init__.py").write_text("")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "initial")
    for i in range(4):   # Grace keeps touching http.py and prices.py together
        (repo / "shop/http.py").write_text((repo / "shop/http.py").read_text() + f"\n# {i}\n")
        (repo / "shop/prices.py").write_text((repo / "shop/prices.py").read_text() + f"\n# {i}\n")
        _git(repo, "commit", "-qam", f"tune {i}", author="Grace Hopper <grace@example.com>")

    path = str(tmp_path / "graph.rl")
    code = index_code.index_repo(str(repo), "shop")
    hist = index_git.index_history(str(repo), {f["path"] for f in code["nodes"]["File"]})
    with open_store(path) as conn:
        index_code.write(conn, code)
        index_git.write(conn, hist)
        record_decision(conn, "Keep requests, do not move to httpx", "Plugins depend on requests adapters.",
                        about=["requests", "shop/http.py"], chose=["requests"], rejected=["httpx"],
                        decided_by="Ada Lovelace", evidence=["https://example.com/adr/1"], id="dec:keep-requests")
        record_convention(conn, "No network calls in tests.", applies_to=["repo"], preferred_by=["Grace Hopper"])
    return path


def test_single_file_store_persists(store):
    assert os.path.isfile(store)
    with open_store(store, read_only=True) as conn:
        n = conn.execute("MATCH (n:GT) RETURN count(n) AS n").single().n
    assert n > 10


def test_call_graph_and_blast_radius(store):
    with open_store(store, read_only=True) as conn:
        r = check_change(conn, "fetch")
    deps = {d["fn"] for d in r["dependents"]}
    assert "shop/prices.py::price" in deps
    assert "shop/prices.py::total" in deps
    assert "shop/cart.py::Cart.checkout" in deps            # module.attr call resolved
    assert any("test_checkout_empty" in t for t in r["tests_to_run"])


def test_decorators_count_as_calls(store):
    with open_store(store, read_only=True) as conn:
        r = check_change(conn, "logged")
    deps = {d["fn"]: d["distance"] for d in r["dependents"]}
    assert deps["shop/prices.py::price"] == 1               # @logged, imported from another module
    assert deps["shop/cart.py::Cart.checkout"] == 3         # distances come from the level-by-level walk


def test_package_target_and_decisions(store):
    with open_store(store, read_only=True) as conn:
        r = check_change(conn, "requests", proposal="Replace requests with httpx")
    assert r["risk"] == "high"
    assert [c["id"] for c in r["conflicts"]] == ["dec:keep-requests"]
    assert r["summary"]["functions_changed"] == 1
    assert r["owners"][0]["name"] in ("Grace Hopper", "Ada Lovelace")
    assert any(c["text"] == "No network calls in tests." for c in r["conventions"])


def test_hidden_coupling_from_history(store):
    with open_store(store, read_only=True) as conn:
        rows = conn.execute("MATCH (a:File)-[c:CO_CHANGES]-(b:File) RETURN a.path AS a, b.path AS b, c.count AS n").fetchall()
    pairs = {frozenset((r["a"], r["b"])) for r in rows}
    assert frozenset(("shop/http.py", "shop/prices.py")) in pairs


def test_supersede_and_why(store):
    with open_store(store) as conn:
        out = record_decision(conn, "Adopt httpx behind --http2", "HTTP/2 demand.", about=["requests"],
                              chose=["httpx (opt-in)"], supersedes="dec:keep-requests")
    assert out["superseded"] == "Keep requests, do not move to httpx"
    with open_store(store, read_only=True) as conn:
        hist = {h["title"]: h for h in why(conn, "httpx")}
        r = check_change(conn, "requests", proposal="Replace requests with httpx")
    assert hist["Keep requests, do not move to httpx"]["status"] == "superseded"
    assert hist["Adopt httpx behind --http2"]["supersedes"] == ["Keep requests, do not move to httpx"]
    assert r["conflicts"] == []          # the old decision no longer blocks


@pytest.mark.parametrize("proposal,expected", [
    ("Replace requests with httpx", ["revives-rejected-option"]),
    ("switch from the requests library", ["reverses-choice"]),
    ("speed up requests", []),
    ("Use httpx2 lib", []),
])
def test_conflict_rules(proposal, expected):
    d = [{"id": "d", "title": "t", "status": "active", "rationale": "", "date": "", "decided_by": [],
          "evidence": [], "chose": ["requests"], "rejected": ["httpx"]}]
    assert [c["kind"] for c in find_conflicts(d, proposal)] == expected


def test_mcp_roundtrip(store):
    import sys
    p = subprocess.Popen([sys.executable, "-m", "groundtruth.cli", "--store", store, "mcp"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def rpc(i, method, params):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    init = rpc(1, "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "pytest"}})
    assert init["result"]["serverInfo"]["name"] == "groundtruth"
    tools = {t["name"] for t in rpc(2, "tools/list", {})["result"]["tools"]}
    assert {"check_change", "why", "record_decision", "context_for", "query_graph"} <= tools
    res = rpc(3, "tools/call", {"name": "check_change", "arguments": {"target": "requests", "proposal": "migrate to httpx"}})
    assert json.loads(res["result"]["content"][0]["text"])["risk"] == "high"
    res = rpc(4, "tools/call", {"name": "query_graph", "arguments": {"cypher": "CREATE (:Nope)"}})
    assert res["result"]["isError"] is True                  # read-only tool refuses writes
    p.stdin.close()
    p.wait(timeout=10)
