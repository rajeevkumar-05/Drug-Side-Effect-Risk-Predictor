"""Validate and atomically import the configured CSV. Suitable for an external scheduler."""
from pathlib import Path
import json
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from medicine_explorer.catalog import Catalog
from medicine_explorer.config import Settings


def main():
    started = time.perf_counter()
    catalog = Catalog(Settings.from_env())
    catalog.ensure_ready()
    result = catalog.metadata()
    result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
