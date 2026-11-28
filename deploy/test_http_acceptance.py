"""Regression checks for the release acceptance HTTP client on loopback."""

import json
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from deploy.deploy_release import DeploymentError, check_http


USER_AGENT = "WhichWay-Release-Healthcheck/1.0"
RESPONSES = {
    "/health": (200, b'{"status": "ok"}'),
    "/ugv": (200, b"UGV endpoint fixture"),
    "/forbidden": (403, b""),
    "/operator": (401, b""),
    "/private": (404, b""),
    "/redirect": (302, b""),
    "/malformed-health": (200, b"{"),
    "/wrong-health-shape": (200, b'["ok"]'),
    "/unhealthy": (200, b'{"status": "degraded"}'),
}


class HTTPAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Fixture(BaseHTTPRequestHandler):
            def do_GET(self):
                cls.requests.append((self.path, self.headers.get_all("User-Agent")))
                status, body = RESPONSES[self.path]
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/health")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        cls.requests = []
        server = HTTPServer(("127.0.0.1", 0), Fixture)
        cls.addClassCleanup(server.server_close)
        cls.base_url = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)

    def setUp(self):
        self.requests.clear()

    def test_sends_exact_user_agent_for_health_and_availability_probes(self):
        check_http(self.base_url + "/health", 200, health=True)
        check_http(self.base_url + "/ugv", 200)
        self.assertEqual(self.requests, [("/health", [USER_AGENT]), ("/ugv", [USER_AGENT])])

    def test_valid_health_json_passes(self):
        check_http(self.base_url + "/health", 200, health=True)

    def test_forbidden_is_rejected(self):
        with self.assertRaisesRegex(DeploymentError, "expected 200, got 403"):
            check_http(self.base_url + "/forbidden", 200, health=True)

    def test_redirect_is_rejected_without_following_it(self):
        with self.assertRaisesRegex(DeploymentError, "expected 200, got 302"):
            check_http(self.base_url + "/redirect", 200, health=True)
        self.assertEqual([path for path, _ in self.requests], ["/redirect"])

    def test_invalid_health_payloads_are_rejected(self):
        with self.assertRaises(json.JSONDecodeError):
            check_http(self.base_url + "/malformed-health", 200, health=True)
        for path in ("/wrong-health-shape", "/unhealthy"):
            with self.subTest(path=path), self.assertRaisesRegex(DeploymentError, "Unhealthy response"):
                check_http(self.base_url + path, 200, health=True)

    def test_expected_unauthorized_and_not_found_are_accepted(self):
        check_http(self.base_url + "/operator", 401)
        check_http(self.base_url + "/private", 404)


if __name__ == "__main__":
    unittest.main()
