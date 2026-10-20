from pathlib import Path
import importlib.util
import json
import tempfile
import unittest
from medicine_explorer.config import ROOT
from experiments.train_model import read_rows, train


@unittest.skipUnless(importlib.util.find_spec("sklearn"), "Optional ML dependencies are not installed")
class ExperimentTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".audit_tmp"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)

    def test_unstructured_targets_are_rejected(self):
        path = Path(self.temp.name) / "bad.jsonl"
        path.write_text(json.dumps({"text": "example", "ingredient_group": "group", "side_effects": "effect alpha effect beta"}) + "\n")
        with self.assertRaisesRegex(ValueError, "reviewed list"):
            read_rows(path)

    def test_grouped_training_writes_evaluation_bundle(self):
        rows = [{"text": f"synthetic ingredient group{group} formulation{index} alpha beta",
                 "ingredient_group": f"group{group}",
                 "side_effects": ["synthetic alpha"] if index % 2 else ["synthetic beta"]}
                for group in range(6) for index in range(6)]
        path = Path(self.temp.name) / "reviewed.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        output = Path(self.temp.name) / "artifacts"
        metrics = train(path, output, min_positive=2)
        self.assertEqual(metrics["group_overlap"], 0)
        self.assertGreater(metrics["artifact_bytes"], 0)
        self.assertEqual(len(metrics["per_label"]), 2)
        self.assertTrue((output / "metrics.json").exists())
        train_groups = {rows[i]["ingredient_group"] for i in metrics["split"]["train_indices"]}
        test_groups = {rows[i]["ingredient_group"] for i in metrics["split"]["test_indices"]}
        self.assertFalse(train_groups & test_groups)
