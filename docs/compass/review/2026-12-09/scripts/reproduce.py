"""Offline regression and control for moving repository source into a temporary directory."""

import asyncio
import json
import sys

from icode_compass_bundle.extensions.compass.implementation.claims.store import ClaimDelta, ClaimStore, NewClaim
from icode_compass_bundle.extensions.compass.implementation.evidence.observation import (
    ToolObservation,
    record_observation,
)
from icode_compass_bundle.extensions.compass.implementation.evidence.tracker import EvidenceTracker


async def case(command):
    tracker = EvidenceTracker()
    await record_observation(
        tracker,
        ToolObservation(
            tool_name="bash",
            tool_kind="shell",
            arguments={"command": "pytest tests/test_main.py"},
            result="1 passed",
            exit_code=0,
            working_dir="/repo",
        ),
    )
    store = ClaimStore(
        evidence_lookup=lambda ref: next((e for e in tracker.snapshot() if ref == f"E-{e.sequence:03d}"), None)
    )
    await store.commit(
        ClaimDelta(
            new_claims=(
                NewClaim(
                    statement="Main behaviour passes its existing repository test (1 passed).",
                    kind="observation",
                    evidence_refs=("E-001",),
                ),
            ),
            requirement_coverage=(("R1", ("<new:0>",)),),
        ),
        phase="test",
        evidence_delta_ids=frozenset({"E-001"}),
        processed_evidence_seq=1,
        processed_step=1,
        requirement_ids=frozenset({"R1"}),
    )
    await record_observation(
        tracker,
        ToolObservation(
            tool_name="bash",
            tool_kind="shell",
            arguments={"command": command},
            result="1 passed",
            exit_code=0,
            working_dir="/repo",
        ),
    )
    projected = store.snapshot_for_review(frozenset({"E-002"}), repo_path="/repo")
    return {
        "command": command,
        "evidence": [(e.sequence, e.kind, e.action_class, e.deleted_files) for e in tracker.snapshot()],
        "active_claim_ids": projected.state.active_ids,
        "C-001_needs_refresh": projected.claims[0].needs_refresh,
        "R1_coverage": projected.state.requirement_coverage["R1"].level,
    }


async def main():
    sys.stdout.write(
        json.dumps(
            [
                await case("mv src/main.py /tmp/main.py && pytest tests/test_other.py"),
                await case("mv src/main.py backup.py && pytest tests/test_other.py"),
            ],
            indent=2,
        )
        + "\n"
    )


asyncio.run(main())
