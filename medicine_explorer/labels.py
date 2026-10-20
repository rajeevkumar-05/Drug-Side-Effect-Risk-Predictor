"""On-demand DailyMed references with bounded requests and a persistent cache.

A search result is a candidate reference, never an automatic product match.
"""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import logging
import re
import sqlite3
import time
import uuid
import xml.etree.ElementTree as ET
import requests

log = logging.getLogger(__name__)
BASE = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
NS = {"h": "urn:hl7-org:v3"}
SECTIONS = {
    "34084-4": "Adverse reactions", "34070-3": "Contraindications",
    "43685-7": "Warnings and precautions", "34066-1": "Boxed warning",
    "34067-9": "Indications and usage", "42228-7": "Pregnancy",
    "34071-1": "Warnings", "53414-9": "Pregnancy or breastfeeding",
    "50565-1": "Keep out of reach of children",
}


class LabelError(ValueError):
    pass


def label_url(setid):
    return "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + str(uuid.UUID(setid))


def parse_label_xml(content):
    if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
        raise LabelError("Unsupported label document format.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise LabelError("The source returned an unreadable label.") from exc
    result = []
    for node in root.findall(".//h:section", NS):
        code = node.find("h:code", NS)
        if code is None or code.get("code") not in SECTIONS:
            continue
        text = node.find("h:text", NS)
        if text is None:
            continue
        # Keep original words and punctuation; paragraphs are displayed as plain text.
        plain = re.sub(r"\s+", " ", " ".join(text.itertext())).strip()
        if plain:
            result.append({"title": SECTIONS[code.get("code")], "text": plain[:60000],
                           "truncated": len(plain) > 60000})
    date = root.find("h:effectiveTime", NS)
    return {"sections": result, "label_effective_date": date.get("value", "") if date is not None else ""}


class LabelClient:
    MAX_AGE = 24 * 3600

    def __init__(self, settings, request_get=requests.get, clock=time.time):
        self.path = settings.prepare().runtime_dir / "label_cache.sqlite3"
        self.request_get = request_get
        self.clock = clock
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched REAL NOT NULL)")

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        try:
            with con:
                yield con
        finally:
            con.close()

    def _get_bytes(self, url, params=None, max_bytes=8 * 1024 * 1024):
        response = self.request_get(url, params=params, timeout=(3.05, 12), stream=True,
                                    allow_redirects=False, headers={"User-Agent": "MedicineExplorer/2.0 educational-project"})
        try:
            response.raise_for_status()
            if response.status_code != 200:
                raise LabelError("The source redirected the request. Try again later.")
            pieces, size = [], 0
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > max_bytes:
                    raise LabelError("The source document is too large to preview. Open the original label instead.")
                pieces.append(chunk)
            return b"".join(pieces)
        finally:
            response.close()

    def _cached(self, key, fetch, force=False):
        with self.connect() as con:
            row = con.execute("SELECT payload,fetched FROM cache WHERE key=?", (key,)).fetchone()
        if row and not force and self.clock() - row[1] < self.MAX_AGE:
            return {"data": json.loads(row[0]), "fetched_at": datetime.fromtimestamp(row[1], timezone.utc).isoformat(),
                    "cached": True, "stale": False, "error": None}
        try:
            data = fetch()
            fetched = self.clock()
            with self.connect() as con:
                con.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, json.dumps(data), fetched))
            return {"data": data, "fetched_at": datetime.fromtimestamp(fetched, timezone.utc).isoformat(),
                    "cached": False, "stale": False, "error": None}
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            log.info("DailyMed request failed: %s", type(exc).__name__)
            message = "DailyMed could not be reached or returned an unexpected response. Try again later."
            if isinstance(exc, LabelError):
                message = str(exc)
            if row:
                return {"data": json.loads(row[0]), "fetched_at": datetime.fromtimestamp(row[1], timezone.utc).isoformat(),
                        "cached": True, "stale": True, "error": message}
            raise LabelError(message) from exc

    def search(self, drug_name, force=False):
        query = " ".join(drug_name.strip().split())
        if not 2 <= len(query) <= 120:
            raise LabelError("Enter an ingredient or drug name between 2 and 120 characters.")

        def fetch():
            content = self._get_bytes(BASE + "/spls.json", {"drug_name": query, "pagesize": 10, "page": 1}, 2 * 1024 * 1024)
            payload = json.loads(content)
            results = []
            for item in payload.get("data", []):
                setid = str(uuid.UUID(item["setid"]))
                results.append({"setid": setid, "title": str(item["title"]),
                                "published_date": str(item.get("published_date", "Not supplied")), "url": label_url(setid)})
            return results

        return self._cached("search:" + query.casefold(), fetch, force)

    def label(self, setid, force=False):
        try:
            setid = str(uuid.UUID(setid))
        except ValueError as exc:
            raise LabelError("Invalid label identifier.") from exc
        return self._cached("label:v2:" + setid,
                            lambda: parse_label_xml(self._get_bytes(BASE + "/spls/" + setid + ".xml")), force)
