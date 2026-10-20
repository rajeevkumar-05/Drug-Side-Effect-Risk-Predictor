from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import csv
import io
import json
import tempfile
import unittest
import requests
from medicine_explorer.accounts import Accounts, AccountError
from medicine_explorer.catalog import Catalog, ingredients, shared_ingredients
from medicine_explorer.config import ROOT, Settings
from medicine_explorer.labels import LabelClient, LabelError, parse_label_xml
from medicine_explorer.reports import json_report, text_report

SCRATCH = ROOT / ".audit_tmp"
SCRATCH.mkdir(exist_ok=True)


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.settings = Settings(ROOT / "data/Medicine_Details.csv", Path(self.temp.name), ROOT / "data/source.json")


class CatalogTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.catalog = Catalog(self.settings)
        self.catalog.ensure_ready()

    def test_ingestion_deduplicates_without_erasing_variants(self):
        meta = self.catalog.metadata()
        self.assertEqual(meta["source_rows"], 11825)
        self.assertEqual(meta["records"], 11741)
        self.assertEqual(meta["exact_duplicates_removed"], 84)
        self.assertEqual(meta["manufacturers"], 759)
        with self.catalog.connect() as con:
            name, count = con.execute("SELECT name,COUNT(*) FROM medicines GROUP BY name HAVING COUNT(*)>1 LIMIT 1").fetchone()
        result = self.catalog.search(name, limit=100)
        self.assertGreaterEqual(sum(x["name"] == name for x in result["items"]), 2)

    def test_search_identity_and_pagination(self):
        first = self.catalog.search("metformin", limit=4)
        second = self.catalog.search("metformin", limit=4, offset=4)
        self.assertGreater(first["total"], 8)
        self.assertFalse({x["id"] for x in first["items"]} & {x["id"] for x in second["items"]})
        for row in first["items"]:
            self.assertEqual(self.catalog.get(row["id"]), row)
        record = first["items"][0]
        filtered = self.catalog.search("metformin", record["manufacturer"])
        self.assertTrue(all(x["manufacturer"] == record["manufacturer"] for x in filtered["items"]))

    def test_suggestions_do_not_substitute_products(self):
        self.assertEqual(self.catalog.search("augmntin")['total'], 0)
        self.assertTrue(self.catalog.suggestions("augmntin"))
        self.assertIsNone(self.catalog.get("made-up-id"))

    def test_untrusted_query_is_parameterized(self):
        self.catalog.search('" OR 1=1; DROP TABLE medicines; --')
        self.assertEqual(self.catalog.metadata()["records"], 11741)
        self.assertEqual(self.catalog.search("!!!")["total"], 11741)
        with self.assertRaises(ValueError):
            self.catalog.search("x" * 201)

    def test_unchanged_source_does_not_reimport(self):
        before = self.catalog.metadata()["imported_at"]
        self.catalog.ensure_ready()
        self.assertEqual(self.catalog.metadata()["imported_at"], before)

    def test_invalid_import_preserves_last_good_catalogue(self):
        bad = Path(self.temp.name) / "bad.csv"
        bad.write_text("Medicine Name,Composition\nBad,Drug\n", encoding="utf-8")
        service = Catalog(Settings(bad, self.settings.runtime_dir, self.settings.source_path))
        with self.assertRaises(ValueError):
            service.ensure_ready()
        self.assertEqual(self.catalog.metadata()["records"], 11741)

    def test_concurrent_readers_and_ingestion(self):
        def read(_):
            self.catalog.ensure_ready()
            return self.catalog.search("paracetamol")["total"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read, range(8)))
        self.assertTrue(all(x == results[0] and x > 0 for x in results))

    def test_ingredient_overlap_is_conservative(self):
        self.assertEqual(ingredients("Drug A (500mg) + Drug B (10mg)"), ["Drug A", "Drug B"])
        shared = shared_ingredients([{"name": "A", "composition": "Drug A (5mg)"}, {"name": "B", "composition": "Drug A (10mg) + Drug B (5mg)"}])
        self.assertIn("drug a", shared)

    def test_reports_preserve_source_and_limits(self):
        records = self.catalog.search("Augmentin")["items"][:1]
        report = json.loads(json_report(records, self.catalog.metadata()))
        self.assertEqual(report["medicines"][0]["side_effects"], records[0]["side_effects"])
        self.assertIsNone(report["source_updated_at"])
        self.assertIn("does not establish safety", text_report(records, self.catalog.metadata()))


class AccountTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.now = 100000
        self.service = Accounts(self.settings, clock=lambda: self.now)

    def test_normalized_login_and_hashed_storage(self):
        self.service.register("Test.User", "a long password")
        user = self.service.login(" test.user ", "a long password")
        self.assertEqual(user["username"], "Test.User")
        with self.service.connect() as con:
            hashed = con.execute("SELECT password_hash FROM users").fetchone()[0]
        self.assertNotIn(b"a long password", hashed)
        with self.assertRaises(AccountError):
            self.service.register("TEST.USER", "a long password")

    def test_password_limits_do_not_crash(self):
        for password in ("1234", "a" * 73, "🧪" * 20):
            with self.assertRaises(AccountError):
                self.service.register("someone", password)
        with self.assertRaises(AccountError):
            self.service.login("someone", "x" * 300)

    def test_throttling_persists_and_expires(self):
        for _ in range(5):
            with self.assertRaisesRegex(AccountError, "incorrect"):
                self.service.login("missing", "wrong password")
        with self.assertRaisesRegex(AccountError, "Too many"):
            self.service.login("MISSING", "wrong password")
        self.now += 901
        with self.assertRaisesRegex(AccountError, "incorrect"):
            self.service.login("missing", "wrong password")

    def test_isolation_expiry_and_account_deletion(self):
        self.service.register("person_one", "long password one")
        self.service.register("person_two", "long password two")
        first = self.service.login("person_one", "long password one")
        second = self.service.login("person_two", "long password two")
        self.service.save(first["id"], "record-one")
        self.service.remember(first["id"], "record-one")
        self.assertEqual(self.service.saved_ids(second["id"]), [])
        self.assertEqual(self.service.history_ids(second["id"]), [])
        self.assertTrue(self.service.valid_session(first))
        self.now += 3601
        self.assertFalse(self.service.valid_session(first))
        with self.assertRaises(AccountError):
            self.service.delete_account(first["id"], "wrong password")
        self.service.delete_account(first["id"], "long password one")
        self.assertEqual(self.service.saved_ids(first["id"]), [])
        self.assertEqual(self.service.history_ids(first["id"]), [])
        self.assertEqual(self.service.saved_ids(second["id"]), [])

    def test_history_is_bounded_and_favourites_idempotent(self):
        self.service.register("user123", "a long password")
        user = self.service.login("user123", "a long password")
        for i in range(55):
            self.service.remember(user["id"], str(i))
        self.assertEqual(len(self.service.history_ids(user["id"])), 20)
        with self.service.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM history").fetchone()[0], 50)
        self.service.save(user["id"], "x")
        self.service.save(user["id"], "x")
        self.assertEqual(self.service.saved_ids(user["id"]), ["x"])
        self.service.remove(user["id"], "x")
        self.assertEqual(self.service.saved_ids(user["id"]), [])


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield self.payload

    def close(self):
        pass


class LabelTests(ServiceCase):
    SETID = "1efe378e-fee1-4ae9-8ea5-0fe2265fe2d8"

    def test_cache_refresh_and_offline_fallback(self):
        now = [100000]
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            self.assertEqual(kwargs["timeout"], (3.05, 12))
            return FakeResponse(json.dumps({"data": [{"setid": self.SETID, "title": "Example label", "published_date": "Oct 20, 2026"}]}).encode())
        client = LabelClient(self.settings, request_get=get, clock=lambda: now[0])
        self.assertFalse(client.search("example")["cached"])
        self.assertTrue(client.search("EXAMPLE")["cached"])
        self.assertEqual(len(calls), 1)
        client.search("example", force=True)
        self.assertEqual(len(calls), 2)
        def offline(*args, **kwargs):
            raise requests.ConnectionError("offline")
        client.request_get = offline
        now[0] += 90000
        result = client.search("example")
        self.assertTrue(result["stale"])
        self.assertIsNotNone(result["error"])
        with self.assertRaises(LabelError):
            client.search("uncached")

    def test_invalid_identifier_cannot_request_arbitrary_urls(self):
        client = LabelClient(self.settings, request_get=lambda *a, **k: self.fail("should not request"))
        with self.assertRaises(LabelError):
            client.label("../../private")

    def test_xml_extracts_plain_text_and_blocks_entities(self):
        xml = b'''<document xmlns="urn:hl7-org:v3"><effectiveTime value="20260101"/><component><section><code code="34084-4"/><text><paragraph>Nausea and <content>abdominal pain</content>.</paragraph></text></section></component></document>'''
        result = parse_label_xml(xml)
        self.assertEqual(result["label_effective_date"], "20260101")
        self.assertIn("abdominal pain", result["sections"][0]["text"])
        with self.assertRaises(LabelError):
            parse_label_xml(b'<!DOCTYPE x [<!ENTITY a "b">]><x/>')
        with self.assertRaises(LabelError):
            parse_label_xml(b"not xml")

    def test_oversized_document_is_rejected(self):
        client = LabelClient(self.settings, request_get=lambda *a, **k: FakeResponse(b"x" * 20))
        with self.assertRaises(LabelError):
            client._get_bytes("https://dailymed.nlm.nih.gov/", max_bytes=10)


if __name__ == "__main__":
    unittest.main()
