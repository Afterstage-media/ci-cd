import http.client
import importlib.util
import os
import socketserver
import struct
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

os.environ["MEDIA_SCANNER_TOKEN"] = "test-token"
spec = importlib.util.spec_from_file_location("media_scanner", os.path.join(os.path.dirname(__file__), "scanner.py"))
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class FakeClamdHandler(socketserver.BaseRequestHandler):
    result = b"stream: OK\0"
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

    def with_clamd(self, result, action):
        FakeClamdHandler.result = result
        with FakeClamdServer(("127.0.0.1", 0), FakeClamdHandler) as clamd:
            scanner.CLAMD_HOST, scanner.CLAMD_PORT = clamd.server_address
            thread = threading.Thread(target=clamd.serve_forever, daemon=True)
            thread.start()
            try: return action()
            finally: clamd.shutdown(); clamd.server_close()

    def request(self, auth="Bearer test-token", payload=b"synthetic-media", declared=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        headers = {"Authorization": auth, "Content-Length": str(len(payload) if declared is None else declared)}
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
        self.assertIn(b'"bytesScanned":15', body)

    def test_infected_response_is_not_clean(self):
        status, body = self.with_clamd(b"stream: Eicar-Test-Signature FOUND\0", lambda: self.request(payload=b"synthetic signature"))
        self.assertEqual(status, 200)
        self.assertIn(b'"result":"infected"', body)

    def test_rejects_oversize_before_connecting_to_clamd(self):
        with patch.object(scanner, "MAX_BYTES", 4):
            status, body = self.request(payload=b"12345")
        self.assertEqual(status, 413)


if __name__ == "__main__":
    unittest.main()
