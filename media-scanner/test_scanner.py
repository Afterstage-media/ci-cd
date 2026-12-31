import http.client
import hashlib
import importlib.util
import os
import socketserver
import struct
import threading
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from unittest.mock import patch

os.environ["MEDIA_SCANNER_TOKEN"] = "test-token"
spec = importlib.util.spec_from_file_location("media_scanner", os.path.join(os.path.dirname(__file__), "scanner.py"))
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class FakeClamdHandler(socketserver.BaseRequestHandler):
    result = b"stream: OK\0"
    version = b"ClamAV 1.5.5/28210/Sun Dec 13 06:26:32 2026\0"
    def read_exact(self, count):
        value = bytearray()
        while len(value) < count:
            chunk = self.request.recv(count - len(value))
            if not chunk: return None
            value.extend(chunk)
        return bytes(value)

    def handle(self):
        command = bytearray()
        while not command.endswith(b"\0"):
            chunk = self.request.recv(1)
            if not chunk: return
            command.extend(chunk)
        if command == b"zVERSION\0":
            self.request.sendall(self.version)
            return
        if command == b"zPING\0":
            self.request.sendall(b"PONG\0")
            return
        while True:
            size_bytes = self.read_exact(4)
            if size_bytes is None: return
            size = struct.unpack("!I", size_bytes)[0]
            if size == 0: break
            if self.read_exact(size) is None: return
        self.request.sendall(self.result)


class FakeClamdServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ScannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), scanner.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def with_clamd(self, result, action, version=None):
        FakeClamdHandler.result = result
        if version is None:
            date = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")
            version = f"ClamAV 1.5.5/28210/{date}\0".encode()
        FakeClamdHandler.version = version
        with FakeClamdServer(("127.0.0.1", 0), FakeClamdHandler) as clamd:
            scanner.CLAMD_HOST, scanner.CLAMD_PORT = clamd.server_address
            thread = threading.Thread(target=clamd.serve_forever, daemon=True)
            thread.start()
            try: return action()
            finally: clamd.shutdown(); clamd.server_close()

    def request(self, auth="Bearer test-token", payload=b"\x89PNG\r\n\x1a\nsynthetic-media", declared=None, content_type="image/png"):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        headers = {"Authorization": auth, "Content-Length": str(len(payload) if declared is None else declared), "X-Afterstage-Content-Type": content_type}
        connection.request("POST", "/scan", body=payload, headers=headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def test_requires_authentication_before_scanning(self):
        status, body = self.request(auth="Bearer wrong")
        self.assertEqual(status, 401)
        self.assertIn(b"unauthorized", body)

    def test_streams_content_and_returns_digest_after_clean_scan(self):
        status, body = self.with_clamd(b"stream: OK\0", self.request)
        self.assertEqual(status, 200)
        self.assertIn(b'"result":"clean"', body)
        self.assertIn(b'"bytesScanned":23', body)

    def test_infected_response_is_not_clean(self):
        status, body = self.with_clamd(
            b"stream: Eicar-Test-Signature FOUND\0",
            lambda: self.request(payload=b"\x89PNG\r\n\x1a\nsynthetic signature"),
        )
        self.assertEqual(status, 200)
        self.assertIn(b'"result":"infected"', body)
        self.assertIn(b'"bytesScanned":27', body)
        payload = b"\x89PNG\r\n\x1a\nsynthetic signature"
        self.assertIn(f'"sha256":"{hashlib.sha256(payload).hexdigest()}"'.encode(), body)

    def test_health_reports_loaded_clamav_signature_version(self):
        def health():
            connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
            connection.request("GET", "/health")
            response = connection.getresponse()
            data = response.read()
            connection.close()
            return response.status, data

        status, body = self.with_clamd(b"stream: OK\0", health)
        self.assertEqual(status, 200)
        self.assertIn(b'"signatureVersion":28210', body)
        self.assertIn(b'"engineVersion":"1.5.5"', body)

    def test_health_is_unready_without_loaded_signature_database(self):
        def health():
            connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
            connection.request("GET", "/health")
            response = connection.getresponse()
            data = response.read()
            connection.close()
            return response.status, data

        status, body = self.with_clamd(
            b"stream: OK\0", health, version=b"ClamAV 1.5.5\0"
        )
        self.assertEqual(status, 503)
        self.assertIn(b"clamav_signatures_unavailable", body)

    def test_stale_signature_database_is_unready(self):
        def health():
            connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
            connection.request("GET", "/health")
            response = connection.getresponse()
            data = response.read()
            connection.close()
            return response.status, data

        old_version = b"ClamAV 1.5.5/28210/Sat Jan 01 00:00:00 2000\0"
        with patch.object(scanner, "MAX_SIGNATURE_AGE_SECONDS", 3600):
            status, body = self.with_clamd(b"stream: OK\0", health, version=old_version)
        self.assertEqual(status, 503)
        self.assertIn(b"clamav_signatures_stale", body)

    def test_scan_fails_closed_when_signature_database_is_stale(self):
        old_version = b"ClamAV 1.5.5/28210/Sat Jan 01 00:00:00 2000\0"
        with patch.object(scanner, "MAX_SIGNATURE_AGE_SECONDS", 3600):
            status, body = self.with_clamd(
                b"stream: OK\0",
                lambda: self.request(payload=b"\x89PNG\r\n\x1a\nsynthetic signature"),
                version=old_version,
            )
        self.assertEqual(status, 503)
        self.assertIn(b"clamav_signatures_stale", body)

    def test_unknown_clamd_result_is_fail_closed(self):
        status, body = self.with_clamd(
            b"stream: unexpected response ERROR\0",
            lambda: self.request(payload=b"\x89PNG\r\n\x1a\nsynthetic signature"),
        )
        self.assertEqual(status, 503)
        self.assertIn(b"scanner_indeterminate", body)

    def test_rejects_fake_media_mime_by_magic_bytes(self):
        status, body = self.with_clamd(
            b"stream: OK\0",
            lambda: self.request(payload=b"not really an image", content_type="image/png"),
        )
        self.assertEqual(status, 415)
        self.assertIn(b"media_signature_mismatch", body)

    def test_requires_media_type(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        payload = b"\x89PNG\r\n\x1a\nsynthetic-media"
        connection.request(
            "POST",
            "/scan",
            body=payload,
            headers={"Authorization": "Bearer test-token", "Content-Length": str(len(payload))},
        )
        response = connection.getresponse()
        body = response.read()
        connection.close()
        self.assertEqual(response.status, 415)
        self.assertIn(b"media_type_required", body)

    def test_rejects_oversize_before_connecting_to_clamd(self):
        with patch.object(scanner, "MAX_BYTES", 4):
            status, body = self.request(payload=b"12345")
        self.assertEqual(status, 413)


if __name__ == "__main__":
    unittest.main()
