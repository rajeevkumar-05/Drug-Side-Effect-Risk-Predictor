"""Versioned CSV ingestion and indexed, parameterized catalogue queries."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import csv
import hashlib
import json
import re
import sqlite3
import unicodedata

FIELDS = {
    "name": "Medicine Name", "composition": "Composition", "uses": "Uses",
    "side_effects": "Side_effects", "image_url": "Image URL", "manufacturer": "Manufacturer",
}
SCHEMA_VERSION = "2"


def normalize(value):
    value = unicodedata.normalize("NFKC", str(value)).casefold()
    return " ".join(re.findall(r"[^\W_]+", value, flags=re.UNICODE))


def ingredients(composition):
    """Conservative ingredient-name extraction; never split whitespace-only lists."""
    result = []
    for part in re.split(r"\s*\+\s*|\s+&\s+", composition):
        name = re.sub(r"\([^)]*\)", "", part).strip()
        if name:
            result.append(name)
    return result


def shared_ingredients(records):
    grouped = {}
    for record in records:
        for ingredient in set(normalize(x) for x in ingredients(record["composition"])):
            grouped.setdefault(ingredient, []).append(record["name"])
    return {k: v for k, v in grouped.items() if len(v) > 1}


class Catalog:
    def __init__(self, settings):
        self.settings = settings.prepare()
        self.path = self.settings.runtime_dir / "catalog.sqlite3"

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=30000")
        try:
            yield con
        finally:
            con.close()

    def ensure_ready(self):
        """Atomic transaction: other processes see either the old or new catalogue."""
        raw = self.settings.data_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                current = dict(con.execute("SELECT key,value FROM metadata"))
                if current.get("sha256") == digest and current.get("schema") == SCHEMA_VERSION:
                    con.commit()
                    return
                with self.settings.data_path.open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    if not set(FIELDS.values()).issubset(reader.fieldnames or []):
                        raise ValueError("The catalogue is missing required medicine columns.")
                    rows = list(reader)
                records = {}
                for line, row in enumerate(rows, start=2):
                    if not row["Medicine Name"].strip() or not row["Composition"].strip():
                        raise ValueError(f"Missing product identity on CSV line {line}.")
                    identity = json.dumps(row, sort_keys=True, ensure_ascii=False)
                    record_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
                    values = [row[source].strip() for source in FIELDS.values()]
                    reviews = {}
                    for label in ("Excellent", "Average", "Poor"):
                        try:
                            value = float(row.get(f"{label} Review %", ""))
                            reviews[label] = value if 0 <= value <= 100 else None
                        except (ValueError, TypeError):
                            reviews[label] = None
                    records[record_id] = (record_id, *values, json.dumps(reviews),
                                          normalize(values[0]), normalize(" ".join((values[0], values[1], values[5]))))
                # Validation is complete before any existing catalogue is replaced.
                con.execute("DROP TABLE IF EXISTS medicine_search")
                con.execute("DROP TABLE IF EXISTS medicines")
                con.execute("""CREATE TABLE medicines (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, composition TEXT NOT NULL,
                    uses TEXT NOT NULL, side_effects TEXT NOT NULL, image_url TEXT NOT NULL,
                    manufacturer TEXT NOT NULL, reviews TEXT NOT NULL,
                    normalized_name TEXT NOT NULL, search_text TEXT NOT NULL)""")
                con.executemany("INSERT INTO medicines VALUES (?,?,?,?,?,?,?,?,?,?)", records.values())
                con.execute("CREATE INDEX medicine_name_idx ON medicines(normalized_name)")
                con.execute("CREATE INDEX medicine_manufacturer_idx ON medicines(manufacturer)")
                fts = "true"
                try:
                    con.execute("CREATE VIRTUAL TABLE medicine_search USING fts5(search_text, content='medicines', content_rowid='rowid')")
                    con.execute("INSERT INTO medicine_search(medicine_search) VALUES ('rebuild')")
                except sqlite3.OperationalError as exc:
                    if "no such module" not in str(exc).lower():
                        raise
                    fts = "false"
                metadata = {
                    "sha256": digest, "schema": SCHEMA_VERSION, "source_rows": str(len(rows)),
                    "records": str(len(records)), "exact_duplicates_removed": str(len(rows) - len(records)),
                    "imported_at": datetime.now(timezone.utc).isoformat(), "fts": fts,
                }
                con.execute("DELETE FROM metadata")
                con.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
                con.commit()
            except Exception:
                con.rollback()
                raise

    @staticmethod
    def _record(row):
        if row is None:
            return None
        item = dict(row)
        item["reviews"] = json.loads(item["reviews"])
        item.pop("search_text", None)
        item.pop("normalized_name", None)
        return item

    def metadata(self):
        with self.connect() as con:
            data = dict(con.execute("SELECT key,value FROM metadata"))
            data["manufacturers"] = con.execute("SELECT COUNT(DISTINCT manufacturer) FROM medicines").fetchone()[0]
            data["unique_names"] = con.execute("SELECT COUNT(DISTINCT normalized_name) FROM medicines").fetchone()[0]
        for key in ("records", "source_rows", "exact_duplicates_removed"):
            data[key] = int(data[key])
        try:
            data["source"] = json.loads(self.settings.source_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data["source"] = {"name": "Local catalogue", "source_updated_at": None, "license": "Not established"}
        return data

    def get(self, record_id):
        with self.connect() as con:
            return self._record(con.execute("SELECT * FROM medicines WHERE id=?", (record_id,)).fetchone())

    def manufacturers(self):
        with self.connect() as con:
            return [r[0] for r in con.execute("SELECT DISTINCT manufacturer FROM medicines ORDER BY manufacturer")]

    def search(self, query="", manufacturer="", limit=12, offset=0):
        if len(query) > 200:
            raise ValueError("Use a search of 200 characters or fewer.")
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        tokens = normalize(query).split()[:16]
        params = []
        clauses = []
        join = ""
        with self.connect() as con:
            fts = con.execute("SELECT value FROM metadata WHERE key='fts'").fetchone()[0] == "true"
            if tokens and fts:
                join = " JOIN medicine_search ON medicines.rowid=medicine_search.rowid"
                clauses.append("medicine_search MATCH ?")
                params.append(" AND ".join(f'"{token}"*' for token in tokens))
            else:
                for token in tokens:
                    clauses.append("medicines.search_text LIKE ?")
                    params.append(f"%{token}%")
            if manufacturer:
                clauses.append("medicines.manufacturer=?")
                params.append(manufacturer)
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            total = con.execute("SELECT COUNT(*) FROM medicines" + join + where, params).fetchone()[0]
            order = "CASE WHEN normalized_name=? THEN 0 ELSE 1 END, "
            order += "bm25(medicine_search), " if tokens and fts else ""
            order += "medicines.name COLLATE NOCASE, medicines.id"
            rows = con.execute("SELECT medicines.* FROM medicines" + join + where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                               [*params, normalize(query), limit, offset]).fetchall()
        return {"items": [self._record(row) for row in rows], "total": total, "limit": limit, "offset": offset}

    def suggestions(self, query, manufacturer="", limit=5):
        from rapidfuzz import fuzz, process
        normalized = normalize(query)
        if not normalized or len(normalized) < 3:
            return []
        with self.connect() as con:
            sql = "SELECT name,composition FROM medicines"
            rows = con.execute(sql + (" WHERE manufacturer=?" if manufacturer else ""),
                               (manufacturer,) if manufacturer else ()).fetchall()
            names = sorted({candidate for row in rows for candidate in [row[0], *ingredients(row[1])]})
        matches = process.extract(query, names, processor=normalize, scorer=fuzz.WRatio,
                                  limit=limit, score_cutoff=62)
        return [name for name, _, _ in matches]
