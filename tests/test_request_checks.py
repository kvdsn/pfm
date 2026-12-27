import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.pfm.server import create_app

JSON = {"Content-Type": "application/json"}


class RequestCheckTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PFM_BACKUP_DIR", None)
        os.environ.pop("PFM_HOME", None)
        os.environ["PFM_ALLOWED_HOSTS"] = "Mini.example.ts.net, other.example"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = create_app(self.root / "finance.sqlite3", self.root / "dist")

    def client(self, base_url="http://127.0.0.1:8000"):
        client = TestClient(self.app, base_url=base_url)
        self.addCleanup(client.close)
        return client

    def test_answers_on_this_computer_and_the_configured_names(self):
        for base_url in ("http://127.0.0.1:8000", "http://localhost:8000", "https://mini.example.ts.net:8443", "https://other.example"):
            self.assertEqual(self.client(base_url).get("/api/health").status_code, 200, base_url)
        for base_url in ("http://unknown.example", "http://mini.example.ts.net.unknown.example", "http://192.0.2.1:8000"):
            self.assertEqual(self.client(base_url).get("/api/health").status_code, 400, base_url)

    def test_answers_only_on_this_computer_by_default(self):
        del os.environ["PFM_ALLOWED_HOSTS"]
        self.app = create_app(self.root / "finance.sqlite3", self.root / "dist")
        self.assertEqual(self.client().get("/api/health").status_code, 200)
        self.assertEqual(self.client("https://mini.example.ts.net").get("/api/health").status_code, 400)

    def test_writes_need_json_even_without_a_body(self):
        client = self.client()
        restore = "/api/backups/missing.sqlite3/restore"
        for headers in ({}, {"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}):
            response = client.post(restore, headers=headers)
            self.assertEqual(response.status_code, 403, headers)
            self.assertIn("Reload the page", response.json()["detail"])
        self.assertEqual(client.post(restore, headers=JSON).status_code, 404)
        self.assertEqual(client.post(restore, headers={"Content-Type": "application/json; charset=utf-8"}).status_code, 404)
        self.assertEqual(client.delete("/api/imports/999").status_code, 403)

    def test_writes_need_the_same_origin(self):
        body = {"account_type": "personal", "name": "Hobby"}
        for base_url, own in (("http://127.0.0.1:8000", "http://127.0.0.1:8000"), ("https://mini.example.ts.net:8443", "https://mini.example.ts.net:8443")):
            client = self.client(base_url)
            for origin in ("https://unknown.example", "null", "http://127.0.0.1:9999", "https://mini.example.ts.net"):
                self.assertEqual(client.post("/api/categories", json=body, headers={"Origin": origin}).status_code, 403, origin)
            created = client.post("/api/categories", json={**body, "name": base_url}, headers={"Origin": own})
            self.assertEqual(created.status_code, 201, created.text)

    def test_file_upload_needs_only_the_same_origin(self):
        client = self.client()
        url = "/api/import/preview"
        for headers in ({}, {"Content-Type": "text/csv"}, {"Origin": "http://127.0.0.1:8000"}):
            self.assertEqual(client.post(url, content=b"not a bank export", headers=headers).status_code, 400, headers)
        self.assertEqual(client.post(url, content=b"x", headers={"Origin": "https://unknown.example"}).status_code, 403)

    def test_reading_needs_neither(self):
        self.assertEqual(self.client().get("/api/health", headers={"Origin": "https://unknown.example"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
