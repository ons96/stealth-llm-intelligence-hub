"""Local static server for the dashboard (stdlib only, no dependencies).

Used for the Freebuff Cloud preview and for phone testing on a LAN.
"""

from __future__ import annotations

import http.server
import socketserver

from . import config


def serve(port: int = 3000, host: str = "0.0.0.0") -> int:
    root = config.SITE_DIR
    if not (root / "index.html").exists():
        print(f"no dashboard at {root}; run: python3 -m sleuth site")
        return 1

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(root), **kw)

        def log_message(self, fmt, *args):  # keep output quiet
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server((host, port), Handler) as httpd:
        print(f"serving {root} on http://{host}:{port}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")
    return 0
