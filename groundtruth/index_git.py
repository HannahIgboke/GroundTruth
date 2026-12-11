"""History & people layer from `git log`.

Nodes:  (:Commit) (:Person)
Edges:  (Person)-[:AUTHORED]->(Commit)
        (Commit)-[:TOUCHED {added, deleted}]->(File)
        (Person)-[:OWNS {share, commits, last}]->(File)     # main contributors of a file
        (File)-[:CO_CHANGES {count, ratio}]->(File)          # hidden coupling: changed together

One person can commit under several names and emails ("Jakub Roztocil",
"Jakub Roztočil"); identities are merged by a diacritic-free, lower-cased
name, and every email seen is kept on the Person.
"""
from __future__ import annotations

import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from itertools import combinations

SEP = "\x1e"


def person_key(name: str) -> str:
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", n).strip("-") or "unknown"


def _git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def remote_url(repo: str) -> str | None:
    try:
        url = _git(repo, "remote", "get-url", "origin").strip()
    except subprocess.CalledProcessError:
        return None
    url = re.sub(r"^git@github\.com:", "https://github.com/", url)
    return url[:-4] if url.endswith(".git") else url


def index_history(repo: str, known_files: set[str], max_commits: int = 5000,
                  owner_min_share: float = 0.2, paths: list[str] | None = None) -> dict:
    """paths: limit the log to these folders (monorepo source roots)."""
    base = remote_url(repo)
    log = _git(repo, "log", f"-n{max_commits}", "--no-merges", "--numstat",
               f"--format={SEP}%H%x1f%an%x1f%ae%x1f%aI%x1f%s", *(["--", *paths] if paths else []))
    commits, people, authored, touched = [], {}, [], []
    file_authors: dict[str, Counter] = defaultdict(Counter)
    file_last: dict[tuple, str] = {}
    co = Counter()
    file_commits = Counter()

    for block in log.split(SEP)[1:]:
        lines = block.strip("\n").split("\n")
        sha, name, email, date, subject = (lines[0].split("\x1f") + [""] * 5)[:5]
        bot = "[bot]" in name or "bot@" in email
        pk = person_key(name)
        p = people.setdefault(pk, {"id": f"person:{pk}", "name": name, "emails": [], "commits": 0, "bot": bot})
        if email and email not in p["emails"]:
            p["emails"].append(email)
        p["commits"] += 1
        files_here = []
        for ln in lines[1:]:
            parts = ln.split("\t")
            if len(parts) != 3:
                continue
            add, dele, path = parts
            if "=>" in path:          # rename: keep the new path
                path = re.sub(r"\{[^}]*=> ([^}]*)\}", r"\1", path).replace("//", "/")
                path = path.split(" => ")[-1]
            if path not in known_files:
                continue
            files_here.append(path)
            touched.append({"src": f"commit:{sha}", "dst": f"file:{path}",
                            "props": {"added": int(add) if add.isdigit() else 0,
                                      "deleted": int(dele) if dele.isdigit() else 0}})
            if not bot:
                file_authors[path][pk] += 1
                file_last.setdefault((pk, path), date[:10])
        if not files_here:
            continue
        commits.append({"id": f"commit:{sha}", "sha": sha, "short": sha[:8], "message": subject[:300],
                        "date": date[:10], "url": f"{base}/commit/{sha}" if base else ""})
        authored.append({"src": p["id"], "dst": f"commit:{sha}"})
        uniq = sorted(set(files_here))
        for f in uniq:
            file_commits[f] += 1
        if len(uniq) <= 12:       # huge sweeping commits say little about coupling
            for a, b in combinations(uniq, 2):
                co[(a, b)] += 1

    owns = []
    for path, cnt in file_authors.items():
        total = sum(cnt.values())
        for pk, n in cnt.most_common(3):
            share = n / total
            if share >= owner_min_share or n == cnt.most_common(1)[0][1]:
                owns.append({"src": f"person:{pk}", "dst": f"file:{path}",
                             "props": {"share": round(share, 2), "commits": n, "last": file_last.get((pk, path), "")}})

    co_rows = []
    for (a, b), n in co.items():
        ratio = n / min(file_commits[a], file_commits[b])
        if n >= 4 and ratio >= 0.3:
            co_rows.append({"src": f"file:{a}", "dst": f"file:{b}", "props": {"count": n, "ratio": round(ratio, 2)}})

    used = {r["src"] for r in authored}
    return {
        "nodes": {"Person": [p for p in people.values() if p["id"] in used], "Commit": commits},
        "rels": {"AUTHORED": authored, "TOUCHED": touched, "OWNS": owns, "CO_CHANGES": co_rows},
        "stats": {"commits": len(commits), "people": len(used), "ownership": len(owns), "co_changes": len(co_rows)},
    }


def write(conn, result: dict) -> dict:
    from .store import merge_nodes, merge_rels
    for label, rows in result["nodes"].items():
        merge_nodes(conn, label, rows)
    for rel, rows in result["rels"].items():
        merge_rels(conn, rel, rows)
    return result["stats"]
