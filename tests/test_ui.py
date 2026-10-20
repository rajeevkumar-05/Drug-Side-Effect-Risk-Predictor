from pathlib import Path
from unittest.mock import patch
import os
import sys
import tempfile
import time
import unittest
from medicine_explorer.config import ROOT

SCRATCH = ROOT / ".audit_tmp"
SCRATCH.mkdir(exist_ok=True)
# AppTest allocates a temporary directory on import. Keep it in the workspace.
tempfile.tempdir = str(SCRATCH)
from streamlit.testing.v1 import AppTest


class UITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {"MEDICINE_RUNTIME_DIR": self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        self.assert_no_exception()

    def assert_no_exception(self):
        self.assertEqual([x.message for x in self.app.exception], [])

    def button(self, label):
        return next(b for b in self.app.button if b.label == label)

    def test_search_detail_compare_and_source_page(self):
        self.app.text_input(key="search_input").set_value("Augmentin")
        self.button("Search catalogue").click().run()
        self.assert_no_exception()
        self.assertTrue(any("matching records" in c.value for c in self.app.caption))
        details = next(b for b in self.app.button if b.label == "View details")
        details.click().run()
        self.assert_no_exception()
        self.assertIn("Augmentin", self.app.title[0].value)
        self.assertTrue(any("Original catalogue wording" in c.value for c in self.app.caption))
        self.button("Add to comparison").click().run()
        self.app.radio(key="route").set_value("Compare").run()
        self.assert_no_exception()
        self.assertTrue(any("Compare medicine" in t.value for t in self.app.title))
        self.assertEqual(len(self.app.session_state["compare_ids"]), 1)
        self.app.radio(key="route").set_value("Data & sources").run()
        self.assert_no_exception()
        self.assertTrue(any("license" in w.value for w in self.app.warning))

    def test_registration_login_saving_and_logout(self):
        self.app.radio(key="route").set_value("Account").run()
        self.app.text_input(key="signup_username").set_value("Demo.User")
        self.app.text_input(key="signup_password").set_value("a memorable sentence")
        self.app.text_input(key="signup_confirm").set_value("a memorable sentence")
        self.button("Create account").click().run()
        self.assert_no_exception()
        self.assertTrue(any("Account created" in s.value for s in self.app.success))
        self.app.text_input(key="login_username").set_value("demo.user")
        self.app.text_input(key="login_password").set_value("a memorable sentence")
        self.button("Sign in").click().run()
        self.assert_no_exception()
        self.assertIsNotNone(self.app.session_state["user"])
        self.app.radio(key="route").set_value("Explore").run()
        next(b for b in self.app.button if b.label == "View details").click().run()
        self.button("Save medicine").click().run()
        self.app.radio(key="route").set_value("Saved medicines").run()
        self.assert_no_exception()
        self.assertTrue(any(b.label == "Remove saved record" for b in self.app.button))
        self.button("Sign out").click().run()
        self.assert_no_exception()
        self.assertIsNone(self.app.session_state["user"])
        self.assertEqual(self.app.session_state["route"], "Explore")
        self.assertEqual(self.app.session_state["compare_ids"], [])

    def test_guest_saved_page_and_voice_image_fallback(self):
        self.app.radio(key="route").set_value("Saved medicines").run()
        self.assertTrue(any("Sign in" in x.value for x in self.app.info))
        self.app.radio(key="route").set_value("Voice & image").run()
        self.assert_no_exception()
        self.app.text_input(key="package_query").set_value("metformin").run()
        self.button("Find catalogue matches").click().run()
        self.assert_no_exception()
        self.assertEqual(self.app.session_state["query"], "metformin")
        self.assertEqual(self.app.session_state["route"], "Explore")

    def test_expired_session_cannot_access_saved_records(self):
        self.app.session_state["user"] = {"id": 999, "username": "expired", "expires_at": time.time() - 10}
        self.app.radio(key="route").set_value("Saved medicines").run()
        self.assert_no_exception()
        self.assertIsNone(self.app.session_state["user"])
        self.assertTrue(any("Sign in" in x.value for x in self.app.info))

    def test_account_page_is_independent_of_catalogue_and_models(self):
        with patch.dict(os.environ, {"MEDICINE_DATA_PATH": str(Path(self.temp.name) / "missing.csv")}):
            app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
            app.session_state["route"] = "Account"
            app.run()
            self.assertEqual([x.message for x in app.exception], [])
            self.assertTrue(any(b.label == "Sign in" for b in app.button))

    def test_deep_link_and_back_navigation(self):
        first = next(b for b in self.app.button if b.label == "View details")
        record_id = first.key.removeprefix("search_open_")
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        app.query_params["medicine"] = record_id
        app.run()
        self.assertEqual(app.session_state["selected_id"], record_id)
        next(b for b in app.button if b.label == "← Back to results").click().run()
        self.assertIsNone(app.session_state["selected_id"])
        self.assertEqual(app.query_params, {})
        self.assertEqual([x.message for x in app.exception], [])
