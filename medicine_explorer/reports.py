from datetime import datetime, timezone
import json


NOTICE = "Medicine information for education. Not a diagnosis, prescription, or personal risk estimate."


def report_payload(records, metadata):
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "notice": NOTICE,
            "catalogue_version": metadata["sha256"], "source": metadata["source"],
            "source_updated_at": metadata["source"].get("source_updated_at"),
            "medicines": records,
            "interpretation": "Side effects are original catalogue text, not model predictions. No complete-list or safety claim is made."}


def json_report(records, metadata):
    return json.dumps(report_payload(records, metadata), ensure_ascii=False, indent=2)


def text_report(records, metadata):
    payload = report_payload(records, metadata)
    lines = ["MEDICINE EXPLORER • INFORMATION REPORT", NOTICE,
             f"Generated (UTC): {payload['generated_at']}",
             f"Catalogue version: {metadata['sha256'][:12]}",
             "Source: " + metadata["source"].get("name", "Local catalogue"),
             "Source publication date: " + str(metadata["source"].get("source_updated_at") or "Unknown"), ""]
    for record in records:
        lines += [record["name"], "=" * 50, f"Record: {record['id']}",
                  f"Manufacturer: {record['manufacturer']}", f"Composition: {record['composition']}",
                  f"Uses (catalogue text): {record['uses']}",
                  f"Side effects (catalogue text): {record['side_effects']}", ""]
    lines += ["The catalogue may be incomplete or outdated. An empty result does not establish safety.",
              "Comparison does not rank medicines by safety or establish interactions."]
    return "\n".join(lines)
