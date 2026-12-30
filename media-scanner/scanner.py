"""Private streaming HTTP adapter for clamd's INSTREAM protocol."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BYTES = int(os.getenv("MEDIA_SCANNER_MAX_BYTES", str(200 * 1024 * 1024)))
TOKEN = os.environ.get("MEDIA_SCANNER_TOKEN", "")
CLAMD_HOST = os.environ.get("CLAMD_HOST", "clamav")
CLAMD_PORT = int(os.environ.get("CLAMD_PORT", "3310"))
SCAN_TIMEOUT = int(os.environ.get("MEDIA_SCANNER_TIMEOUT_SECONDS", "600"))
SCAN_SLOTS = threading.BoundedSemaphore(int(os.getenv("MEDIA_SCANNER_CONCURRENCY", "2")))


def clamd_ping() -> bool:
    with socket.create_connection((CLAMD_HOST, CLAMD_PORT), timeout=3) as sock:
        sock.settimeout(3)
        sock.sendall(b"zPING\0")
        return sock.recv(64).strip(b"\0\r\n") == b"PONG"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status: int, payload: dict) -> None:
        self.close_connection = True
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path != "/health":
            self.reply(404, {"error": "not_found"})
            return
        try:
            available = clamd_ping()
            self.reply(200 if available else 503, {"status": "ok" if available else "unavailable"})
        except OSError:
            self.reply(503, {"status": "unavailable"})

    def do_POST(self) -> None:
        if self.path != "/scan":
            self.reply(404, {"error": "not_found"})
            return
        supplied = self.headers.get("Authorization", "")
        if not TOKEN or not hmac.compare_digest(supplied, f"Bearer {TOKEN}"):
            self.reply(401, {"error": "unauthorized"})
            return
        raw_length = self.headers.get("Content-Length", "")
        if not raw_length.isdecimal():
            self.reply(411, {"error": "content_length_required"})
            return
        expected = int(raw_length)
        if expected <= 0 or expected > MAX_BYTES:
            self.reply(413, {"error": "scan_size_not_allowed"})
            return
        if not SCAN_SLOTS.acquire(blocking=False):
            self.reply(503, {"error": "scanner_busy"})
            return
        digest = hashlib.sha256()
        scanned = 0
        self.connection.settimeout(SCAN_TIMEOUT)
        try:
            with socket.create_connection((CLAMD_HOST, CLAMD_PORT), timeout=10) as clamd:
                clamd.settimeout(SCAN_TIMEOUT)
                clamd.sendall(b"zINSTREAM\0")
                while scanned < expected:
                    chunk = self.rfile.read(min(64 * 1024, expected - scanned))
                    if not chunk:
                        raise ValueError("truncated_request")
                    scanned += len(chunk)
                    digest.update(chunk)
                    clamd.sendall(struct.pack("!I", len(chunk)) + chunk)
                clamd.sendall(struct.pack("!I", 0))
                response = bytearray()
                while not response.endswith(b"\0") and len(response) < 4096:
                    data = clamd.recv(1024)
                    if not data:
                        break
                    response.extend(data)
            message = bytes(response).rstrip(b"\0\r\n").decode("utf-8", "replace")
            if message.endswith(": OK"):
                self.reply(200, {"result": "clean", "bytesScanned": scanned, "sha256": digest.hexdigest()})
            elif message.endswith(" FOUND"):
                self.reply(200, {"result": "infected", "reason": "malware_detected"})
            else:
                self.reply(503, {"error": "scanner_indeterminate"})
        except (OSError, ValueError):
            self.reply(503, {"error": "scanner_unavailable"})
        finally:
            SCAN_SLOTS.release()

    def log_message(self, _format: str, *_args: object) -> None:
        return


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("MEDIA_SCANNER_TOKEN is required")
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
