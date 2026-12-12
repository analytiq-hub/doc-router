"""Minimal EC2 instance metadata (IMDSv2) for testing firstboot.sh locally.

Usage: python3 fake-imds.py <port> <instance-id> <public-hostname or ''> <public-ipv4 or ''> <local-ipv4> [region]
"""

import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT, IID, PUBLIC_HOSTNAME, PUBLIC_IPV4, LOCAL_IPV4 = sys.argv[1:6]
TOKEN = "fake-imds-token"
REGION = sys.argv[6] if len(sys.argv) > 6 else "eu-west-1"
META = {
    "instance-id": IID,
    "public-hostname": PUBLIC_HOSTNAME,
    "public-ipv4": PUBLIC_IPV4,
    "local-ipv4": LOCAL_IPV4,
    "placement/region": REGION,
}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_PUT(self):  # noqa: N802
        self._send(200, TOKEN) if self.path == "/latest/api/token" else self._send(404)

    def do_GET(self):  # noqa: N802
        if self.headers.get("X-aws-ec2-metadata-token") != TOKEN:
            return self._send(401)
        key = self.path.removeprefix("/latest/meta-data/")
        value = META.get(key)
        self._send(200, value) if value else self._send(404)

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", int(PORT)), Handler).serve_forever()
