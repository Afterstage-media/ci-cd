"""Private streaming HTTP adapter for clamd's INSTREAM protocol."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import socket
import struct
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BYTES = int(os.getenv("MEDIA_SCANNER_MAX_BYTES", str(200 * 1024 * 1024)))
TOKEN = os.environ.get("MEDIA_SCANNER_TOKEN", "")
CLAMD_HOST = os.environ.get("CLAMD_HOST", "clamav")
CLAMD_PORT = int(os.environ.get("CLAMD_PORT", "3310"))
SCAN_TIMEOUT = int(os.environ.get("MEDIA_SCANNER_TIMEOUT_SECONDS", "600"))
MAX_SIGNATURE_AGE_SECONDS = int(os.environ.get("MEDIA_SCANNER_MAX_SIGNATURE_AGE_SECONDS", "604800"))
SCAN_SLOTS = threading.BoundedSemaphore(int(os.getenv("MEDIA_SCANNER_CONCURRENCY", "2")))


def media_magic_matches(content_type: str, prefix: bytes) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "image/jpeg":
        return prefix.startswith(b"\xff\xd8\xff")
    if media_type == "image/png":
        return prefix.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/webp":
        return len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP"
    if media_type == "image/gif":
        return prefix.startswith((b"GIF87a", b"GIF89a"))
    if media_type in ("video/mp4", "video/quicktime"):
        return len(prefix) >= 12 and prefix[4:8] == b"ftyp"
    if media_type == "video/webm":
        return prefix.startswith(b"\x1a\x45\xdf\xa3")
    return False


def clamd_command(command: bytes) -> str:
    with socket.create_connection((CLAMD_HOST, CLAMD_PORT), timeout=3) as sock:
        sock.settimeout(3)
        sock.sendall(b"z" + command + b"\0")
        response = bytearray()
        while not response.endswith(b"\0") and len(response) < 1024:
            chunk = sock.recv(1024)
            if not chunk:
                break
            response.extend(chunk)
        return bytes(response).rstrip(b"\0\r\n").decode("utf-8", "replace")


def clamd_signature_info() -> dict | None:
    response = clamd_command(b"VERSION")
    match = re.fullmatch(r"ClamAV ([^/\s]+)/([0-9]+)/(.+)", response)
    if not match or int(match.group(2)) <= 0:
        return None
    try:
        signature_date = datetime.strptime(match.group(3), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    age_seconds = int((datetime.now(timezone.utc) - signature_date).total_seconds())
    return {
        "engineVersion": match.group(1),
        "signatureVersion": int(match.group(2)),
        "signatureUpdatedAt": match.group(3),
        "signatureAgeSeconds": max(age_seconds, 0),
        "signaturesFresh": -300 <= age_seconds <= MAX_SIGNATURE_AGE_SECONDS,
    }


def clamd_readiness() -> tuple[dict | None, str | None]:
    try:
        signatures = clamd_signature_info()
    except OSError:
        return None, "clamav_unavailable"
    if signatures is None:
        return None, "clamav_signatures_unavailable"
    if not signatures["signaturesFresh"]:
        return signatures, "clamav_signatures_stale"
    return signatures, None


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
        signatures, error = clamd_readiness()
        payload = {"status": "ok" if error is None else "unavailable"}
        if signatures:
            payload["clamav"] = signatures
        if error:
            payload["error"] = error
        self.reply(200 if error is None else 503, payload)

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
        media_type = self.headers.get("X-Afterstage-Content-Type", self.headers.get("Content-Type", ""))
        if not media_type:
            self.reply(415, {"error": "media_type_required"})
            return
        _, readiness_error = clamd_readiness()
        if readiness_error:
            self.reply(503, {"error": readiness_error})
            return
        if not SCAN_SLOTS.acquire(blocking=False):
            self.reply(503, {"error": "scanner_busy"})
            return
        digest = hashlib.sha256()
        scanned = 0
        self.connection.settimeout(SCAN_TIMEOUT)
        try:
            first = self.rfile.read(min(64 * 1024, expected))
            if not first:
                raise ValueError("truncated_request")
            if not media_magic_matches(media_type, first):
                self.reply(415, {"error": "media_signature_mismatch"})
                return
            with socket.create_connection((CLAMD_HOST, CLAMD_PORT), timeout=10) as clamd:
                clamd.settimeout(SCAN_TIMEOUT)
                clamd.sendall(b"zINSTREAM\0")
                scanned += len(first)
                digest.update(first)
                clamd.sendall(struct.pack("!I", len(first)) + first)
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
                self.reply(200, {
                    "result": "infected",
                    "reason": "malware_detected",
                    "bytesScanned": scanned,
                    "sha256": digest.hexdigest(),
                })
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
