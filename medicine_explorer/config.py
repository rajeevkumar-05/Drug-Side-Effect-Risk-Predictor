from dataclasses import dataclass
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_path: Path
    runtime_dir: Path
    source_path: Path

    @classmethod
    def from_env(cls):
        return cls(
            Path(os.getenv("MEDICINE_DATA_PATH", str(ROOT / "data/Medicine_Details.csv"))),
            Path(os.getenv("MEDICINE_RUNTIME_DIR", str(ROOT / ".runtime"))),
            Path(os.getenv("MEDICINE_SOURCE_PATH", str(ROOT / "data/source.json"))),
        )

    def prepare(self):
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        return self
