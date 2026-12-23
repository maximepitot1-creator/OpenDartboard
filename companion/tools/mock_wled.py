"""Fake WLED: prints every POST /json/state it receives. python3 tools/mock_wled.py [port]"""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        seg = (json.loads(body).get("seg") or [{}])[0]
        print(f"WLED {self.path}: fx={seg.get('fx')} col={seg.get('col')}", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"success":true}')

    def log_message(self, *a):
        pass


HTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 8099), H).serve_forever()
