"""Replay Claim invalidation from session 329aad997fc7, without model or tool execution."""

import json
import sys
from dataclasses import replace
from pathlib import Path

from icode_compass_bundle.extensions.compass.implementation.claims.models import parse_claims
from icode_compass_bundle.extensions.compass.implementation.claims.store import _claims_staled_by_changes
from icode_compass_bundle.extensions.compass.implementation.evidence.models import parse_evidence

root = Path(__file__).resolve().parents[1]
data = json.loads((root / "evidence/session-329aad.json").read_text(encoding="utf-8"))
evidence = {f"E-{e.sequence:03d}": e for e in parse_evidence(data["evidence"])}
claims = parse_claims(data["claims"])
original = []
for index, item in enumerate(data["original_new_claims"], 6):
    record = next(c for c in claims.claims if c.id == f"C-{index:03d}")
    original.append(replace(record, evidence_refs=tuple(item["evidence_refs"]), needs_refresh=False))
result = _claims_staled_by_changes(
    tuple(original),
    records={},
    evidence_lookup=evidence.get,
    evidence_delta_ids=frozenset(
        key
        for key, value in evidence.items()
        if data["processed_evidence_seq_before"] < value.sequence <= data["window_end"]
    ),
    processed_evidence_seq=data["processed_evidence_seq_before"],
    repo_path=data["repo_path"],
)
sys.stdout.write(json.dumps(result, indent=2) + "\n")
