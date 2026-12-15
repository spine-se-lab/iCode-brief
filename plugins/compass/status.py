"""Show a saved Compass session without importing iCode or running a model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def snapshot(session: Path) -> dict:
    path = session / "extension-data" / "compass" / "session.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("format") != "compass-session-v1" or document["state"].get("version") != 1:
        raise ValueError("Unknown Compass checkpoint")
    saved = document["state"]
    delivery = saved.get("delivery", {})
    latest = delivery.get("latest") or {}
    core = (saved.get("core") or {}).get("compass_brief", {})
    state = core.get("claims", {}).get("state", {})
    return {
        "goal": core.get("goal", {}).get("description", ""),
        "processed_evidence": state.get("processed_evidence_seq", 0),
        "revision": state.get("revision", 0),
        "queued_observations": len(saved.get("pending", [])),
        "deferred": saved.get("standalone_pending_maintenance"),
        "pending_delivery": latest.get("sequence", 0) > delivery.get("requested_sequence", 0),
        "retry_through_seq": saved.get("retry_through_seq"),
        "maintenance_error": state.get("last_maintenance_error", ""),
        "assessments": {
            key: "expired" if item.get("expired") else item["status"]
            for key, item in state.get("requirement_status", {}).items()
        },
        "brief": latest.get("text", ""),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="iCode session directory containing extension-data/")
    try:
        print(json.dumps(snapshot(parser.parse_args().session), indent=2, ensure_ascii=False))
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        parser.error("Cannot read a Compass snapshot for this session.")
