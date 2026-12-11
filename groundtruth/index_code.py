"""Code layer: parse a Python repo into files, functions, calls and packages.

Nodes:   (:File) (:Function) (:Function:Test) (:Package)
Edges:   (File)-[:DEFINES]->(Function)
         (Function)-[:CALLS {how}]->(Function)
         (File)-[:IMPORTS]->(File)
         (File)-[:IMPORTS_PACKAGE]->(Package)
         (Function)-[:USES]->(Package)

Call resolution is static and deliberately conservative: direct names,
module attributes, imported symbols, `self.method()` inside a class, class
instantiation (-> __init__), and finally a method name that is unique in
the repo (`how: "unique-name"`). Anything ambiguous is left out rather
than guessed, so the blast radius under-claims instead of crying wolf.
"""
from __future__ import annotations

import ast
import os
import sys
import warnings

warnings.filterwarnings("ignore", category=SyntaxWarning)
from dataclasses import dataclass, field

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "build", "dist", "__pycache__", ".tox", ".groundtruth", ".cache", "data", "stores"}
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
# Names too generic to resolve by uniqueness alone.
GENERIC = {"get", "set", "run", "main", "close", "open", "read", "write", "update", "items", "keys",
           "values", "append", "extend", "format", "copy", "join", "split", "strip", "encode",
           "decode", "send", "call", "load", "dump", "dumps", "loads", "add", "remove", "pop"}


def is_test_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    base = parts[-1]
    return "tests" in parts or "test" in parts or base.startswith("test_") or base.endswith("_test.py")


@dataclass
class FuncInfo:
    id: str
    name: str
    qualname: str
    path: str
    line: int
    end_line: int
    cls: str | None
    is_test: bool
    node: ast.AST = field(repr=False)


@dataclass
class ModuleInfo:
    path: str
    module: str
    tree: ast.Module
    loc: int
    funcs: dict[str, FuncInfo] = field(default_factory=dict)   # qualname -> func
    classes: dict[str, list] = field(default_factory=dict)      # class -> base exprs
    key: str = ""                                               # key in the module table
    aliases: dict[str, tuple] = field(default_factory=dict)     # local name -> ("module", mod) | ("symbol", mod, name) | ("pkg", pkg)


def _module_name(path: str) -> str:
    # "src layout": src/pkg/mod.py is imported as pkg.mod
    if path.startswith("src/"):
        path = path[4:]
    mod = path[:-3].replace("/", ".")
    if mod.endswith(".__init__"):
        mod = mod[: -len(".__init__")]
    return mod


# Non-Python files become File nodes too (no functions), so decisions can point
# at them and history/ownership covers them. Docs/markdown stay out: changelog
# churn would drown the co-change signal.
OTHER_EXT = (".js", ".mjs", ".ts", ".html", ".css", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".sh")


def discover(repo: str, other: bool = False) -> list[str]:
    out = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(files):
            if f.endswith(".py") or (other and f.endswith(OTHER_EXT)):
                out.append(os.path.relpath(os.path.join(root, f), repo).replace("\\", "/"))
    return out


def _collect_funcs(mod: ModuleInfo, repo_name: str):
    def visit(body, cls=None, prefix=""):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f"{prefix}{node.name}"
                is_test = is_test_path(mod.path) and (node.name.startswith("test") or (cls or "").startswith("Test"))
                mod.funcs[q] = FuncInfo(
                    id=f"fn:{mod.path}::{q}", name=node.name, qualname=q, path=mod.path,
                    line=node.lineno, end_line=getattr(node, "end_lineno", node.lineno),
                    cls=cls, is_test=is_test, node=node)
            elif isinstance(node, ast.ClassDef) and prefix == "":
                mod.classes[node.name] = node.bases
                visit(node.body, cls=node.name, prefix=f"{node.name}.")
    visit(mod.tree.body)


def _resolve_relative(mod: ModuleInfo, level: int, target: str | None) -> str:
    base = mod.module.split(".")
    if not mod.path.endswith("__init__.py"):
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join([*base, target] if target else base)


def _collect_aliases(mod: ModuleInfo, names: dict[str, str], tops: set[str]):
    """names: importable module name -> key in the module table (as seen from
    this module's source root); tops: top-level names of internal packages."""
    for node in ast.walk(mod.tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                local = a.asname or top
                target = a.name if a.asname else top
                if target in names:
                    mod.aliases[local] = ("module", names[target])
                elif top not in tops and top not in STDLIB:
                    mod.aliases[local] = ("pkg", top)
        elif isinstance(node, ast.ImportFrom):
            src = _resolve_relative(mod, node.level, node.module) if node.level else (node.module or "")
            top = src.split(".")[0]
            for a in node.names:
                local = a.asname or a.name
                full = f"{src}.{a.name}"
                if full in names:
                    mod.aliases[local] = ("module", names[full])
                elif src in names:
                    mod.aliases[local] = ("symbol", names[src], a.name)
                elif top and top not in STDLIB and top not in tops:
                    mod.aliases[local] = ("pkg", top)


def _attr_chain(node) -> list[str] | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


# Folders whose module names repeat across packages in a monorepo.
LOCAL_TOPS = {"tests", "test", "scripts", "examples", "docs", "conftest"}


def index_repo(repo: str, repo_name: str | None = None, roots: list[str] | None = None) -> dict:
    """Return {'nodes': {label: [rows]}, 'rels': {type: [rows]}, 'stats': {...}}.

    roots: source roots inside the repo (e.g. ["libs/core", "libs/langchain_v1"])
    for monorepos; each is indexed as its own import root. Default: the repo root."""
    repo = os.path.abspath(repo)
    repo_name = repo_name or os.path.basename(repo)
    roots = [r.strip("/") for r in roots] if roots else [""]
    mods: dict[str, ModuleInfo] = {}          # key -> module
    root_of: dict[str, str] = {}
    for r in roots:
        for rel in discover(os.path.join(repo, r)):
            path = f"{r}/{rel}" if r else rel
            try:
                src = open(os.path.join(repo, path), encoding="utf-8").read()
                tree = ast.parse(src)
            except (SyntaxError, UnicodeDecodeError, ValueError):
                continue
            module = _module_name(rel)
            key = module
            if len(roots) > 1 and (module.split(".")[0] in LOCAL_TOPS or key in mods):
                key = f"{r}|{module}"
            m = ModuleInfo(path=path, module=module, tree=tree, loc=src.count("\n") + 1)
            mods[key] = m
            root_of[key] = r
    global_names = {m.module: k for k, m in mods.items() if "|" not in k}
    tops = {k.split(".")[0] for k in global_names} - LOCAL_TOPS
    per_root = {r: dict(global_names) for r in roots}
    for k, m in mods.items():
        if "|" in k:
            per_root[root_of[k]][m.module] = k
            tops.add(m.module.split(".")[0])
    for k, m in mods.items():
        m.key = k
        _collect_funcs(m, repo_name)
        _collect_aliases(m, per_root[root_of[k]], tops)

    # name -> funcs, for the unique-name fallback
    by_name: dict[str, list[FuncInfo]] = {}
    for m in mods.values():
        for f in m.funcs.values():
            by_name.setdefault(f.name, []).append(f)

    def lookup(module: str, name: str) -> FuncInfo | None:
        m = mods.get(module)
        if not m:
            return None
        if name in m.funcs:
            return m.funcs[name]
        if name in m.classes:                       # Class() -> Class.__init__
            return m.funcs.get(f"{name}.__init__")
        # re-exported symbol (e.g. from package __init__)
        al = m.aliases.get(name)
        if al and al[0] == "symbol" and al[1] != module:
            return lookup(al[1], al[2])
        return None

    def lookup_func(module: str, name: str) -> FuncInfo | None:
        """Like lookup, but functions only: a class referenced by name (type hints,
        isinstance) is not a call."""
        m = mods.get(module)
        if not m:
            return None
        if name in m.funcs:
            return m.funcs[name]
        al = m.aliases.get(name)
        if al and al[0] == "symbol" and al[1] != module:
            return lookup_func(al[1], al[2])
        return None

    files, funcs, pkgs = [], [], {}
    defines, calls, imports, imports_pkg, uses = [], {}, set(), set(), set()

    for m in mods.values():
        fid = f"file:{m.path}"
        files.append({"id": fid, "path": m.path, "module": m.module, "loc": m.loc,
                      "is_test": is_test_path(m.path), "name": os.path.basename(m.path), "repo": repo_name})
        for al in m.aliases.values():
            if al[0] == "pkg":
                pkgs[al[1]] = {"id": f"pkg:{al[1]}", "name": al[1], "external": True}
                imports_pkg.add((fid, f"pkg:{al[1]}"))
            else:
                tgt = al[1]
                if tgt in mods and tgt != m.key:
                    imports.add((fid, f"file:{mods[tgt].path}"))

        for f in m.funcs.values():
            labels = "Function:Test" if f.is_test else "Function"
            funcs.append((labels, {"id": f.id, "name": f.name, "qualname": f.qualname, "path": f.path,
                                   "line": f.line, "end_line": f.end_line, "cls": f.cls or "",
                                   "is_test": f.is_test, "repo": repo_name}))
            defines.append({"src": fid, "dst": f.id})

            # bases of the enclosing class that come from an external package
            if f.cls:
                for b in m.classes.get(f.cls, []):
                    ch = _attr_chain(b)
                    if ch and m.aliases.get(ch[0], ("",))[0] == "pkg":
                        uses.add((f.id, f"pkg:{m.aliases[ch[0]][1]}"))

            for node in ast.walk(f.node):
                if isinstance(node, ast.Name):
                    al = m.aliases.get(node.id)
                    if al and al[0] == "pkg":
                        uses.add((f.id, f"pkg:{al[1]}"))
                    # a function used by reference: decorators, callbacks, default args
                    if isinstance(node.ctx, ast.Load) and node.id != f.name:
                        ref = m.funcs.get(node.id)
                        if not ref:
                            al = m.aliases.get(node.id)
                            if al and al[0] == "symbol":
                                ref = lookup_func(al[1], al[2])
                        if ref and ref.id != f.id:
                            calls.setdefault((f.id, ref.id), "ref")
                if not isinstance(node, ast.Call):
                    continue
                target, how = None, None
                fn = node.func
                if isinstance(fn, ast.Name):
                    name = fn.id
                    target = lookup(m.key, name)
                    how = "local"
                    if not target:
                        al = m.aliases.get(name)
                        if al and al[0] == "symbol":
                            target, how = lookup(al[1], al[2]), "import"
                elif isinstance(fn, ast.Attribute):
                    ch = _attr_chain(fn)
                    if ch and len(ch) >= 2:
                        head = ch[0]
                        if head in ("self", "cls") and f.cls and len(ch) == 2:
                            target = m.funcs.get(f"{f.cls}.{ch[1]}")
                            how = "self"
                        else:
                            al = m.aliases.get(head)
                            if al and al[0] == "module":
                                # module.func or module.sub.func
                                modname = ".".join([al[1], *ch[1:-1]])
                                target, how = lookup(modname, ch[-1]), "module"
                            elif al and al[0] == "symbol" and len(ch) == 2:
                                # Class.method via imported class
                                tm = mods.get(al[1])
                                if tm:
                                    target, how = tm.funcs.get(f"{al[2]}.{ch[1]}"), "import"
                    if not target and fn.attr not in GENERIC and not fn.attr.startswith("__"):
                        cands = [c for c in by_name.get(fn.attr, []) if not c.is_test]
                        if len(cands) == 1:
                            target, how = cands[0], "unique-name"
                if target and target.id != f.id:
                    calls.setdefault((f.id, target.id), how)

    other_files = [f"{r}/{p}" if r else p for r in roots for p in discover(os.path.join(repo, r), other=True)]
    for path in other_files:
        if path.endswith(".py"):
            continue
        full = os.path.join(repo, path)
        if os.path.getsize(full) > 300_000:
            continue
        loc = sum(1 for _ in open(full, encoding="utf-8", errors="ignore"))
        files.append({"id": f"file:{path}", "path": path, "module": "", "loc": loc, "is_test": is_test_path(path),
                      "name": os.path.basename(path), "repo": repo_name, "lang": path.rsplit(".", 1)[-1]})

    return {
        "repo": repo_name,
        "nodes": {
            "File": files,
            "Package": list(pkgs.values()),
            **_group(funcs),
        },
        "rels": {
            "DEFINES": defines,
            "CALLS": [{"src": a, "dst": b, "props": {"how": h}} for (a, b), h in sorted(calls.items())],
            "IMPORTS": [{"src": a, "dst": b} for a, b in sorted(imports)],
            "IMPORTS_PACKAGE": [{"src": a, "dst": b} for a, b in sorted(imports_pkg)],
            "USES": [{"src": a, "dst": b} for a, b in sorted(uses)],
        },
        "stats": {"files": len(files), "functions": len(funcs), "calls": len(calls),
                  "packages": len(pkgs), "tests": sum(1 for l, _ in funcs if "Test" in l)},
    }


def _group(funcs):
    out: dict[str, list] = {}
    for label, row in funcs:
        out.setdefault(label, []).append(row)
    return out


def write(conn, result: dict, url: str | None = None, branch: str | None = None) -> dict:
    from .store import merge_nodes, merge_rels
    conn.execute("MERGE (r:GT:Repo {id: $id}) SET r.name = $name, r.url = $url, r.branch = $branch",
                 {"id": f"repo:{result['repo']}", "name": result["repo"], "url": url or "", "branch": branch or ""})
    for label, rows in result["nodes"].items():
        merge_nodes(conn, label, rows)
    for rel, rows in result["rels"].items():
        merge_rels(conn, rel, rows)
    merge_rels(conn, "IN_REPO", [{"src": f["id"], "dst": f"repo:{result['repo']}"} for f in result["nodes"]["File"]])
    return result["stats"]
