#!/usr/bin/env python3
"""خادم محلي بسيط لمتجر عرّبها 0.2.0 — يستمع على 127.0.0.1 فقط."""
import http.server, functools, pathlib, sys
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                            directory=str(pathlib.Path(__file__).parent))
with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as s:
    print(f"عرّبها يعمل محليًا: http://127.0.0.1:{port}/")
    s.serve_forever()
