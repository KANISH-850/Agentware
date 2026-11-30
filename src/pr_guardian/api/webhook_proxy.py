"""Restricted ingress proxy exposing ONLY `POST /webhooks/github` to external tunnels."""

from __future__ import annotations

import http.server
import httpx


def create_restricted_handler(upstream_base: str = "http://127.0.0.1:8000") -> type[http.server.BaseHTTPRequestHandler]:
    class RestrictedWebhookHandler(http.server.BaseHTTPRequestHandler):
        def _deny(self) -> None:
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"detail":"Public ingress restricted to POST /webhooks/github"}')

        def do_GET(self) -> None:
            self._deny()

        def do_PUT(self) -> None:
            self._deny()

        def do_DELETE(self) -> None:
            self._deny()

        def do_PATCH(self) -> None:
            self._deny()

        def do_POST(self) -> None:
            if self.path.split("?", 1)[0] != "/webhooks/github":
                self._deny()
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > 512_000:
                self.send_response(413)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"detail":"Payload exceeds 512KB limit"}')
                return
            raw_body = self.rfile.read(length) if length > 0 else b""
            fwd_headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower() in {"content-type", "x-github-event", "x-github-delivery", "x-hub-signature-256", "user-agent"}
            }
            resp = httpx.post(
                f"{upstream_base.rstrip('/')}/webhooks/github",
                content=raw_body,
                headers=fwd_headers,
                timeout=15.0,
            )
            self.send_response(resp.status_code)
            self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
            self.end_headers()
            self.wfile.write(resp.content)

        def log_message(self, format: str, *args: object) -> None:
            return

    return RestrictedWebhookHandler


def main() -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 8001), create_restricted_handler())
    print("Restricted webhook ingress listening on http://127.0.0.1:8001 (POST /webhooks/github only)")
    server.serve_forever()


if __name__ == "__main__":
    main()
