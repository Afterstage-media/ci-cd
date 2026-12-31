"""Real clamd integration checks using only synthetic EICAR fixtures."""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import socket
import struct
import threading
import time
import zlib
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

TOKEN = os.environ.get("MEDIA_SCANNER_TOKEN", "")
if not TOKEN:
    raise SystemExit("MEDIA_SCANNER_TOKEN is required for the synthetic integration test")

spec = importlib.util.spec_from_file_location("media_scanner_integration", Path(__file__).with_name("scanner.py"))
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
EICAR_SHA256 = "275a021bbfb6489e54d471899f7db9d1663fc695ec2fe2a2c4538aabf651fd0f"


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def clean_png() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(b"\0\xff\0\0\xff"))
        + png_chunk(b"IEND", b"")
    )


def zip_containing_eicar() -> bytes:
    result = io.BytesIO()
    entry = zipfile.ZipInfo("eicar.com", date_time=(1980, 1, 1, 0, 0, 0))
    entry.compress_type = zipfile.ZIP_STORED
    with zipfile.ZipFile(result, "w") as archive:
        archive.writestr(entry, EICAR)
    return result.getvalue()


def http_request(
    port: int, method: str, path: str, payload: bytes | None = None, content_type: str = "image/png"
) -> tuple[int, dict]:
    headers = {}
    if payload is not None:
        headers = {
            "Authorization": f"Bearer {TOKEN}",
            "Content-Length": str(len(payload)),
            "X-Afterstage-Content-Type": content_type,
        }
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=scanner.SCAN_TIMEOUT + 10)
    connection.request(method, path, body=payload, headers=headers)
    response = connection.getresponse()
    result = json.loads(response.read())
    status = response.status
    connection.close()
    return status, result


def assert_scan(port: int, payload: bytes, result: str, content_type: str = "image/png") -> dict:
    status, body = http_request(port, "POST", "/scan", payload, content_type)
    assert status == 200, (status, body)
    assert body.get("result") == result, body
    assert body.get("bytesScanned") == len(payload), body
    assert body.get("sha256") == hashlib.sha256(payload).hexdigest(), body
    return body


def wait_for_loaded_signatures() -> dict:
    deadline = time.monotonic() + int(os.environ.get("MEDIA_SCANNER_SIGNATURE_WAIT_SECONDS", "300"))
    while time.monotonic() < deadline:
        try:
            info = scanner.clamd_signature_info()
            if info is not None:
                return info
        except OSError:
            pass
        time.sleep(2)
    raise AssertionError("ClamAV did not expose a loaded signature database before timeout")


assert len(EICAR) == 68
assert hashlib.sha256(EICAR).hexdigest() == EICAR_SHA256
loaded_signatures = wait_for_loaded_signatures()
test_signature_age_limit = scanner.MAX_SIGNATURE_AGE_SECONDS

server = ThreadingHTTPServer(("127.0.0.1", 0), scanner.Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    # Verify the production seven-day readiness boundary against the real database.
    scanner.MAX_SIGNATURE_AGE_SECONDS = 604800
    production_health_status, production_health = http_request(server.server_port, "GET", "/health")
    if loaded_signatures["signatureAgeSeconds"] > 604800:
        assert production_health_status == 503, production_health
        assert production_health.get("error") == "clamav_signatures_stale", production_health
        denied_status, denied = http_request(server.server_port, "POST", "/scan", EICAR)
        assert denied_status == 503 and denied.get("error") == "clamav_signatures_stale", denied
    else:
        assert production_health_status == 200, production_health
    scanner.MAX_SIGNATURE_AGE_SECONDS = test_signature_age_limit

    health_status, health = http_request(server.server_port, "GET", "/health")
    assert health_status == 200, (health_status, health)
    clamav = health.get("clamav", {})
    assert isinstance(clamav.get("signatureVersion"), int) and clamav["signatureVersion"] > 0, health

    # Scan canonical EICAR and ZIP bytes directly with the real clamd INSTREAM protocol.
    # The private HTTP API enforces a media signature; the clean PNG goes through the
    # same HTTP route used by the backend while canonical EICAR and ZIP stay byte-exact.
    def scan_direct(payload: bytes) -> str:
        with socket.create_connection((scanner.CLAMD_HOST, scanner.CLAMD_PORT), timeout=10) as clamd:
            clamd.sendall(b"zINSTREAM\0")
            clamd.sendall(struct.pack("!I", len(payload)) + payload + struct.pack("!I", 0))
            result = bytearray()
            while not result.endswith(b"\0"):
                chunk = clamd.recv(1024)
                if not chunk:
                    break
                result.extend(chunk)
        return bytes(result).rstrip(b"\0\r\n").decode()

    canonical_direct = scan_direct(EICAR)
    assert canonical_direct.endswith(" FOUND"), canonical_direct
    archive_bytes = zip_containing_eicar()
    archive_direct = scan_direct(archive_bytes)
    assert archive_direct.endswith(" FOUND"), archive_direct
    clean_bytes = clean_png()
    clean = assert_scan(server.server_port, clean_bytes, "clean")

    print(json.dumps({
        "result": "ok",
        "clamav": clamav,
        "canonicalEicar": {"bytes": len(EICAR), "sha256": EICAR_SHA256, "result": canonical_direct},
        "validZipWithEicar": {
            "bytes": len(archive_bytes),
            "sha256": hashlib.sha256(archive_bytes).hexdigest(),
            "result": archive_direct,
        },
        "cleanPng": {
            "bytes": len(clean_bytes),
            "sha256": hashlib.sha256(clean_bytes).hexdigest(),
            "result": clean["result"],
        },
        "limits": {
            "scannerMaxBytes": scanner.MAX_BYTES,
            "scannerTimeoutSeconds": scanner.SCAN_TIMEOUT,
            "scannerConcurrency": scanner.SCAN_SLOTS._initial_value,
            "maxSignatureAgeSeconds": scanner.MAX_SIGNATURE_AGE_SECONDS,
        },
    }, sort_keys=True))
finally:
    server.shutdown()
    server.server_close()
