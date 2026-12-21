"""Host-independent tool gate: task initialization, observations and Brief decisions."""

from __future__ import annotations

import asyncio
import re
import time
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..briefing.failures import COMPLETION_REVIEW, failed_check_reviews
from ..claims.coverage import inspection_candidates
from ..claims.models import WEAK_COVERAGE_LEVELS, evidence_id, statement_excerpt
from ..evidence.actions import _looks_like_test_source
from ..evidence.observation import ToolObservation, record_observation
from ..persistence.session_store import SessionStore
from ..ports import EventSink, MaintenanceModel, SessionArtifactStore
from ..provenance import dump
from ..session import _URGENT_STEPS, REVIEW_GUIDANCE, REVIEW_GUIDANCE_AGAIN, BriefSession
from ..task_contract.extraction import requirement_entries
from .maintenance import MaintenanceTriggerDecision

STATE = "brief_tools"
# What the review says about checks that failed earlier in the session. It names their Evidence IDs
# and leaves it to the agent to open the ones that matter, instead of sending it to the whole list.
FAILED_CHECKS_GUIDANCE = (
    "failure_evidence_ids lists the checks that failed earlier in this session; they are not automatically "
    "current defects. For each, say in the final answer whether the code was fixed, the test expectation was "
    "corrected, or it remains unverified; pass an E-ID to inspect_brief when you need its original "
    "command and output. For a changed expectation, quote the original requirement or repository contract "
    "that authorizes it: a green run alone is not that justification."
)
INSPECT_IDS = (
    "To look closer, pass IDs to inspect_brief: an R or K ID shows the requirement, its status and "
    "linked Claims; a C ID shows the Claim and its Evidence; an E ID shows the recorded command and output."
)
_CONTRACT_POLICY_VERSION = 5
# A failed automatic attempt holds off the next one: one minute, doubling to a quarter of an hour.
_RETRY_BASE_SECONDS = 60
_RETRY_MAX_SECONDS = 900
_RETRY = "maintenance_retry"
_BRIEF_INVOCATION_RE = re.compile(
    r"(?:please\s+)?(?:call|use|invoke)\s+"
    r"(?:inspect_brief|update_brief_requirements|update_brief|review_brief)\s*(?:\(\))?"
    r"(?:\s+(?:now|once))?(?:\s+(?:to\s+)?(?:update(?:\s+and\s+return)?|return|show)"
    r"(?:\s+the)?(?:\s+current)?\s+brief)?|"
    r"(?:请|请先|再|然后请)?(?:调用|使用|执行)\s*"
    r"(?:inspect_brief|update_brief_requirements|update_brief|review_brief)\s*(?:\(\))?"
    r"\s*(?:(?:更新(?:并返回)?|返回|查看|显示)(?:当前)?\s*Brief)?",
    re.IGNORECASE,
)


def task_messages(inputs: list[dict[str, Any]]) -> tuple[str, ...]:
    """Separate only complete, unqualified Brief invocation clauses.

    Original messages remain in user_inputs. Unknown wording, qualifications,
    tasks about a tool, and tool-only messages are preserved verbatim.
    """
    texts = []
    for item in inputs:
        parts = re.split(r"(?<=[，,；;。！？!?\n])|(?<=\.)(?=\s|$)", item["text"])  # noqa: RUF001 -- literal Chinese punctuation
        kept = [part for part in parts if not _BRIEF_INVOCATION_RE.fullmatch(part.strip().rstrip("，,；;。.!?！？"))]  # noqa: RUF001 -- literal Chinese punctuation
        text = "".join(kept).strip().rstrip("，,；;").strip()  # noqa: RUF001 -- literal Chinese punctuation
        texts.append(text or item["text"])
    return tuple(texts)


def _retry_hold(failures: int) -> int:
    """Seconds the next automatic attempt waits after *failures* failed ones in a row."""
    return min(_RETRY_BASE_SECONDS * 2 ** min(failures - 1, 8), _RETRY_MAX_SECONDS)


class GateError(ValueError):
    """A Brief operation cannot proceed with the available session input."""


def _shown_states(snapshot, requirements) -> dict[str, dict]:
    """What the Brief shows for each requirement: its assessed status, else expired or open."""
    states = {}
    for identity, _ in requirements:
        coverage = snapshot.state.requirement_coverage.get(identity)
        status = snapshot.state.requirement_status.get(identity)
        assessed = coverage.assessed if coverage else ""
        states[identity] = {
            "state": assessed or ("expired" if status and status.expired else "open"),
            "refs": list(status.evidence_refs) if assessed == "met" and status else [],
        }
    return states


def _regressions(previous: dict, current: dict, evidence) -> list[dict]:
    """Requirements the last Brief showed as met that no longer are, grouped by the change after their support.

    The cause is the latest change after the cited support that touched one of its files, else the
    latest change after it. The remedy names the test files the cited runs ran.
    """
    records = {evidence_id(item.sequence): item for item in evidence}
    groups: dict[tuple, dict] = {}
    for identity, now in current.items():
        before = previous.get(identity)
        if not before or before.get("state") != "met" or now["state"] == "met":
            continue
        cited = [records[ref] for ref in before.get("refs", []) if ref in records]
        since = max((item.sequence for item in cited), default=0)
        files = {path for item in cited for path in item.files}
        changes = [item for item in evidence if item.sequence > since and item.kind == "change"]
        cause = next((item for item in reversed(changes) if files & set(item.files)), changes[-1] if changes else None)
        tests = sorted({path for item in cited if item.kind == "test" for path in item.files})
        group = groups.setdefault(
            (cause.sequence if cause else 0, tuple(tests)), {"ids": [], "was": set(), "cause": cause, "tests": tests}
        )
        group["ids"].append(identity)
        group["was"].update(before.get("refs", []))
    return sorted(groups.values(), key=lambda group: -len(group["ids"]))


def _listed(ids: list[str], limit: int = 12) -> str:
    return ", ".join(ids[:limit]) + (f" and {len(ids) - limit} more" if len(ids) > limit else "")


def _change_notice(groups: list[dict], *, review_only: bool = False) -> str:
    """Say once, per cause, which requirements lost their support and the one check that restores them."""
    lines = []
    for group in groups[:3]:
        cause = group["cause"]
        if cause is None:
            why = "their supporting claims changed"
        elif cause.files:
            why = f"{evidence_id(cause.sequence)} changed {', '.join(cause.files[:3])}"
        else:
            why = f"the change recorded as {evidence_id(cause.sequence)}"
        ids = _listed(group["ids"])
        refs = ", ".join(sorted(group["was"])[:3])
        if review_only:
            line = f"Evidence changed since the last review for {ids}. Recheck {refs} after {why}."
        else:
            line = f"Changed since the last Brief: {ids} were met (on {refs}) and now need a fresh check after {why}."
        if group["tests"]:
            line += (
                f" One run of {', '.join(group['tests'][:3])} that prints each test name can re-establish them"
                " together; then call update_brief() once."
            )
        lines.append(line)
    return "\n".join(lines) + "\n\n" if lines else ""


class BriefGate:
    def __init__(
        self,
        *,
        model: MaintenanceModel,
        artifacts: SessionArtifactStore,
        directory: Path,
        cwd: Path,
        session_id: str,
        phase: str = "brief",
        events: EventSink | None = None,
        brief_budget_chars: int | None = None,
        requirement_excerpt_chars: int = 80,
        claim_excerpt_chars: int = 160,
        auto_update_requirement_status: bool = False,
    ) -> None:
        self.model = model
        self.artifacts = artifacts
        self.directory = directory
        self.cwd = cwd
        self.session_id = session_id
        self.phase = phase
        self.events = events
        self.brief_budget_chars = brief_budget_chars
        self.requirement_excerpt_chars = requirement_excerpt_chars
        self.claim_excerpt_chars = claim_excerpt_chars
        self.auto_update_requirement_status = auto_update_requirement_status
        self.store = SessionStore(directory, artifacts)
        self.lock = asyncio.Lock()
        self.closed = False
        self.standalone = False
        self.clock = time.time  # wall time: the retry hold is saved with the session
        self.session: BriefSession | None = None
        self._checkpoint: object = None
        self._state: dict[str, Any] | None = None

    def bind(self) -> None:
        saved = self.store.load()
        self._state = {STATE: saved} if saved is not None else {}

    def capture_user_input(self, message_id: str, text: str) -> None:
        if not text.strip():
            return
        saved = self.state().setdefault(STATE, {"version": 1, "core": None, "pending": []})
        inputs = saved.setdefault("user_inputs", [])
        if any(item["id"] == message_id for item in inputs):
            return
        saved.pop("resume_review", None)
        saved.pop("action_history", None)
        saved.pop("last_open", None)
        # New task text is a reason to try again: an attempt that failed for want of it must not delay this one.
        saved.pop(_RETRY, None)
        saved.get("delivery", {}).get("inspection_request", {}).pop("resume_review", None)
        inputs.append({"id": message_id, "text": text})
        self.store.save(saved)

    def observe(self, observation: ToolObservation) -> None:
        # Only confirmed results enter the durable queue. Draining is a separate callback.
        saved = self.state().setdefault(STATE, {"version": 1, "core": None, "pending": []})
        saved.setdefault("pending", []).append(asdict(observation))
        self.store.save(saved)

    def state(self) -> dict[str, Any]:
        if self._state is None or self.closed:
            raise GateError("Brief session is closed or not attached.")
        return self._state

    async def ready(self) -> BriefSession:
        saved = self.state().get(STATE)
        if self.session is not None and saved is self._checkpoint:
            return self.session
        session = BriefSession(
            artifacts=self.artifacts,
            events=self,
            model=lambda: self.model,
            session_id=self.session_id,
            directory=self.directory / "ledger",
            repo_path=lambda: str(self.cwd),
            detail_entry="inspect_brief",
        )
        session.claims.review_only = not self.auto_update_requirement_status
        if saved is not None and saved.get("version") != 1:
            raise GateError("Unsupported Brief tool state version.")
        if saved is not None and saved.get("core") is not None:
            await session.restore_session_state(saved["core"])
        # Older checkpoints can already have revised requirements with cleared
        # coverage. Recover that pending assessment once, without rewriting evidence.
        if saved is not None and "requirements_pending" not in saved:
            claims = session.claims.snapshot()
            saved["requirements_pending"] = bool(claims.claims and not claims.state.requirement_coverage)
        self.session = session
        self._checkpoint = saved
        return session

    def save(self) -> None:
        if self.session is None:
            return
        pending = (self.state().get(STATE) or {}).get("pending", [])
        saved = {
            **(self.state().get(STATE) or {}),
            "version": 1,
            "core": self.session.contribute_session_state(),
            "pending": pending,
        }
        self.state()[STATE] = saved
        self._checkpoint = saved
        self.store.save(saved)

    def latest_brief(self) -> dict[str, Any] | None:
        """Current committed context, even after delivery; never consumes it."""
        return deepcopy((self.state().get(STATE) or {}).get("delivery", {}).get("latest"))

    async def prepare_brief_for_request(self) -> dict[str, Any] | None:
        """Reproject restored outboxes after budget or Claim format changes; no model call."""
        latest = self.latest_brief()
        if latest and (
            latest.get("claim_projection_version") != 19
            or latest.get("auto_update_requirement_status", True) != self.auto_update_requirement_status
            or latest.get("brief_budget_chars") != self.brief_budget_chars
            or latest.get("requirement_excerpt_chars", 80) != self.requirement_excerpt_chars
            or latest.get("claim_excerpt_chars", 160) != self.claim_excerpt_chars
        ):
            async with self.lock:
                self.queue_brief(await self.ready())
                self.save()
            latest = self.latest_brief()
        return latest

    def pending_brief(self) -> dict[str, Any] | None:
        """A durable outbox; reading it is not proof of delivery."""
        delivery = (self.state().get(STATE) or {}).get("delivery", {})
        latest = delivery.get("latest")
        if latest and latest["sequence"] > delivery.get("requested_sequence", 0):
            return deepcopy(latest)
        return None

    def acknowledge_request(self, sequence: int) -> None:
        """Record entry into a model request, not provider success or task completion."""
        delivery = (self.state().get(STATE) or {}).get("delivery", {})
        if sequence <= delivery.get("requested_sequence", 0):
            return
        if sequence > delivery.get("latest", {}).get("sequence", 0):
            raise GateError("Unknown Brief delivery sequence")
        delivery["requested_sequence"] = sequence
        latest = delivery["latest"]
        if latest["sequence"] == sequence and latest.get("inspect_gap"):
            identity, signature = latest["inspect_gap"]
            shown = delivery.setdefault("shown_inspect_gaps", {})
            shown[identity] = signature
            shown.update(latest.get("inspect_group") or {})
        # A restored outbox can reach the first request before lazy core loading.
        self.store.save(self.state()[STATE])

    def _inspection_action(self) -> dict:
        # A session whose first input was a command has no saved state yet.
        delivery = (self.state().get(STATE) or {}).get("delivery", {})
        request = delivery.get("inspection_request")
        if not request or request.get("confirmed"):
            return {}
        refs = request["refs"]
        return {
            "next_action": {"tool": "inspect_brief", "refs": refs},
            "next_check": f"Call inspect_brief({dump(refs)}) alone now. Wait for the result before choosing any other tool. Reuse matching evidence and check only missing conditions.",
        }

    def _redirect_once(self, *, review: bool = False) -> dict | None:
        if not self.standalone or not (action := self._inspection_action()):
            return None
        request = self.state()[STATE]["delivery"]["inspection_request"]
        if request.get("redirected"):
            return None
        request["redirected"] = True
        if review:
            request["resume_review"] = True
            action["next_check"] += (
                " This was not a review. After inspection, call review_brief() again before finishing."
            )
        self.store.save(self.state()[STATE])
        return {"outcome": "needs_inspect", "advisory_only": True, **action}

    def confirm_inspection(self, refs: list[str]) -> None:
        """A matched, complete result can guide the next model request, never a sibling call."""
        saved = self.state().get(STATE, {})
        request = saved.get("delivery", {}).get("inspection_request")
        if request and request["refs"][0] in refs and not request.get("confirmed"):
            request["received"] = True
            self.store.save(saved)

    def begin_request(self) -> None:
        saved = self.state().get(STATE, {})
        request = saved.get("delivery", {}).get("inspection_request")
        if request and request.pop("received", False):
            request["confirmed"] = True
            if condition := request.get("condition"):
                saved.setdefault("action_history", {})[request["refs"][0]] = condition
            if request.pop("resume_review", False):
                saved["resume_review"] = request["refs"][0]
            if request["refs"][0] == "maintenance":
                saved["delivery"]["inspected_maintenance"] = request["signature"]
            shown = saved["delivery"].setdefault("shown_inspect_gaps", {})
            shown[request["refs"][0]] = request["signature"]
            # One inspection of the first member covers the group that shares its gap.
            shown.update(request.get("group") or {})
            self.store.save(saved)

    def _conditions(self, session: BriefSession) -> dict[str, list]:
        """Identify a gap across new citations and test-only edits. Unknown writes invalidate reuse."""
        snapshot = session.current_claims().state
        epoch = 0
        for item in session.evidence.snapshot():
            if item.kind != "change":
                continue
            paths = (*item.files, *item.creation_candidates, *item.deleted_files)
            if item.opaque_write or not paths or not all(_looks_like_test_source(path) for path in paths):
                epoch = item.sequence
        conditions = {}
        for key, text in requirement_entries(session.goals.snapshot()):
            row = snapshot.requirement_status.get(key)
            coverage = snapshot.requirement_coverage.get(key)
            if not row or not row.guidance or not coverage or not coverage.assessed:
                continue
            # A different operation, observed mismatch or verification question reopens the path.
            gap = row.why if row.diagnosis == "conflicting_evidence" else row.check
            conditions[key] = [text, row.diagnosis, gap, epoch]
        return conditions

    def _repeat_actions(self, current: dict[str, list]) -> dict[str, str]:
        history = self.state()[STATE].get("action_history", {})
        return {
            key: "Same gap on unchanged implementation. Do not rerun or add an equivalent passing test. "
            "Trace the production path. If a distinct failing case is already confirmed, repair the cause "
            "and retest it. If no discriminating check or repair remains, report the blocker and stop."
            for key, signature in current.items()
            if history.get(key) == signature
        }

    def queue_brief(self, session: BriefSession, *, assessment_notice: str = "") -> None:
        """Publish a budgeted view; full records remain in the session and inspection API."""
        from ..briefing.budget import delivery_body

        delivery = self.state()[STATE].setdefault("delivery", {})
        snapshot = session.current_claims()
        shown = delivery.get("shown_inspect_gaps", {})
        notice = ""
        gap = None
        best = None
        evidence = session.evidence.snapshot()
        claims = {claim.id: claim for claim in snapshot.claims}
        requirements = requirement_entries(session.goals.snapshot())
        states = _shown_states(snapshot, requirements)
        regressions = _regressions(delivery.get("shown_status", {}), states, evidence)
        gaps: dict[str, tuple[list[str], list]] = {}
        conditions = self._conditions(session) if self.standalone else {}
        repeats = self._repeat_actions(conditions)
        repeated = []
        for identity, content in requirements:
            coverage = snapshot.state.requirement_coverage.get(identity)
            status = snapshot.state.requirement_status.get(identity)
            if (
                not coverage
                or coverage.assessed == "met"
                or not (
                    coverage.expired_ids or status or (coverage.claim_ids and coverage.level in WEAK_COVERAGE_LEVELS)
                )
            ):
                continue
            if identity in repeats and status and status.diagnosis:
                repeated.append(identity)
                continue
            candidates = inspection_candidates(content, status, evidence)
            expired = bool((status and status.expired) or (coverage.expired_ids and not coverage.assessed))
            linked = [cid for cid in coverage.claim_ids if not expired or (cid in claims and claims[cid].evidence_refs)]
            refs = [identity, *linked[-1:], *(evidence_id(item.sequence) for item in candidates[:1])]
            signature = [
                content,
                list(coverage.claim_ids),
                list(coverage.expired_ids),
                coverage.assessed,
                status.check if status else "",
                conditions.get(identity),
                refs,
            ]
            gaps[identity] = (refs, signature)
            if shown.get(identity) == signature and not (
                self.standalone
                and delivery.get("inspection_request", {}).get("signature") == signature
                and not delivery["inspection_request"].get("confirmed")
            ):
                continue
            priority = (
                expired,
                bool(candidates),
                bool(status and status.check),
                candidates[0].sequence if candidates else 0,
            )
            if best is not None and priority <= best:
                continue
            best = priority
            reason = "Previous support expired" if expired else "Evidence is incomplete"
            condition = statement_excerpt(" ".join((status.check if status and status.check else content).split()), 144)
            support = f"Compare {refs[-1]} first." if candidates else "Check what needs fresh evidence."
            if expired and not candidates:
                support = (
                    "Run the smallest current test for this requirement."
                    if not status or status.about == "behaviour"
                    else "Check the current repository state."
                )
            notice = (
                f"{reason} for {identity}. Next, call inspect_brief({dump(refs)}) alone. Wait for its result before choosing any other tool. "
                f"{support} Reuse matching results or verify only the gap, then call update_brief().\n"
                f"Condition to verify: {condition}\n\n"
            )
            gap = [identity, signature]
        group: dict[str, list] = {}
        if gap:
            # Requirements that lost support to the same change, or rest on the same Claim, share one
            # inspection and one fresh check instead of being walked one at a time.
            identity, refs = gap[0], gaps[gap[0]][0]
            same = next((g["ids"] for g in regressions if identity in g["ids"]), [])
            claim = refs[1] if len(refs) > 1 and refs[1].startswith("C-") else None
            members = [
                other
                for other, (other_refs, _) in gaps.items()
                if other != identity
                and not any(
                    key in conditions and snapshot.state.requirement_status[key].diagnosis for key in (identity, other)
                )
                and (other in same or (claim is not None and len(other_refs) > 1 and other_refs[1] == claim))
            ][:20]
            group = {other: gaps[other][1] for other in members}
            if members:
                first, rest = notice.split("\n", 1)
                notice = (
                    f"{first}\nThe same gap applies to {_listed(members)}: inspecting {identity} once and one fresh"
                    f" check cover all of them.\n{rest}"
                )
        notice = _change_notice(regressions, review_only=not self.auto_update_requirement_status) + notice
        if self.standalone:
            rejected = sorted(
                {r["key"] for r in snapshot.state.maintenance_rejections if not r.get("resolved_revision")}
            )
            if not rejected:
                delivery.pop("inspected_maintenance", None)
            if not gap and repeated:
                identity = repeated[0]
                row = snapshot.state.requirement_status[identity]
                notice = f"{identity}: {repeats[identity]} {row.guidance}\n\n" + notice
            if not gap and rejected and not repeated:
                gap = ["maintenance", [rejected, ["maintenance"]]]
                notice = 'Maintenance has unresolved operations. Call inspect_brief(["maintenance"]) alone before closing.\n\n'
            if gap:
                signature = gap[1]
                if delivery.get("inspection_request", {}).get("signature") != signature:
                    delivery["inspection_request"] = {"refs": signature[-1], "signature": signature, "group": group}
                    if gap[0] in conditions and snapshot.state.requirement_status[gap[0]].diagnosis:
                        delivery["inspection_request"]["condition"] = conditions[gap[0]]
                    if gap[0] == "maintenance" and delivery.get("inspected_maintenance") == signature:
                        delivery["inspection_request"]["confirmed"] = True
                if action := self._inspection_action():
                    notice = "Next action " + dump(action["next_action"]) + "\n" + notice
                else:
                    notice = "Maintenance is still unresolved. Review the rejected operations before closing.\n\n"
            else:
                delivery.pop("inspection_request", None)
        if (
            not notice
            and self.auto_update_requirement_status
            and snapshot.state.requirement_status
            and not snapshot.state.pending_status_checks
            and all(
                (coverage := snapshot.state.requirement_coverage.get(identity)) and coverage.assessed == "met"
                for identity, _ in requirement_entries(session.goals.snapshot())
            )
        ):
            notice = (
                "All assessed items are met. Reuse current passing evidence. Do not repeat the same checks "
                "individually or in a loop unless code changed or a specific condition remains untested.\n\n"
            )
        if assessment_notice:
            # The injected Brief and the review result must agree on the next tool.
            notice = assessment_notice + "\n\n"
            gap, group = None, {}
            delivery.pop("inspection_request", None)
        body, original_chars, actions = delivery_body(
            session,
            self.brief_budget_chars - len(notice) if self.brief_budget_chars else None,
            requirement_excerpt_chars=self.requirement_excerpt_chars,
            claim_excerpt_chars=self.claim_excerpt_chars,
        )
        body = notice + body
        original_chars += len(notice)
        previous = delivery.get("latest", {})
        # With statuses updated on review only, no line carries a marker, so the requirements to keep when the
        # delivered text is shortened are named here. A review's verdict decides, whatever the rule-based level
        # says; a requirement whose basis changed after that review is back until the next one. They are part of
        # the version: a version already requested never changes what its shortened text keeps.
        attention = None if self.auto_update_requirement_status else list(session.closing_focus())
        if (
            previous.get("body") == body
            and previous.get("attention_ids") == attention
            and previous.get("inspect_gap") == gap
            and previous.get("claim_projection_version") == 19
            and previous.get("auto_update_requirement_status", True) == self.auto_update_requirement_status
            and previous.get("brief_budget_chars") == self.brief_budget_chars
            and previous.get("requirement_excerpt_chars", 80) == self.requirement_excerpt_chars
            and previous.get("claim_excerpt_chars", 160) == self.claim_excerpt_chars
        ):
            return
        sequence = previous.get("sequence", 0) + 1
        # The next Brief reports changes against what this one shows.
        delivery["shown_status"] = states
        delivery["latest"] = {
            "sequence": sequence,
            "inspect_gap": gap,
            "inspect_group": group,
            "revision": session.claims.snapshot().state.revision,
            "body": body,
            "claim_projection_version": 19,
            "auto_update_requirement_status": self.auto_update_requirement_status,
            "brief_budget_chars": self.brief_budget_chars,
            "requirement_excerpt_chars": self.requirement_excerpt_chars,
            "claim_excerpt_chars": self.claim_excerpt_chars,
            "uncompressed_chars": original_chars,
            "compression_actions": list(actions),
            "text": body,
        } | ({} if attention is None else {"attention_ids": attention})

    def record_tool_delivery(self, sequence: int, result_id: str) -> None:
        """Bind an offered version to its host result identity, without acknowledging receipt."""
        latest = self.state()[STATE]["delivery"]["latest"]
        if latest["sequence"] != sequence:
            raise GateError("Stale Brief tool delivery sequence")
        calls = latest.setdefault("tool_result_ids", [])
        if result_id not in calls:
            calls.append(result_id)
            self.store.save(self.state()[STATE])

    async def publish(self, event: object) -> None:
        if self.events is not None:
            await self.events.publish(event)

    async def inspect(self, refs: list[str]) -> str:
        async with self.lock:
            session = await self.ready()
            await self.flush_observations(session)
            keyed = {
                "maintenance": lambda: {
                    "maintenance_rejections": session.claims.snapshot().state.maintenance_rejections,
                    "recovery_attempts": self.state()[STATE].get("maintenance_recovery_attempts", {}),
                    "recovery_limit_per_operation": 2,
                },
                "failure_review": lambda: {
                    "failure_review": failed_check_reviews(session.claims.snapshot(), session.evidence.snapshot())
                },
                # The full comparison records; a review returns only what is still open.
                "contract_review": lambda: {"contract_review": session.review_requirements()},
            }
            # Keywords and IDs combine in one call, each answered once.
            refs = list(dict.fromkeys(refs))
            sections = [dump(keyed[ref]()) for ref in refs if ref in keyed]
            rest = [ref for ref in refs if ref not in keyed]
            searches: tuple[str, ...] = ()
            if rest or not sections:
                sections.append(await session.inspect(rest))
                searches = session.last_searches
            result = "\n\n".join(sections)
            request = self.state()[STATE].get("delivery", {}).get("inspection_request", {})
            for identity, instruction in self._repeat_actions(self._conditions(session)).items():
                if identity in refs:
                    result = f"{identity}: {instruction}\n" + result
            if request.get("resume_review") and request["refs"][0] in refs:
                result += "\n\nThe previous review was interrupted. Call review_brief() again as your next tool, alone. It will refresh the ledger before deciding what still needs verification."
            # One row per lookup: when it came and what kind it was.
            evidence = session.evidence.snapshot()
            self.state()[STATE]["inspections"] = [
                *self.state()[STATE].get("inspections", [])[-49:],
                {
                    "evidence_seq": evidence[-1].sequence if evidence else 0,
                    "refs": len(refs),
                    "requirements": [
                        ref.upper().replace("-", "") for ref in refs if re.fullmatch(r"[RK]-?\d+", ref, re.IGNORECASE)
                    ],
                    "revision": session.claims.snapshot().state.revision,
                    "keywords": [ref for ref in refs if ref in keyed],
                    "searches": list(searches),
                    "chars": len(result),
                },
            ]
            self.save()
            return result

    @staticmethod
    def requirements_missing(session: BriefSession) -> bool:
        goal = session.goals.snapshot()
        return not goal.description.strip() or not any(ref.startswith("R") for ref, _ in requirement_entries(goal))

    def requirements_outdated(self, session: BriefSession) -> bool:
        inputs = (self.state().get(STATE) or {}).get("user_inputs", [])
        issue = "\n\n--- User follow-up ---\n\n".join(task_messages(inputs))
        return bool(inputs) and (
            session._extracted_input is None
            or session._extracted_input[0] != issue.strip()
            or (self.state().get(STATE) or {}).get("contract_policy_version") != _CONTRACT_POLICY_VERSION
        )

    async def _extract_requirements(self, session: BriefSession) -> None:
        """Use the same captured task for explicit updates and missing-contract initialization."""
        inputs = (self.state().get(STATE) or {}).get("user_inputs", [])
        if not inputs:
            raise GateError("No captured user input. Start a main-session turn before updating requirements.")
        issue = "\n\n--- User follow-up ---\n\n".join(task_messages(inputs))
        repository_context = await session.exploration_context()
        # The gate decides whether extraction is needed; the session retains its
        # defensive deduplication for independent evaluation callers.
        current_policy = (self.state().get(STATE) or {}).get("contract_policy_version") == _CONTRACT_POLICY_VERSION
        if (
            current_policy
            and not self.requirements_missing(session)
            and session._extracted_input == (issue.strip(), repository_context)
        ):
            return
        revising = bool(session.goals.snapshot().description)
        try:
            await session.start(
                issue,
                revise=revising,
                repository_context=repository_context,
                force_reextract=not current_policy,
                user_messages=task_messages(inputs),
                require_extraction=revising,
            )
        except ValueError as exc:
            raise GateError(str(exc)) from exc
        if session._extracted_input is not None:
            self.state()[STATE]["contract_policy_version"] = _CONTRACT_POLICY_VERSION
        if revising:
            self.state()[STATE]["requirements_pending"] = True

    async def update_requirements(self) -> str:
        async with self.lock:
            session = await self.ready()
            await self.flush_observations(session)
            try:
                await self._extract_requirements(session)
                self.queue_brief(session)
                return await session.inspect(["goal"])
            finally:
                self.save()

    async def flush_observations(self, session: BriefSession) -> None:
        for order, item in enumerate((self.state().get(STATE) or {}).get("user_inputs", [])):
            session.record_user_input(message_id=item["id"], text=item["text"], order=order)
        pending = (self.state().get(STATE) or {}).get("pending", [])
        while pending:
            await record_observation(session.evidence, ToolObservation(**pending[0]))
            del pending[0]
            self.save()
        # Reuse the session's replay/preview pair without advancing a due window.
        # observe(..., schedule_maintenance=False) would consume such a window.
        session._trigger.replay_unmaintained(session.evidence.snapshot())
        await session.publish_maintenance_status()
        self.save()

    def maintenance_decision(self, session: BriefSession) -> MaintenanceTriggerDecision:
        """Automatic Brief checks reconsider contracts and completed tests promptly.

        Passive observations still only queue work. Ordinary evidence retains
        the original batching windows; none of these rules asserts task success.
        """
        evidence = session.evidence.snapshot()
        if evidence and (self.state().get(STATE) or {}).get("requirements_pending"):
            return MaintenanceTriggerDecision(trigger=True, reason="requirements_changed")
        claim_state = session.claims.snapshot().state
        if (
            evidence
            and session.claims.snapshot().claims
            and set(dict(requirement_entries(session.goals.snapshot()))) - claim_state.requirement_coverage.keys()
        ):
            return MaintenanceTriggerDecision(trigger=True, reason="requirements_unassessed")
        processed = claim_state.processed_evidence_seq
        # A finished test is maintained promptly, but no more often than the test window allows.
        last = claim_state.last_maintenance_attempt_step
        step = max((item.step for item in evidence), default=0)
        if (not last or step - last >= _URGENT_STEPS) and any(
            item.sequence > processed and (item.kind == "test" or item.action_class in {"test", "new_test"})
            for item in evidence
        ):
            return MaintenanceTriggerDecision(trigger=True, reason="test_result")
        return session._trigger.preview()

    async def automatic_brief(self) -> dict[str, Any] | None:
        """Check observed work without depending on the agent choosing a tool.

        The same lock serializes explicit and automatic checks. Failed windows
        retain their cursor in standalone mode, even when the cooldown has already advanced.
        A failed attempt holds off the next automatic one (``_retry_held``): observations are
        still recorded, and update_brief or review_brief retries at once.
        """
        async with self.lock:
            session = await self.ready()
            await self.flush_observations(session)
            if self._retry_held():
                return None
            state = session.claims.snapshot().state
            changed = not self.requirements_missing(session) and self.requirements_outdated(session)
            saved = self.state()[STATE]
            target = saved.get("retry_through_seq", 0)
            if self.standalone and not target and saved.get("standalone_pending_maintenance"):
                # A pre-upgrade timeout could have persisted an attempt but no retry cursor.
                target = state.last_maintenance_attempt_step
            if target and target > state.processed_evidence_seq:
                return await self._automatic_update(session, flush_pending=True)
            if saved.get("retry_through_seq"):
                saved.pop("retry_through_seq")
                self.save()
            if not changed:
                if not self.maintenance_decision(session).trigger:
                    return None
                latest = max((item.sequence for item in session.evidence.snapshot()), default=0)
                if latest <= state.last_maintenance_attempt_step:
                    return None
                if not state.last_maintenance_ok and not session._trigger.preview().trigger:
                    return None
            if self.standalone and (changed or self.requirements_missing(session)):
                self._remember_window(session)
            return await self._automatic_update(session)

    def _retry_held(self) -> bool:
        """Whether a failed automatic attempt still holds off the next one.

        A hold further ahead than the longest one is a clock that moved back: it has lapsed.
        """
        retry = (self.state().get(STATE) or {}).get(_RETRY)
        return bool(retry) and 0 < retry["not_before"] - self.clock() <= _RETRY_MAX_SECONDS

    async def _automatic_update(self, session: BriefSession, **options: bool) -> dict[str, Any]:
        """One automatic attempt, counted as failed until ``_update_brief`` clears the count on success.

        The count is saved before the model call: recording a failure afterwards
        would miss the call that never returns, which the host cancels from outside,
        past any except clause. The hold is timed again when the attempt ends, since
        a hung call outlasts a hold stamped at its start.
        """
        saved = self.state()[STATE]
        failures = (saved.get(_RETRY) or {}).get("failures", 0) + 1
        saved[_RETRY] = {"failures": failures, "not_before": self.clock() + _retry_hold(failures)}
        self.store.save(saved)
        try:
            return await self._update_brief(session, **options)
        finally:
            # No await here: this also runs while the attempt is being cancelled.
            saved = None if self.closed or self._state is None else self._state.get(STATE)
            if saved is not None and (retry := saved.get(_RETRY)):
                retry["not_before"] = self.clock() + _retry_hold(retry["failures"])
                self.store.save(saved)

    def _remember_window(self, session: BriefSession) -> None:
        evidence = session.evidence.snapshot()
        if evidence and evidence[-1].sequence > session.claims.snapshot().state.processed_evidence_seq:
            self.state()[STATE]["retry_through_seq"] = evidence[-1].sequence
            self.save()

    async def update_brief(self) -> dict[str, Any]:
        async with self.lock:
            session = await self.ready()
            if redirect := self._redirect_once():
                return redirect
            result = await self._update_brief(session, flush_pending=True)
            if (
                self.auto_update_requirement_status
                and result["outcome"] == "unchanged"
                and not result["maintenance_error"]
            ):
                await self._recheck_inspected(session, result)
            result.update(await self._verification_plan(session))
            return result

    async def _verification_plan(self, session: BriefSession) -> dict:
        """Carry the outstanding work across refreshes, including items just reassessed as partial."""
        state = session.current_claims().state
        pending = {}
        expired = []
        for identity, _ in requirement_entries(session.goals.snapshot()):
            row = state.requirement_status.get(identity)
            coverage = state.requirement_coverage.get(identity)
            if (row and row.expired) or (
                self.auto_update_requirement_status and coverage and coverage.expired_ids and not coverage.assessed
            ):
                expired.append(identity)
            elif not coverage or coverage.assessed != "met":
                pending.setdefault(coverage.assessed if coverage and coverage.assessed else "unverified", []).append(
                    identity
                )
        plan = {}
        current = self._conditions(session)
        repeats = self._repeat_actions(current)
        actions = {
            key: {"diagnosis": row.diagnosis, "next": row.guidance, "evidence": list(row.evidence_refs)}
            for key, row in state.requirement_status.items()
            if row.diagnosis and row.guidance and key in current
        }
        if actions:
            plan["requirement_actions"] = actions
        if repeats:
            plan["no_progress"] = repeats
        if expired:
            plan["still_expired"] = expired
        if pending:
            plan["unfinished"] = pending
            # Group shared evidence separately from freshness. An expired citation cannot settle a check.
            shared = {}
            for group in pending.values():
                for key in group:
                    row = state.requirement_status.get(key)
                    if row and row.about == "behaviour":
                        for ref in row.evidence_refs:
                            shared.setdefault(ref, []).append(key)
            groups = {ref: keys for ref, keys in shared.items() if len(keys) > 1}
            if groups:
                plan["shared_checks"] = groups
        names = await session.reusable_checks()
        if names:
            plan["passed_checks"] = names
            plan["reuse"] = (
                "Reuse these named passes for the same assertions on unchanged code. Compare each proposed "
                "filter, including every loop iteration. Skip covered tests. A different condition needs new evidence."
            )
        if expired or pending:
            gap = (self.pending_brief() or {}).get("inspect_gap")
            candidates = expired or [key for group in pending.values() for key in group]
            target = gap[0] if gap and gap[0] in candidates else candidates[0]
            plan["next_check"] = (
                f"Inspect current links with inspect_brief({dump([target])}) alone first. "
                "Resolve all remaining groups, including partial and unverified after expiry clears. "
                "For shared_checks, inspect the common output once. If names are missing, run the relevant files "
                "together with names visible, before trying individual filters. Run tests separately from writes or Git commits. "
                "Use a separate read-only command to verify repository state. Update and review again after new evidence. "
                "If blocked, report each remaining ID and reason."
            )
        elif any(not row.get("resolved_revision") for row in state.maintenance_rejections):
            plan["next_check"] = "Resolve the pending maintenance operations before closing. Reuse passing tests."
        elif names:
            plan["next_check"] = "No outstanding requirement checks. Do not rerun passing subsets."
        if actions and not expired:
            focus = next(iter(actions))
            plan["next_check"] = f"{focus}: " + repeats.get(focus, "") + " " + actions[focus]["next"]
        if state.pending_status_checks:
            plan["next_check"] = "Evidence changed since the last review. Call review_brief() to reassess it."
        if self.standalone:
            plan.update(self._inspection_action())
        return plan

    async def _recheck_inspected(self, session: BriefSession, result: dict) -> None:
        """An explicit update after inspection can settle an overlooked assertion without a new run."""
        saved = self.state()[STATE]
        state = session.current_claims().state
        seen = saved.get("rechecked", {})
        pending = frozenset(
            identity
            for lookup in saved.get("inspections", [])
            if lookup.get("revision") == state.revision and lookup["evidence_seq"] == result["latest_evidence_seq"]
            for identity in lookup.get("requirements", [])
            if seen.get(identity) != state.revision
            and (record := state.requirement_status.get(identity))
            and (record.expired or (record.check and record.status != "met" and record.evidence_refs))
        )
        if not pending:
            return
        accepted, _, _ = await session.assess_requirements(linked_only=True, recheck=pending)
        saved["rechecked"] = {**seen, **dict.fromkeys(pending, state.revision)}
        result["rechecked"] = {
            identity: accepted.get(
                identity, "No accepted status. Check current links and independently verified exit codes."
            )
            for identity in sorted(pending)
        }
        if accepted:
            self.queue_brief(session)
            result["brief"] = session.brief_for_request()
            result["outcome"] = "updated"
        self.save()

    async def review_brief(self) -> dict[str, Any]:
        """Refresh an existing Brief, then offer a ledger-based advisory review."""
        async with self.lock:
            if redirect := self._redirect_once(review=True):
                return redirect
            existing = self.latest_brief()
            bootstrap = False
            if self.standalone and not existing:
                session = await self.ready()
                await self.flush_observations(session)
                bootstrap = self.maintenance_decision(session).trigger or bool(
                    self.state()[STATE].get("retry_through_seq")
                )
            if not bootstrap and (not existing or not existing.get("body", "").strip()):
                return {
                    "outcome": "skipped",
                    "reason": "no_brief",
                    "advisory_only": True,
                    "reminder": "No existing Brief; review skipped without initialization or maintenance.",
                }
            session = await self.ready()
            try:
                outcome = await self._update_brief(session, flush_pending=True)
            except Exception as exc:
                # Cancellation still propagates. Do not present a saved old Brief as fresh.
                return {
                    "outcome": "review_incomplete",
                    "advisory_only": True,
                    "maintenance_error": type(exc).__name__,
                    "reminder": "Brief maintenance failed; no fresh review was generated. "
                    "Check maintenance diagnostics and retry, or report that final review remains unverified.",
                }
            error = outcome["maintenance_error"]
            if error and error != "partial_delta":
                return {
                    "outcome": "review_incomplete",
                    "advisory_only": True,
                    "maintenance_error": error,
                    "reminder": "Brief maintenance did not commit a fresh Brief; the saved Brief may be outdated. "
                    "Retry maintenance or report that final review remains unverified.",
                }
            closing, ran = await self._closing_review(session)
            if ran and "error" not in closing:
                error = session.maintenance_status().error
            if session.claims.apply_pending_status_checks():
                self.queue_brief(session)
                self.state()[STATE].pop("last_open", None)
            # Each requirement still marked and without a standing status is assessed from its cited
            # evidence and the status recorded in the ledger; where it does not hold, the earlier
            # marker stays. The others keep the status, reason and check the ledger already holds.
            # A confirmed inspection may reopen its one target once, even on the same snapshot.
            # A failed assessment call assessed nothing, so this review is no round of the review
            # loop: it records neither this ledger state as assessed nor what it left open, and it
            # keeps a confirmed continuation. The next review asks again and is the one compared
            # with the review before.
            assessment_error = ""
            seen = outcome["latest_evidence_seq"]
            assessed_at = [session.claims.snapshot().state.revision, seen]
            previous = self.state()[STATE].get("last_open")
            explanations: dict[str, str] = {}
            checks: dict[str, str] = {}
            resume = self.state()[STATE].get("resume_review")
            if (
                resume
                and previous is not None
                and previous.get("assessed_at") == assessed_at
                and resume in session.assessment_focus()
            ):
                accepted, explanations, checks = await session.assess_requirements(recheck=frozenset({resume}))
                assessment_error = session.assessment_error
                if accepted:
                    self.queue_brief(session)
            elif previous is not None and previous.get("assessed_at") == assessed_at:
                explanations, checks = previous["explanations"], previous["checks"]
            elif session.assessment_focus():
                accepted, explanations, checks = await session.assess_requirements()
                assessment_error = session.assessment_error
                if accepted:
                    self.queue_brief(session)  # the final Brief shows the assessed statuses
            # New evidence since the previous review that left the same requirements open ends the
            # review loop, whatever marker each carries: a status that lapsed and was assessed again
            # is no progress.
            still_open = list(session.open_markers())
            conditions = self._conditions(session)
            unchanged = (
                not assessment_error
                and bool(still_open)
                and previous is not None
                and previous.get("open") == still_open
                and previous.get("conditions", conditions) == conditions
                and (previous["evidence_seq"] < seen or previous["unchanged"])
            )
            if not assessment_error:
                self.state()[STATE]["last_open"] = {
                    "open": still_open,
                    "conditions": conditions,
                    "explanations": explanations,
                    "checks": checks,
                    "assessed_at": assessed_at,
                    "evidence_seq": seen,
                    "unchanged": unchanged,
                }
            state = session.current_claims().state
            for key in conditions:
                row = state.requirement_status[key]
                if row.diagnosis:
                    checks[key] = row.guidance
            if self.standalone and unchanged:
                self.state()[STATE].setdefault("action_history", {}).update(
                    {key: value for key, value in conditions.items() if state.requirement_status[key].diagnosis}
                )
                self.queue_brief(session)
            coverage = session.current_claims().state.requirement_coverage
            requirement_statuses: dict[str, list[str]] = {"met": [], "partial": [], "unverified": [], "by_rule": []}
            for identity, _ in requirement_entries(session.goals.snapshot()):
                row = coverage.get(identity)
                requirement_statuses[(row.assessed if row else "") or "by_rule"].append(identity)
            assessment = {status: len(ids) for status, ids in requirement_statuses.items()}
            state = session.claims.snapshot().state
            pending_steps = sum(item.sequence > state.processed_evidence_seq for item in session.evidence.snapshot())
            if (
                error == "partial_delta"
                and not pending_steps
                and not closing.get("error")
                and await session.claims.resolve_obsolete_deactivations()
            ):
                state = session.claims.snapshot().state
                error = session.maintenance_status().error
                self.queue_brief(session)
            saved = self.state()[STATE]
            reviews = saved.get("reviews", [])
            last = reviews[-1] if reviews else {}
            first = not saved.get("guidance_shown")
            if assessment_error:
                failed_ids = list(session.failed_assessment_ids)
                repeated_failure = (
                    bool(last.get("assessment_error"))
                    and last["revision"] == state.revision
                    and last["evidence_seq"] == seen
                    and last.get("failed_assessment_ids") == failed_ids
                )
                retry = (
                    "Report the affected IDs as not reassessed and stop retrying this unchanged review."
                    if repeated_failure
                    else "Call review_brief() once more now, before inspecting or running any tests."
                )
                notice = f"Requirement assessment call failed ({assessment_error}) for {_listed(failed_ids)}. {retry}"
                self.queue_brief(session, assessment_notice=notice)
                open_items = {}
            else:
                # A failed call consumes neither the first review guidance nor a confirmed continuation.
                saved["guidance_shown"] = True
                saved.pop("resume_review", None)
                if last.get("assessment_error"):
                    self.queue_brief(session)
                open_items = session.open_items(explanations, checks, unchanged=unchanged, repeat=not first)
            latest = self.latest_brief()
            failures = outcome["failure_review"]
            # One row per review call: when it came, and what the closing pass left for the agent.
            saved["reviews"] = [
                *reviews[-19:],
                {
                    "evidence_seq": outcome["latest_evidence_seq"],
                    "revision": state.revision,
                    "closing_ran": ran,
                    "open_before": closing["open_before"],
                    "open_after": closing["open_after"],
                    "explained": len(explanations),
                    "assessed": sum(assessment.values()) - assessment["by_rule"],
                    "assessment_error": assessment_error,
                    **({"failed_assessment_ids": failed_ids} if assessment_error else {}),
                    "unchanged": unchanged,
                    "groups_returned": len(open_items.get("groups", ())),
                    "items_omitted": open_items.get("omitted_items", 0),
                },
            ]
            self.save()
            summary = {
                "advisory_only": True,
                "maintenance_error": error,
                "revision": state.revision,
                "brief_sequence": latest["sequence"],
                "processed_evidence_seq": state.processed_evidence_seq,
                "latest_evidence_seq": outcome["latest_evidence_seq"],
                "pending_evidence_steps": pending_steps,
                "closing_maintenance": {
                    key: value
                    for key, value in closing.items()
                    if key not in {"key", "explanations", "checks", "statuses"}
                },
                "open_items": open_items,
                "assessment": assessment,
                **(
                    {"assessment_error": assessment_error}
                    if assessment_error or not self.auto_update_requirement_status
                    else {}
                ),
                **({} if self.auto_update_requirement_status else {"requirement_statuses": requirement_statuses}),
                "failure_evidence_ids": [item["evidence_id"] for item in failures],
                "pending_maintenance_items": sum(
                    not item.get("resolved_revision") for item in state.maintenance_rejections
                ),
            }
            if assessment_error:
                return {
                    **summary,
                    "outcome": "review_incomplete",
                    "failed_assessment_ids": failed_ids,
                    "priority_checks": [],
                    "review_items": [],
                    "review_guidance": retry,
                    "next_check": retry,
                    **({} if repeated_failure else {"next_action": {"tool": "review_brief"}}),
                    "reminder": notice,
                }
            priority = list(session.review_checks())
            if failures and len(priority) < 5:
                refs = ", ".join(item["evidence_id"] for item in failures[:3])
                priority.append(
                    f"Historical failed checks: {refs} ({len(failures)} total; not current-defect verdicts). "
                    "Pass an E-ID to inspect_brief and compare the original input/expected/actual with a later "
                    "same-condition result; justify changed expectations from the original contract."
                )
            # Avoid a second unbounded list of generic urgent items behind the focus list.
            review_items = [] if priority else list(session.final_review())[:5]

            plan = await self._verification_plan(session)
            if unchanged and self.standalone and plan.get("no_progress"):
                # Do not rearm the same inspection in either the return or the next injected Brief.
                if plan.get("next_action", {}).get("refs", [""])[0] in plan["no_progress"]:
                    plan.pop("next_action")
                plan["next_check"] = (
                    "No progress on the same conditions. Do not repeat inspection, equivalent tests or review. "
                    "Only continue for a distinct discriminating check or an implementation fix. "
                    "Otherwise report the unresolved IDs and stop."
                )
                priority = []
            open_description = (
                "what the Brief still marks ! or ?"
                if self.auto_update_requirement_status
                else "what is still open (! or ?)"
            )
            return {
                "outcome": "review_incomplete"
                if error
                or pending_steps
                or closing.get("error")
                or any(not row.get("resolved_revision") for row in state.maintenance_rejections)
                else "review_ready",
                **summary,
                "priority_checks": priority,
                "review_items": review_items,
                **plan,
                "review_guidance": REVIEW_GUIDANCE if first else REVIEW_GUIDANCE_AGAIN,
                "reminder": plan["next_check"]
                if unchanged and self.standalone and plan.get("no_progress")
                else (
                    (
                        "Closing review failed. Check closing_maintenance.error before completion. "
                        if closing.get("error")
                        else ""
                    )
                    + (
                        "Maintenance is partial; accepted updates were saved, but rejected operations remain unverified. "
                        if error
                        else ""
                    )
                    + (
                        f"{pending_steps} evidence observations remain unprocessed; this review is incomplete. "
                        if pending_steps
                        else ""
                    )
                    + (
                        (
                            "Start with priority_checks: these are recorded comparison limits, not established defects. "
                            "Inspect other linked Claims and original Evidence; check each condition if still unverified, "
                            "or cite the supporting result. "
                            f"open_items lists {open_description} after a closing maintenance pass, each with why and the check to run; "
                            "run each check on the final code and call review once more, or name the ID and why its check cannot be run in the final answer; "
                            "when open_items says the same items were open at your previous review, do not call review again. "
                            'Use inspect_brief(["contract_review"]) only if you need the full requirement/claim comparison records. '
                            "Before committing/submitting the patch or reporting completion, inspect the listed IDs "
                            "against the latest Brief; check concrete failures and unverified public behavior within the remaining budget. "
                            "Derive expected results from the original requirements and repository contract, not the implementation. "
                            "Check affected paths after the latest edit; a passing self-written test covers only its exercised case. "
                            "For each priority check, cite the same-condition Evidence and contract basis or explicitly report it unverified. Receiving this review, committing, or replacing a Claim does not resolve it. Fix confirmed problems or state what remains unresolved. Weak coverage is not proof of a defect, "
                            "and an empty review list is not proof of completion. This advisory review does not block submission. "
                            "For an unclear priority check, pass its R-ID and linked C-ID together to inspect_brief; "
                            "open a linked E-ID if the input or output matters." + " " + INSPECT_IDS
                        )
                        if first
                        else (
                            "As in your first review of this turn: settle priority_checks and open_items on the final "
                            "code, or report them as unverified with the reason. Pass any R, K, C or E ID to "
                            "inspect_brief for its records. This advisory review does not block submission."
                        )
                    )
                    + (
                        ' Use inspect_brief(["maintenance"]) for unresolved rejected updates.'
                        if error == "partial_delta"
                        else ""
                    )
                    + (
                        " Checks that failed earlier are in failure_evidence_ids: pass an E-ID to "
                        "inspect_brief for its command and output."
                        if failures and first
                        else ""
                    )
                ),
                "failure_review_guidance": (
                    "" if not failures else FAILED_CHECKS_GUIDANCE if first else REVIEW_GUIDANCE_AGAIN
                ),
            }

    async def _closing_review(self, session: BriefSession) -> tuple[dict[str, Any], bool]:
        """One more maintenance window for what the Brief still marks weak, before the agent sees it.

        The ordinary window only folds in new evidence. This one re-reads the stale Claims of
        the weak requirements against checks recorded after the latest change, so the agent is
        handed what is really open instead of our own unfinished bookkeeping. The result is
        reused while the ledger and the evidence are unchanged; returns it and whether it ran now.
        """

        def key() -> list[int]:
            return [
                session.claims.snapshot().state.revision,
                max((item.sequence for item in session.evidence.snapshot()), default=0),
            ]

        saved = self.state()[STATE].get("closing_review")
        if saved and saved["key"] == key() and "error" not in saved:
            return saved, False
        focus = session.closing_focus()
        row: dict[str, Any] = {"open_before": len(focus)}
        if focus:
            before = key()[0]
            try:
                await session.maintain(phase=self.phase, reassess_requirements=True, closing_focus=focus)
                if self.standalone and session.maintenance_status().error == "partial_delta":
                    await self._recover_rejections(session)
            except Exception as exc:
                # Cancellation still propagates. The ordinary refresh above stands on its own.
                row["error"] = type(exc).__name__
            else:
                status = session.maintenance_status().error
                if status not in {"", "partial_delta"}:
                    row["error"] = status
            if key()[0] > before:
                self.queue_brief(session)
        row.update(open_after=len(session.closing_focus()), key=key())
        self.state()[STATE]["closing_review"] = row
        return row, bool(focus)

    async def finish_turn(self) -> dict[str, Any] | None:
        """Persist a tail snapshot and finish our own bookkeeping; this is not delivery or a further agent run.

        Always process outstanding evidence and Claim links. Only automatic mode
        reassesses requirements here. Otherwise keep the last reviewed statuses
        across turns until the agent explicitly calls review_brief.
        """
        async with self.lock:
            session = await self.ready()
            await self.flush_observations(session)
            if self.state()[STATE].pop("guidance_shown", None):
                self.save()  # the next turn's first review gives the full guidance again
            if self.requirements_missing(session):
                return None
            state = session.claims.snapshot().state
            latest = max((item.sequence for item in session.evidence.snapshot()), default=0)
            outcome = None
            if latest > state.processed_evidence_seq:
                # Do not retry an already failed window merely because the turn ended.
                if not state.last_maintenance_ok and latest <= state.last_maintenance_attempt_step:
                    return None
                if self._retry_held():
                    # The end of a turn is no reason to cut the hold short; keep the window for the retry.
                    if self.standalone:
                        self._remember_window(session)
                    return None
                outcome = await self._automatic_update(session, flush_pending=True, stage_end=True)
                if outcome["maintenance_error"] not in {"", "partial_delta"}:
                    return outcome
            saved = self.state()[STATE]
            if session.closing_due(seen=(saved.get("closing_review") or {"key": [0, 0]})["key"][1]):
                closing, _ = await self._closing_review(session)
                saved["turn_closings"] = [
                    *saved.get("turn_closings", [])[-19:],
                    {
                        "evidence_seq": latest,
                        **{
                            key: value
                            for key, value in closing.items()
                            if key not in {"key", "explanations", "checks", "statuses"}
                        },
                    },
                ]
                self.save()
            if self.auto_update_requirement_status:
                await self._assess_lapsed(session, latest, "turn_end")
            return outcome

    async def _assess_lapsed(self, session: BriefSession, latest: int, when: str) -> None:
        """One assessment of the requirements still marked without a standing status, per ledger state.

        New support can resolve open checks while their prior assessment remains visible.
        A met requirement needs a new assessment only if its proof lapsed or was contradicted.
        No call when nothing marked has a linked Claim without a standing status, or when this
        ledger state was already assessed, by a review or here.
        """
        saved = self.state()[STATE]
        key = [session.claims.snapshot().state.revision, latest]
        coverage = session.current_claims().state.requirement_coverage
        if not any(
            (row := coverage.get(identity)) is not None and row.claim_ids and session.needs_assessment(identity)
            for identity in session.assessment_focus()
        ) or key in (saved.get("assessed_at"), (saved.get("last_open") or {}).get("assessed_at")):
            return
        accepted, _, _ = await session.assess_requirements(linked_only=True)
        saved["assessed_at"] = key
        saved["assessments"] = [
            *saved.get("assessments", [])[-39:],
            {"when": when, "evidence_seq": latest, "revision": key[0], "accepted": len(accepted)},
        ]
        if accepted:
            self.queue_brief(session)  # the saved Brief shows the assessed statuses
        self.save()

    async def _recover_rejections(self, session: BriefSession) -> None:
        """One repair batch per refresh, at most two attempts per operation key.

        Reserve durably before the model call; repeated review and restored
        sessions cannot reset the limit. Exhaustion keeps the original rejection.
        """
        saved = self.state()[STATE]
        attempts = saved.setdefault("maintenance_recovery_attempts", {})
        keys = tuple(
            dict.fromkeys(
                row["key"]
                for row in session.claims.snapshot().state.maintenance_rejections
                if not row.get("resolved_revision") and row.get("key") and attempts.get(row["key"], 0) < 2
            )
        )
        if not keys:
            return
        for key in keys:
            attempts[key] = attempts.get(key, 0) + 1
        self.save()
        await session.maintain(phase=self.phase, recover_pending=keys)

    async def _update_brief(
        self,
        session: BriefSession,
        *,
        flush_pending: bool = False,
        stage_end: bool = False,
    ) -> dict[str, Any]:
        """Update with the caller holding the gate lock."""
        try:
            await self.flush_observations(session)
            initialized = self.requirements_missing(session)
            refreshed = initialized or self.requirements_outdated(session)
            if refreshed:
                await self._extract_requirements(session)
                if self.requirements_missing(session):
                    raise GateError(
                        "Could not initialize Goal and Requirements; any reported symptoms remain as background in Goal. Brief maintenance was not run."
                    )
            decision = self.maintenance_decision(session)
            if (
                flush_pending
                and not decision.trigger
                and any(
                    item.sequence > session.claims.snapshot().state.processed_evidence_seq
                    for item in session.evidence.snapshot()
                )
            ):
                decision = MaintenanceTriggerDecision(
                    trigger=True, reason="turn_end" if stage_end else "explicit_refresh"
                )
            before = session.claims.snapshot().state.revision
            if decision.trigger:
                if self.standalone:
                    self._remember_window(session)
                await session.maintain(
                    phase=self.phase,
                    stage_end=stage_end,
                    reassess_requirements=(
                        decision.reason in {"requirements_changed", "requirements_unassessed"}
                        or bool(
                            set(dict(requirement_entries(session.goals.snapshot())))
                            - session.claims.snapshot().state.requirement_coverage.keys()
                        )
                    ),
                )
            accepted_partial = (
                session.claims.snapshot().state.revision > before
                and session.maintenance_status().error == "partial_delta"
            )
            await self._recover_rejections(session)
            state = session.claims.snapshot().state
            after = state.revision
            if self.auto_update_requirement_status and after > before:
                # The window changed the ledger: statuses assessed on the old links lapsed.
                latest = max((item.sequence for item in session.evidence.snapshot()), default=0)
                await self._assess_lapsed(session, latest, "window")
                state = session.claims.snapshot().state
            if decision.trigger and state.last_maintenance_ok and after > before:
                self.state()[STATE]["requirements_pending"] = False
            if any(
                row.get("operation") == "requirement_coverage" and not row.get("resolved_revision")
                for row in state.maintenance_rejections
            ):
                self.state()[STATE]["requirements_pending"] = True
            outcome = "updated" if after > before else "unchanged"
            result = {
                "outcome": outcome,
                "maintenance_due": decision.trigger,
                "requirements_initialized": initialized,
                "requirements_refreshed": refreshed,
                "reason": decision.reason,
                "remaining_evidence_steps": decision.remaining,
                "revision": after,
                "processed_evidence_seq": state.processed_evidence_seq,
                "latest_evidence_seq": max((item.sequence for item in session.evidence.snapshot()), default=0),
                "maintenance_error": session.maintenance_status().error,
                "brief": session.brief_for_request(),
            }
            if flush_pending:
                result["failure_review"] = failed_check_reviews(session.claims.snapshot(), session.evidence.snapshot())
                result["completion_review"] = COMPLETION_REVIEW if result["failure_review"] else ""
            if result["maintenance_error"] in {"", "partial_delta"} or accepted_partial:
                self.queue_brief(session)
                saved = self.state()[STATE]
                saved.pop(_RETRY, None)
                if state.processed_evidence_seq >= saved.get("retry_through_seq", 0):
                    saved.pop("retry_through_seq", None)
                    if not saved.get("pending") and saved.get("standalone_pending_maintenance") == "automatic":
                        saved.pop("standalone_pending_maintenance")
            return result
        finally:
            self.save()

    async def aclose(self) -> None:
        async with self.lock:
            self.closed = True
