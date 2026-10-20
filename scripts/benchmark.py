"""Measure local catalogue construction, warm queries, and concurrent reads."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from medicine_explorer.catalog import Catalog
from medicine_explorer.config import Settings


def main():
    scratch = ROOT / ".audit_tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        catalog = Catalog(Settings(ROOT / "data/Medicine_Details.csv", Path(directory), ROOT / "data/source.json"))
        started = time.perf_counter()
        catalog.ensure_ready()
        cold = time.perf_counter() - started
        queries = ["paracetamol", "metformin", "Augmentin", "500mg", "", "cetirizine", "not-a-drug-123456"]

        def search(i):
            query = queries[i % len(queries)]
            started = time.perf_counter()
            result = catalog.search(query)
            assert result["total"] >= len(result["items"])
            return (time.perf_counter() - started) * 1000

        warm = [search(i) for i in range(70)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            concurrent = list(pool.map(search, range(112)))

        def summarize(values):
            return {"median_ms": round(statistics.median(values), 2),
                    "p95_ms": round(sorted(values)[int(.95 * (len(values) - 1))], 2), "queries": len(values)}

        result = {"measured_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                  "python": sys.version.split()[0], "catalogue_records": catalog.metadata()["records"],
                  "cold_import_seconds": round(cold, 3), "warm_sequential": summarize(warm),
                  "eight_reader_threads": summarize(concurrent),
                  "scope": "Local database operations only; excludes browser/network/render time. No claim of distributed scalability."}
        destination = ROOT / ".runtime/benchmark.json"
        destination.parent.mkdir(exist_ok=True)
        destination.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
