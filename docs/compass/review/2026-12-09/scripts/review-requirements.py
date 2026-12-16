# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Replay explicit requirement review on a copied final ledger; never modify the original session."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path


class Events:
    async def publish(self, event):
        pass


async def run(args):
    from icode_compass_bundle.extensions.compass.adapters.model import SelectedModel, requirement_review_settings
    from icode_compass_bundle.extensions.compass.adapters.session.storage import Artifacts
    from icode_compass_bundle.extensions.compass.implementation.claims.requirement_review import (
        REVIEW_PROMPT,
        REVIEW_SCHEMA,
        review_batches,
        review_input,
        review_requirements,
    )
    from icode_compass_bundle.extensions.compass.implementation.session import CompassSession
    from icode_compass_bundle.extensions.compass.implementation.task_contract.extraction import requirement_entries

    from chrys.orchestration.startup import bootstrap_runtime
    from chrys.service.profiles.models.registry import ModelProfileRegistry

    os.environ["CHRYS_CONFIG_DIR"] = str(args.config)
    bootstrap_runtime(setup_telemetry=False)
    registry = ModelProfileRegistry()
    registry.load_all(args.config / "models")
    profile = registry.get("deepseek-v4-flash")
    if profile is None or profile.model_id != "deepseek/deepseek-v4.1-flash":
        raise RuntimeError("Expected the existing DeepSeek Flash profile")
    settings = requirement_review_settings(profile)
    model = SelectedModel(profile)
    calls = []

    class Recorder:
        async def complete(self, **kwargs):
            reply = await model.complete(**kwargs)
            data, _ = json.JSONDecoder().raw_decode(kwargs["user_prompt"])
            calls.append(
                {
                    "input": data,
                    "request_text": kwargs["user_prompt"],
                    "output": reply.text,
                    "usage": dict(reply.usage_details or {}),
                }
            )
            write("calls.json", calls)
            return reply

    args.output.mkdir(parents=True, exist_ok=True)

    def write(name, value):
        (args.output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    original = args.session.read_bytes()
    core = json.loads(original)["state"]["core"]
    session = CompassSession(
        artifacts=Artifacts(),
        events=Events(),
        model=Recorder,
        repo_path=lambda: str(args.workspace),
        requirement_review_settings=settings,
    )
    await session.restore_session_state(core)
    before = session.claims.snapshot()
    payload = review_input(
        requirement_entries(session.goals.snapshot()), session._current_claims(), session.evidence.snapshot()
    )
    if args.counterexample:
        from icode_compass_bundle.extensions.compass.implementation.claims.models import ClaimRecord
        from icode_compass_bundle.extensions.compass.implementation.evidence.models import EvidenceRecord

        result_file = Path(__file__).resolve().parents[1] / "evidence/vulture-result.json"
        result = json.loads(result_file.read_text(encoding="utf-8"))
        group = next(row for row in payload["requirements"] if row["requirement_id"] == "R4")
        observation = EvidenceRecord(
            sequence=900,
            kind="test",
            outcome="ok",
            tool_name="independent_validation",
            action_class="self_script",
            exit_code=0,
            working_dir=str(args.workspace),
            target="Shared-import cache invalidation counterexample, recorded AFTER the original session",
            action_input="a.py and b.py both contain 'import dep; dep.helper()'. Scan/cache all three files, "
            "then change dep.py. Expected rescanned: a.py, b.py, dep.py. Actual result below.",
            excerpt=json.dumps(result, ensure_ascii=False),
        )
        claim = ClaimRecord(
            "C-900",
            "Changing dep.py rescans a.py and dep.py but reuses b.py although it also imports dep.",
            "observation",
            "independent_validation",
            900,
            grounding="self_check",
            evidence_refs=("E-900",),
        )
        group["claims"].append(asdict(claim))
        group["evidence"].append({"id": "E-900", **asdict(observation)})
        payload = {"requirements": [group]}
    batches = review_batches(payload, settings)
    # Use the same uncached prices as the preceding demo monitor, and allow all SDK attempts.
    input_bound = sum(
        len(json.dumps(batch, ensure_ascii=False).encode())
        + len(REVIEW_PROMPT.encode())
        + len(json.dumps(REVIEW_SCHEMA))
        + 1024
        for batch in batches
    )
    output_bound = len(batches) * settings.output_tokens
    estimate = (
        (input_bound * 0.00000014 + output_bound * 0.00000048) * (1 + profile.http_max_retries) * settings.attempts
    )
    summary = {
        "source_session": str(args.session),
        "source_sha256": hashlib.sha256(original).hexdigest(),
        "model": profile.model_id,
        "requirement_count": len(payload["requirements"]),
        "batches": len(batches),
        "settings": asdict(settings),
        "estimated_max_usd_at_demo_rates": estimate,
        "budget_usd": 5,
        "mode": "live" if args.live else "preflight",
        "counterexample_added_after_session": args.counterexample,
    }
    write("input.json", payload)
    write("batches.json", batches)
    write("prompt.json", {"system": REVIEW_PROMPT, "schema": REVIEW_SCHEMA})
    (args.output / "before.txt").write_text(session.brief_for_request(), encoding="utf-8")
    if estimate > 5:
        raise RuntimeError("Estimated replay exceeds US$5 budget")
    try:
        if args.live and args.counterexample:
            verdicts = await review_requirements(Recorder(), payload, settings)
            write("verdicts.json", verdicts)
            summary.update(reviewed_count=len(verdicts), counterexample_detected=verdicts["R4"][0] == "!")
        elif args.live:
            count = await session.review_requirement_statuses()
            after = session.claims.snapshot()
            (args.output / "after.txt").write_text(session.brief_for_request(), encoding="utf-8")
            write("reviewed-core.json", session.contribute_session_state())
            write("verdicts.json", {key: asdict(value) for key, value in after.state.requirement_coverage.items()})
            restored = CompassSession(
                artifacts=Artifacts(), events=Events(), model=lambda: None, repo_path=lambda: str(args.workspace)
            )
            await restored.restore_session_state(session.contribute_session_state())
            summary.update(
                reviewed_count=count,
                levels=dict(Counter(item.level for item in after.state.requirement_coverage.values())),
                claims_unchanged=after.claims == before.claims,
                restore_preserved=restored.claims.snapshot().state.requirement_coverage
                == after.state.requirement_coverage,
                brief_preserved=restored.brief_for_request() == session.brief_for_request(),
            )
    finally:
        await model.aclose()
        summary["source_unchanged"] = args.session.read_bytes() == original
        summary["completed_calls"] = len(calls)
        write("summary.json", summary)
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--session", type=Path, default=Path.home() / ".chrys/sessions/329aad997fc7/extension-data/compass/session.json"
    )
    parser.add_argument("--config", type=Path, default=Path.home() / ".chrys-demo/compass-20261209")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path("/Users/yiikou/WorkSpace/deepswe-eval/experiments/compass/demo-20261209/vulture/project"),
    )
    parser.add_argument(
        "--output", type=Path, default=Path(__file__).resolve().parents[1] / "evidence/requirement-review"
    )
    parser.add_argument(
        "--live", action="store_true", help="Make billed model calls; otherwise only prepare and check input"
    )
    parser.add_argument(
        "--counterexample",
        action="store_true",
        help="Review R4 with the separately recorded shared-import failure; never part of the original session",
    )
    arguments = parser.parse_args()
    if arguments.counterexample:
        arguments.output /= "counterexample"
    asyncio.run(run(arguments))
