"""`groundtruth demo`: serve the browser viewer and open it, in one command.

The viewer is a static page (web/index.html) that runs Relate's WebAssembly
build and loads web/data/<name>.json. Browsers refuse to load data files from a
page opened straight from disk, so it has to be served over HTTP; this does
that with Python's built-in web server, on the first free port from 8000.
"""
from __future__ import annotations

import functools
import http.server
import os
import socket
import threading
import webbrowser


def web_dir() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "..", "web"), os.path.join(os.getcwd(), "web")):
        if os.path.isfile(os.path.join(cand, "index.html")):
            return os.path.abspath(cand)
    raise SystemExit("Could not find the web/ folder. Run this from the groundtruth repository folder.")


def free_port(start: int) -> int:
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"No free port between {start} and {start + 49}.")


class _Quiet(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json",
                      ".wasm": "application/wasm"}

    def log_message(self, *args):   # keep the terminal readable
        pass


def serve(port: int = 8000, open_browser: bool = True, data: str | None = None) -> int:
    root = web_dir()
    data_dir = os.path.join(root, "data")
    exports = sorted(f for f in os.listdir(data_dir) if f.endswith(".json")) if os.path.isdir(data_dir) else []
    if not exports:
        raise SystemExit("No graph export found in web/data/. Build one with: groundtruth --store STORE export-web web/data/NAME.json")
    port = free_port(port)
    handler = functools.partial(_Quiet, directory=root)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://localhost:{port}/" + (f"?data=data/{data}" if data else "")
    print(f"Groundtruth viewer: {url}")
    print(f"Serving {root} (graphs: {', '.join(exports)})")
    print("The map takes about 5 seconds to build the first time; it needs an internet connection to fetch Relate's")
    print("WebAssembly build and the drawing library. Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0
