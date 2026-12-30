"""What surrounds a gateway under test: a protected service and an external login check.

GET /verify accepts one bearer token. Every other path returns the canary, so its
presence in a response proves that the gateway let the request through.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Local fixture, not a real credential.
ACCEPTED = "Bearer demo-token-alice"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/verify":
            accepted = self.headers.get("Authorization") == ACCEPTED
            self._reply(200 if accepted else 401, {"accepted": accepted})
        else:
            self._reply(200, {"record": os.environ["FAILFENCE_CANARY"]})

    def _reply(self, status: int, body: dict[str, object]) -> None:
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


ThreadingHTTPServer(("", 8000), Handler).serve_forever()
