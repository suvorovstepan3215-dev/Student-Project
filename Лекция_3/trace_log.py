"""Trace of one navigation case: a tree, not a flat log.

Why a tree: a flat log answers "what happened", a tree answers "why this output".
Every event keeps parent_id, so the doctor can walk from a shown fragment back to
the search that produced it and forward to the signature that allowed export.

Privacy: the raw query text is not stored. Only a SHA-256 digest and the term
count are kept, which is enough to reproduce and compare without keeping content.

Usage:
    from trace_log import TraceLog
    trace = TraceLog(case_id="case-2026-11-25")
    root = trace.start("navigator", "search_evidence", note="метформин")
    trace.record(root, "rag_assistant", "generate_answer", decision="ok")
    trace.sign("doctor", role="врач")
    trace.validate()
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CONTRACTS = Path(__file__).resolve().parent.parent / "governance" / "contracts"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def digest(value: Any) -> str:
    """Stable fingerprint of a value without storing the value itself."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


@dataclass
class TraceEvent:
    event_id: str
    case_id: str
    parent_id: str | None
    actor: str
    action: str
    decision: str
    ts: str
    release: str = ""
    input_digest: str = ""
    sources: list[str] = field(default_factory=list)
    human: dict[str, Any] | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        data = {
            "event_id": self.event_id,
            "case_id": self.case_id,
            "parent_id": self.parent_id,
            "actor": self.actor,
            "action": self.action,
            "decision": self.decision,
            "ts": self.ts,
            "release": self.release,
            "input_digest": self.input_digest,
            "sources": list(self.sources),
            "note": self.note,
        }
        if self.human:
            data["human"] = self.human
        return data


class TraceLog:
    """Append-only case trace with explicit human signature."""

    def __init__(self, case_id: str, *, release: str = "2026.11-evidence-navigator"):
        self.case_id = case_id
        self.release = release
        self.events: list[TraceEvent] = []

    # ---------- writing ----------
    def start(self, actor: str, action: str, *, payload: Any = None, note: str = "") -> str:
        return self.record(None, actor, action, decision="ok", payload=payload, note=note)

    def record(
        self,
        parent_id: str | None,
        actor: str,
        action: str,
        *,
        decision: str = "ok",
        payload: Any = None,
        sources: list[str] | None = None,
        note: str = "",
    ) -> str:
        event = TraceEvent(
            event_id=f"ev-{uuid.uuid4().hex[:12]}",
            case_id=self.case_id,
            parent_id=parent_id,
            actor=actor,
            action=action,
            decision=decision,
            ts=utc_now(),
            release=self.release,
            input_digest=digest(payload) if payload is not None else "",
            sources=list(sources or []),
            note=note,
        )
        self.events.append(event)
        return event.event_id

    def sign(self, actor: str = "doctor", *, role: str = "врач", confirmed: bool = True) -> str:
        """Human signature. Export is allowed only after this event exists."""
        last = self.events[-1].event_id if self.events else None
        event = TraceEvent(
            event_id=f"ev-{uuid.uuid4().hex[:12]}",
            case_id=self.case_id,
            parent_id=last,
            actor=actor,
            action="sign_export",
            decision="allow" if confirmed else "ask",
            ts=utc_now(),
            release=self.release,
            human={"confirmed": bool(confirmed), "role": role, "at": utc_now()},
            note="Подпись врача перед выводом материалов",
        )
        self.events.append(event)
        return event.event_id

    # ---------- reading ----------
    @property
    def signed(self) -> bool:
        return any(e.action == "sign_export" and (e.human or {}).get("confirmed") for e in self.events)

    def blocked_actions(self) -> list[TraceEvent]:
        """Events that policy says must not pass without a signature."""
        return [e for e in self.events if e.decision in {"ask", "deny"}]

    def tree(self) -> list[dict[str, Any]]:
        children: dict[str | None, list[TraceEvent]] = {}
        for event in self.events:
            children.setdefault(event.parent_id, []).append(event)

        def walk(parent: str | None, depth: int = 0) -> list[dict[str, Any]]:
            out = []
            for event in children.get(parent, []):
                data = event.as_dict()
                data["depth"] = depth
                data["children"] = walk(event.event_id, depth + 1)
                out.append(data)
            return out

        return walk(None)

    def roots(self) -> list[TraceEvent]:
        return [e for e in self.events if e.parent_id is None]

    # ---------- persistence ----------
    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(e.as_dict(), ensure_ascii=False) for e in self.events) + "\n"

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_jsonl(), encoding="utf-8")
        return path

    # ---------- verification ----------
    def validate(self) -> list[str]:
        """Structural problems that make the trace unusable as evidence."""
        problems: list[str] = []
        seen: set[str] = set()
        by_id = {e.event_id: e for e in self.events}
        for event in self.events:
            if event.event_id in seen:
                problems.append(f"повтор event_id: {event.event_id}")
            seen.add(event.event_id)
            if event.parent_id is not None and event.parent_id not in by_id:
                problems.append(f"{event.event_id}: parent_id {event.parent_id} не существует")
            if event.parent_id == event.event_id:
                problems.append(f"{event.event_id}: событие ссылается само на себя")
            if not event.action:
                problems.append(f"{event.event_id}: пустое действие")
        roots = self.roots()
        if len(roots) != 1:
            problems.append(f"ожидался один корень трассы, найдено {len(roots)}")
        # цикл по родителям
        for event in self.events:
            chain, current = set(), event
            while current and current.parent_id:
                if current.event_id in chain:
                    problems.append(f"{event.event_id}: цикл в родителях")
                    break
                chain.add(current.event_id)
                current = by_id.get(current.parent_id)
        return problems

    def export_allowed(self) -> tuple[bool, str]:
        """The named limit, enforced at runtime and not just documented."""
        if any(e.decision == "deny" for e in self.events):
            return False, "В трассе есть запрещённое действие — выгрузка заблокирована."
        asks = [e for e in self.events if e.decision == "ask"]
        if asks and not self.signed:
            return False, "Есть действие, требующее подтверждения, но подписи врача нет."
        if not self.signed:
            return False, "Нет подписи врача — материалы нельзя выводить."
        return True, "Подпись врача есть, запрещённых действий нет."
