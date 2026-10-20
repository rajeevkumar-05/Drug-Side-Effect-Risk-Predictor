from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from medicine_explorer.api import app, get_catalog
from medicine_explorer.catalog import Catalog
from medicine_explorer.config import ROOT, Settings


class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=ROOT / ".audit_tmp")
        cls.catalog = Catalog(Settings(ROOT / "data/Medicine_Details.csv", Path(cls.temp.name), ROOT / "data/source.json"))
        cls.catalog.ensure_ready()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        # Patch the service factory so lifespan and routes use the isolated catalogue.
        from unittest.mock import patch
        self.patch = patch("medicine_explorer.api.get_catalog", return_value=self.catalog)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.client = TestClient(app)

    def test_health_search_detail_and_metadata(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["records"], 11741)
        self.assertIn("X-Request-ID", response.headers)
        result = self.client.get("/v1/medicines", params={"q": "paracetamol", "limit": 3}).json()
        self.assertEqual(len(result["items"]), 3)
        detail = self.client.get("/v1/medicines/" + result["items"][0]["id"])
        self.assertEqual(detail.json(), result["items"][0])
        self.assertIn("source", self.client.get("/v1/catalogue").json())

    def test_validation_and_private_data_boundaries(self):
        for params in ({"limit": 1000}, {"offset": -1}, {"q": "x" * 201}):
            self.assertEqual(self.client.get("/v1/medicines", params=params).status_code, 422)
        self.assertEqual(self.client.get("/v1/medicines/missing").status_code, 404)
        self.assertEqual(self.client.get("/users").status_code, 404)
        self.assertEqual(self.client.post("/v1/medicines", json={}).status_code, 405)
