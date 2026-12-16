# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Reproduce two Compass review findings with fixed offline model replies.

Run from this checkout with uv run. Output contains the inputs, model replies,
observed results and expectations; exit 0 means both reported defects reproduced.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


async def question_sequence():
    from compass.claims.maintenance import ClaimMaintenance
    from compass.claims.models import ClaimRecord, ClaimSnapshot, ClaimState, RequirementCheck, serialize_claims
    from compass.claims.store import ClaimStore
    from compass.evidence.models import EvidenceRecord
    from compass.ports import ModelReply
    from compass.session import CompassSession
    from compass.task_contract.models import GoalConclusion, GoalState

    requirement = "Configuration inherits unspecified values."
    question = "Does the public loader inherit unspecified fields when one local field is set?"
    claim = ClaimRecord(
        "C-001", "Configuration inheritance needs checking.", "stated", "test", 1, evidence_refs=("E-003",)
    )
    initial_check = RequirementCheck(
        "R1", claim.id, requirement, claim.statement, ((requirement, "", "not_stated"),), 1
    )
    store = ClaimStore()
    initial = serialize_claims(
        ClaimSnapshot(
            ClaimState(
                active_ids=(claim.id,), processed_evidence_seq=3, processed_step=3, requirement_checks=(initial_check,)
            ),
            (claim,),
        )
    )
    await store.restore(initial)
    old_output = "Public loader expected x=7,y=8; actual x=7,y=8."
    evidence = [
        EvidenceRecord(sequence=1, step=1, kind="change", outcome="ok", tool_name="shell"),
        EvidenceRecord(sequence=3, step=3, kind="test", outcome="ok", tool_name="shell", excerpt=old_output),
        EvidenceRecord(
            sequence=5,
            step=5,
            kind="test",
            outcome="ok",
            tool_name="shell",
            excerpt="Default loader configuration passed; partial override not tested.",
        ),
    ]
    tracker = SimpleNamespace(
        snapshot=lambda: tuple(evidence),
        created_paths=frozenset,
        recorded_output=AsyncMock(side_effect=lambda item: item.excerpt),
    )
    goals = SimpleNamespace(
        snapshot=lambda: GoalState(
            description="Check public loader behavior",
            conclusions=(GoalConclusion(content=requirement, tag="criteria"),),
        )
    )
    maintenance = ClaimMaintenance(
        event_bus=SimpleNamespace(publish=AsyncMock()),
        store=store,
        evidence_tracker=tracker,
        goal_tracker=goals,
        session_id="probe",
    )
    base = {
        "requirement_id": "R1",
        "claim_id": claim.id,
        "items": [{"requirement_item": requirement, "claim_item": "", "relation": "not_stated"}],
        "verdict": "consistent",
        "incompatibility": "",
        "requirement_excerpt": requirement,
        "claim_excerpt": "",
    }
    rounds = []

    async def maintain(ref, comparison):
        delta = {
            key: []
            for key in (
                "new_claims",
                "augment",
                "merge",
                "conflicts",
                "contradiction_scan",
                "deactivate",
                "requirement_coverage",
                "coverage_retractions",
            )
        }
        delta["augment"] = [{"id": claim.id, "evidence_refs": [ref], "evidence_digest": "Additional loader check"}]
        replies = [delta, {"checks": [comparison]}]
        client = SimpleNamespace(complete=AsyncMock(side_effect=[ModelReply(json.dumps(row)) for row in replies]))
        await maintenance._maintain_batch(client, phase="test", append_brief=False)
        rounds.append(
            {
                "new_evidence": ref,
                "model_replies": replies,
                "model_calls": client.complete.await_count,
                "maintenance_prompts": [call.kwargs["user_prompt"] for call in client.complete.await_args_list],
            }
        )

    await maintain("E-005", base | {"questions": [{"requirement_item": requirement, "question": question}]})
    view = SimpleNamespace(_current_claims=store.snapshot, goals=goals, evidence=tracker)
    created_sequence = store.snapshot().state.requirement_checks[0].checked_sequence
    checks_before = CompassSession.review_checks(view)
    evidence.append(
        EvidenceRecord(
            sequence=6, step=6, kind="test", outcome="ok", tool_name="shell", excerpt="General loader suite: passed."
        )
    )
    await maintain(
        "E-006",
        base
        | {
            "question_resolutions": [
                {
                    "question": question,
                    "evidence_id": "E-003",
                    "evidence_quote": old_output,
                    "contract_quote": requirement,
                }
            ]
        },
    )
    checks_after = CompassSession.review_checks(view)
    reproduced = (
        created_sequence == 1
        and any(question in row for row in checks_before)
        and not any(question in row for row in checks_after)
        and all(row["model_calls"] == 2 for row in rounds)
    )
    return {
        "initial_claim_state": initial,
        "evidence": [asdict(row) for row in evidence],
        "rounds": rounds,
        "actual": {
            "question_first_raised_sequence": 5,
            "stored_check_sequence": created_sequence,
            "resolution_evidence_sequence": 3,
            "pending_before_resolution": any(question in row for row in checks_before),
            "pending_after_resolution": any(question in row for row in checks_after),
            "review_before": checks_before,
            "review_after": checks_after,
            "final_checks": [asdict(row) for row in store.snapshot().state.requirement_checks],
        },
        "expected": {"question_creation_sequence": 5, "pending_after_resolution_with_E003": True},
        "defect_reproduced": reproduced,
    }


async def partial_delivery():
    from pytest import MonkeyPatch
    from tests.integration.compass.support import ROOT_TASK, host_for, read
    from tests.integration.compass.test_partial_maintenance import PartialProbe
    from tests.integration.compass.test_tool_interface import brief, runtime_for, update
    from tests.integration.compass.test_unified_delivery import briefs

    from chrys.service.hooks.schema import HooksFile
    from chrys.service.llm.mock import MockResponse
    from compass.adapters.icode.interactive_model import SelectedModel

    with tempfile.TemporaryDirectory(prefix="compass-review-") as temporary, MonkeyPatch.context() as patch:
        # Isolate user hooks/config; model calls and repository tools use the
        # existing test doubles. History, Gate and delivery remain real.
        patch.setattr("chrys.service.hooks.loader.load_hooks_dir", lambda _directory: HooksFile())
        patch.setattr("compass.adapters.icode.config.conventional_config_dir", lambda: Path(temporary))
        host, client, _, _, _ = await host_for(
            Path(temporary).resolve(), patch, [update(), read(), brief(), MockResponse(text="done")]
        )
        probe = PartialProbe()
        model_calls = []

        async def complete(self, **kwargs):
            reply = await probe.complete(**kwargs)
            model_calls.append(
                {
                    "schema": kwargs["response_schema"]["title"],
                    "prompt": kwargs["user_prompt"],
                    "reply": json.loads(reply.text),
                }
            )
            return reply

        patch.setattr(SelectedModel, "complete", complete)
        try:
            await host.run_until_final(ROOT_TASK, timeout=10)
            # The final main request follows update_compass_brief().
            messages = client.call_history[3][0]
            tool_results = [
                json.loads(str(content.result))
                for message in messages
                for content in message.contents
                if content.type == "function_result" and str(content.result).startswith('{"outcome"')
            ]
            outcome = next(row for row in tool_results if "maintenance_error" in row)
            delivered = briefs(messages)
            before_update = briefs(client.call_history[2][0])
            new_briefs = [text for text in delivered if text not in before_update]
            state = runtime_for(host).gate.session.claims.snapshot()
            reproduced = (
                outcome["outcome"] == "updated"
                and outcome["maintenance_error"] == "partial_delta"
                and outcome["delivery"] == "not_queued"
                and len(new_briefs) == 1
                and "New independent observation" in new_briefs[0]
            )
            return {
                "input": {
                    "user_task": ROOT_TASK,
                    "main_model_steps": [
                        "update_compass_requirements",
                        "read_file(a.py)",
                        "update_compass_brief",
                        "done",
                    ],
                    "read_result": "def f(items): return list(items)",
                    "maintenance_model_calls": model_calls,
                },
                "actual": {
                    "tool_result": outcome,
                    "prior_briefs": before_update,
                    "request_briefs": delivered,
                    "new_briefs": new_briefs,
                    "new_brief_count": len(new_briefs),
                    "total_brief_count": len(delivered),
                    "claims": [asdict(row) for row in state.claims],
                    "maintenance_rejections": state.state.maintenance_rejections,
                },
                "expected": {"delivery": "before_next_model_request", "maintenance_error": "partial_delta"},
                "defect_reproduced": reproduced,
            }
        finally:
            await host.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[5]
    sys.path.insert(0, str(root))
    from chrys.foundation.platform.process import windows_hidden_subprocess_kwargs

    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is required to record the tested commit")
    commit = subprocess.check_output(  # noqa: S603 — fixed read-only git arguments, executable resolved above
        [git, "rev-parse", "HEAD"],
        cwd=root,
        text=True,
        stdin=subprocess.DEVNULL,
        **windows_hidden_subprocess_kwargs(),
    ).strip()

    async def run_cases():
        return await question_sequence(), await partial_delivery()

    question, delivery = asyncio.run(run_cases())
    results = {
        "commit": commit,
        "python": platform.python_version(),
        "mode": "offline fixed replies; no paid model calls",
        "question_sequence": question,
        "partial_delivery": delivery,
    }
    text = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        sys.stdout.write(f"Evidence saved: {args.output}\n")
    else:
        sys.stdout.write(text)
    for case in ("question_sequence", "partial_delivery"):
        sys.stderr.write(f"{case}: defect_reproduced={results[case]['defect_reproduced']}\n")
    return 0 if all(results[case]["defect_reproduced"] for case in ("question_sequence", "partial_delivery")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
