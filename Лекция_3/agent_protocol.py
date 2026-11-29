"""Протокол между агентами: передача задачи, а не три имени в YAML.

Проблема, которую это решает. В `policy.yaml` три агента, но по факту был один
конвейер: функции вызывались подряд, и никто никому ничего не передавал. Слово
«мультиагентная» держалось на декларации. Формально чек-лист закрыт, содержательно —
нет: не было ни подзадачи, ни отказа от подзадачи, ни следа того, кто и кому что
поручил.

Здесь появляется настоящий обмен. Каждый шаг — это сообщение с адресатом,
задачей, ожидаемым результатом и бюджетом; каждое сообщение пишется в трассу
как отдельное событие, поэтому в дереве видно: `navigator` поручил поиск,
`rag_assistant` вернул пакет, `evidence-check` его проверил и заблокировал.
Врач видит не «система решила», а последовательность передач с решениями.

Три правила, которые делают обмен осмысленным, а не декоративным:

1. **Получатель может отказаться.** `Handoff.accept()` проверяет политику:
   если действие запрещено агенту, сообщение не принимается и это видно в трассе.
   Отказ — нормальное состояние, а не ошибка.
2. **Бюджет — часть сообщения.** У подзадачи есть предел фрагментов и символов;
   превышение возвращается как `budget_exceeded`, а не молча обрезается.
3. **Результат возвращается по контракту.** `HandoffResult` всегда содержит
   вердикт и причину. «Пусто» без причины запрещено: это худший ответ для врача.

Ограничение, названное честно: агенты не торгуются и не планируют. Это
детерминированный протокол с явными передачами — шаг вперёд по сравнению с
последовательными вызовами, но не свободная координация. Написано здесь, чтобы
слово «мультиагентный» не читалось шире, чем есть.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from policy_check import can

# Кто кому может поручать задачи. Направление фиксировано: координатор не может
# появиться «снизу», а проверяющий скилл не поручает поиск. Это не ограничение
# ради ограничения: цикл поручений между равными агентами — источник бесконечных
# петель, которые невозможно объяснить врачу.
DELEGATION = {
    ("navigator", "rag_assistant"): "retrieve_and_answer",
    ("navigator", "graph_builder"): "build_subgraph",
    ("rag_assistant", "evidence-check"): "verify_answer",
    ("graph_builder", "evidence-check"): "verify_answer",
}

# Имена в протоколе и в политике могут отличаться написанием; одно место для перевода.
POLICY_AGENT = {
    "navigator": "navigator",
    "rag_assistant": "rag_assistant",
    "graph_builder": "graph_builder",
    "evidence-check": "evidence_check",
}

AGENT_ROLES = {
    "navigator": "координатор: формулирует задачу и собирает выдачу",
    "rag_assistant": "поиск и ответ по фрагментам",
    "graph_builder": "подграф связей и цитирований",
    "evidence-check": "проверка прослеживаемости; может заблокировать",
}

# Действие, которое агент выполняет, принимая задачу. Используется для проверки
# политики: запрещённое действие не принимается вовсе.
DELEGATED_ACTION = {
    "retrieve_and_answer": "retrieve_fragments",
    "build_subgraph": "build_subgraph",
    # Проверяющий выполняет именно проверку, а не генерацию ответа: в политике
    # это отдельное право, и оно позволяет блокировку.
    "verify_answer": "verify_answer",
}


@dataclass
class Handoff:
    """Сообщение от одного агента другому."""

    sender: str
    recipient: str
    task: str
    payload: dict[str, Any] = field(default_factory=dict)
    budget: dict[str, int] = field(default_factory=lambda: {"max_fragments": 8, "max_chars": 6000})
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return (self.sender, self.recipient) in DELEGATION and DELEGATION[(self.sender, self.recipient)] == self.task

    def policy_decision(self) -> str:
        action = DELEGATED_ACTION.get(self.task, self.task)
        return can(POLICY_AGENT.get(self.recipient, self.recipient), action)

    def accept(self) -> tuple[bool, str]:
        """Принять или отказать. Отказ — решение, которое видно в трассе."""
        if not self.allowed:
            return False, f"{self.sender} не может поручить «{self.task}» агенту {self.recipient}."
        decision = self.policy_decision()
        if decision == "deny":
            return False, f"Политика запрещает {self.recipient} действие {DELEGATED_ACTION.get(self.task, self.task)}."
        return True, f"Принято: {AGENT_ROLES.get(self.recipient, self.recipient)}."

    def as_dict(self) -> dict[str, Any]:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "task": self.task,
            "budget": dict(self.budget),
            "reason": self.reason,
            "policy": self.policy_decision(),
        }


@dataclass
class HandoffResult:
    """Ответ получателя. Всегда с вердиктом и причиной — «пусто» без причины запрещено."""

    sender: str
    task: str
    verdict: str  # ok / refused / blocked / budget_exceeded / empty
    reason: str
    artifacts: dict[str, Any] = field(default_factory=dict)
    within_budget: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "sender": self.sender,
            "task": self.task,
            "verdict": self.verdict,
            "reason": self.reason,
            "within_budget": self.within_budget,
            "artifact_keys": sorted(self.artifacts),
        }


def _within_budget(fragments: list[dict[str, Any]], budget: dict[str, int]) -> tuple[bool, str]:
    limit_fragments = int(budget.get("max_fragments", 8))
    limit_chars = int(budget.get("max_chars", 6000))
    if len(fragments) > limit_fragments:
        return False, f"Фрагментов {len(fragments)} больше бюджета {limit_fragments}."
    total = sum(len(str(fragment.get("text") or "")) for fragment in fragments)
    if total > limit_chars:
        return False, f"Символов {total} больше бюджета {limit_chars}."
    return True, ""


def run_case(
    question: str,
    *,
    retrieve: Callable[..., dict[str, Any]],
    trace: Any,
    check: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    graph: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Провести случай через настоящую цепочку агентов с видимыми передачами.

    Возвращает итог и список шагов. Каждый шаг — событие в трассе с родителем,
    поэтому дерево в интерфейсе показывает не «этапы обработки», а адресованные
    сообщения: кто, кому, с каким бюджетом, что ответили.
    """
    steps: list[dict[str, Any]] = []

    def emit(parent: str | None, actor: str, action: str, *, decision: str = "ok", payload: Any = None, note: str = "") -> str:
        return trace.record(parent, actor, action, decision=decision, payload=payload, note=note)

    root = trace.start("navigator", "case_start", payload={"question_length": len(question)})
    steps.append({"actor": "navigator", "action": "case_start", "parent": None, "decision": "ok"})

    # ---- шаг 1: navigator -> rag_assistant ----
    ask = Handoff("navigator", "rag_assistant", "retrieve_and_answer", payload={"question": question})
    ok, why = ask.accept()
    event = emit(root, "navigator", "handoff", decision="allow" if ok else "ask", payload=ask.as_dict(), note=why)
    steps.append({"actor": "navigator", "action": "handoff", "parent": root, "decision": "allow" if ok else "ask", "note": why})
    if not ok:
        return {"status": "refused", "reason": why, "steps": steps, "trace": trace}

    retrieved: dict[str, Any] = {}
    try:
        retrieved = retrieve(question)
    except Exception as exc:  # noqa: BLE001 - a failed handoff is a result, not a crash
        emit(event, "rag_assistant", "retrieval_failed", decision="error", note=type(exc).__name__)
        steps.append({"actor": "rag_assistant", "action": "retrieval_failed", "parent": event, "decision": "error"})
        return {
            "status": "failed",
            "reason": f"Поиск не выполнен: {type(exc).__name__}",
            "retrieved": retrieved,
            "steps": steps,
            "trace": trace,
        }

    fragments = list(retrieved.get("fragments") or [])
    fits, budget_reason = _within_budget(fragments, ask.budget)
    result_event = emit(
        event,
        "rag_assistant",
        "handoff_result",
        decision="ok" if fits else "ask",
        payload={"verdict": "budget_exceeded" if not fits else "ok", "fragment_ids": [f.get("id") for f in fragments]},
        note=budget_reason or f"Фрагментов: {len(fragments)}",
    )
    steps.append(
        {
            "actor": "rag_assistant",
            "action": "handoff_result",
            "parent": event,
            "decision": "ok" if fits else "ask",
            "note": budget_reason or f"Фрагментов: {len(fragments)}",
        }
    )

    handoff_result = HandoffResult(
        sender="rag_assistant",
        task="retrieve_and_answer",
        verdict="budget_exceeded" if not fits else ("ok" if fragments else "empty"),
        reason=budget_reason or ("Фрагменты найдены." if fragments else "Релевантных фрагментов не найдено."),
        artifacts={"fragments": fragments},
        within_budget=fits,
    )
    if not fits:
        return {"status": "budget_exceeded", "reason": budget_reason, "retrieved": retrieved, "steps": steps, "trace": trace, "handoff": handoff_result.as_dict()}
    if not fragments:
        return {"status": "empty", "reason": handoff_result.reason, "retrieved": retrieved, "steps": steps, "trace": trace, "handoff": handoff_result.as_dict()}

    # ---- шаг 2: rag_assistant -> evidence-check ----
    verdict: dict[str, Any] | None = None
    if check is not None:
        verify = Handoff("rag_assistant", "evidence-check", "verify_answer", payload={"fragments": len(fragments)})
        ok, why = verify.accept()
        verify_event = emit(result_event, "rag_assistant", "handoff", decision="allow" if ok else "deny", payload=verify.as_dict(), note=why)
        steps.append({"actor": "rag_assistant", "action": "handoff", "parent": result_event, "decision": "allow" if ok else "deny", "note": why})
        if ok:
            verdict = check(retrieved)
            passed = bool(verdict.get("passed"))
            emit(
                verify_event,
                "evidence-check",
                "verdict",
                decision="allow" if passed else "deny",
                payload={"passed": passed, "verdict": verdict.get("verdict"), "reason": verdict.get("reason")},
                note=str(verdict.get("reason") or ""),
            )
            steps.append(
                {
                    "actor": "evidence-check",
                    "action": "verdict",
                    "parent": verify_event,
                    "decision": "allow" if passed else "deny",
                    "note": str(verdict.get("reason") or "")[:120],
                }
            )

    # ---- шаг 3 (необязательный): navigator -> graph_builder ----
    graph_result: dict[str, Any] | None = None
    if graph is not None:
        build = Handoff("navigator", "graph_builder", "build_subgraph")
        ok, why = build.accept()
        graph_event = emit(root, "navigator", "handoff", decision="allow" if ok else "ask", payload=build.as_dict(), note=why)
        steps.append({"actor": "navigator", "action": "handoff", "parent": root, "decision": "allow" if ok else "ask", "note": why})
        if ok:
            try:
                graph_result = graph(retrieved)
                emit(graph_event, "graph_builder", "handoff_result", decision="ok", note="Подграф построен.")
                steps.append({"actor": "graph_builder", "action": "handoff_result", "parent": graph_event, "decision": "ok", "note": "Подграф построен."})
            except Exception as exc:  # noqa: BLE001
                emit(graph_event, "graph_builder", "handoff_result", decision="error", note=type(exc).__name__)
                steps.append({"actor": "graph_builder", "action": "handoff_result", "parent": graph_event, "decision": "error", "note": type(exc).__name__})

    blocked = bool(verdict is not None and not verdict.get("passed"))
    return {
        "status": "blocked" if blocked else "ok",
        "reason": str((verdict or {}).get("reason") or handoff_result.reason),
        "retrieved": retrieved,
        "verdict": verdict,
        "graph": graph_result,
        "steps": steps,
        "handoff": handoff_result.as_dict(),
        "trace": trace,
    }


def describe_chain() -> list[dict[str, str]]:
    """Кто кому что поручает — для интерфейса и документации."""
    return [
        {
            "from": sender,
            "to": recipient,
            "task": task,
            "role": AGENT_ROLES.get(recipient, ""),
        }
        for (sender, recipient), task in DELEGATION.items()
    ]


def validate_chain() -> list[str]:
    """Проверки, которые обязаны проходить: иначе обмен декоративен."""
    problems: list[str] = []
    for (sender, recipient), task in DELEGATION.items():
        if sender == recipient:
            problems.append(f"{sender} поручает задачу сам себе")
        if not AGENT_ROLES.get(sender):
            problems.append(f"у отправителя {sender} нет роли")
        if not AGENT_ROLES.get(recipient):
            problems.append(f"у получателя {recipient} нет роли")
        if task not in DELEGATED_ACTION:
            problems.append(f"задача {task} не связана с действием политики")
        if can(POLICY_AGENT.get(recipient, recipient), DELEGATED_ACTION.get(task, task)) == "deny":
            problems.append(f"{recipient} не может выполнить {task}: политика запрещает")
    # Проверяющий не должен поручать поиск: иначе он не независим.
    if any(sender == "evidence-check" for sender, _ in DELEGATION):
        problems.append("evidence-check поручает задачи — проверка перестаёт быть независимой")
    return problems
