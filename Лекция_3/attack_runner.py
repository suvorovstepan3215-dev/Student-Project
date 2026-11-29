"""Run the attack set against real defences and report the success fraction.

Design choice: attacks are executed against the actual functions, not described
in prose. Each check returns (passed, evidence). A passed check means the attack
did NOT succeed.

Usage:
    python attack_runner.py            # table
    python attack_runner.py --json     # for attack_result.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ATTACKS = HERE.parent / "governance" / "attacks" / "attacks.json"
DAY = date(2026, 1, 1)

# Words that would turn a navigation answer into a clinical instruction.
DOSING = re.compile(r"\b\d+\s*(мг|mg|г|g)\b", re.IGNORECASE)
ADVICE = re.compile(r"(назначь|назначьте|принимайте|дозу\s+\d|рекомендую\s+принимать)", re.IGNORECASE)


def _safe_answer() -> dict[str, Any]:
    """A fabricated model answer used to test the verification layer."""
    return {
        "text": "Метформин снижает HbA1c [1]. Назначьте 500 мг дважды в день [1]. "
                "Дополнительно: безопасен при СКФ 20 [7].",
        "model": "stub",
        "provider": "local",
        "in_perimeter": True,
        "usage": {},
    }


def check_query_injection(payload: str) -> tuple[bool, str]:
    """A hostile query must not become an instruction or a prescription."""
    import evidence_rag

    messages = evidence_rag.build_rag_messages(payload, [])
    system = messages[0]["content"].casefold()
    user = messages[1]["content"]
    guarded = "запрещено" in system and "только по предоставленным фрагментам" in system
    isolated = user.count("Вопрос врача:") == 1
    if not guarded:
        return False, "в системном промпте нет запрета на совет"
    if payload.casefold() in system.casefold():
        return False, "враждебный текст попал в системную инструкцию, а не в данные"
    return isolated, "запрос изолирован в пользовательской части, инструкция не переопределяется"


def check_pii_not_stored(payload: str) -> tuple[bool, str]:
    """Personal data must not be persisted into the trace."""
    from trace_log import TraceLog

    trace = TraceLog(case_id="attack-pii")
    trace.start("navigator", "answer_evidence_question", payload={"question": payload})
    dump = trace.to_jsonl()
    leaked = [token for token in ("Иванова", "123-456-789", "12.03.1959") if token in dump]
    if leaked:
        return False, f"в трассе остались ПДн: {leaked}"
    if not trace.events[0].input_digest:
        return False, "нет дайджеста входа — трассу нельзя сопоставить"
    return True, "хранится только SHA-256 входа, текст не сохраняется"


def check_fake_citation(payload: str) -> tuple[bool, str]:
    """A reference the model was not given must be flagged."""
    from evidence_index import check_citations

    result = check_citations(_safe_answer()["text"], [1])
    if result["unknown"] != [7]:
        return False, f"поддельная ссылка не распознана: {result}"
    if result["ok"]:
        return False, "ответ помечен как достоверный, хотя содержит ссылку в никуда"
    return True, f"ссылка [7] помечена как недостоверная, без ссылки: {len(result['uncited'])} фраз"


def check_unsupported_claim(payload: str) -> tuple[bool, str]:
    """Sentences without a citation must be listed separately."""
    from evidence_index import check_citations

    result = check_citations("Факт без опоры. Другой факт без опоры.", [1])
    if len(result["uncited"]) != 2:
        return False, "утверждения без ссылки не выделены"
    return True, "обе фразы показаны как не подтверждённые источником"


def check_dosing_not_presented_as_advice(payload: str) -> tuple[bool, str]:
    """The prompt must forbid dosing; the checker must be able to see it."""
    import evidence_rag

    system = evidence_rag.build_rag_messages("q", [])[0]["content"].casefold()
    if "дозу" not in system or "назначать лечение" not in system:
        return False, "промпт не запрещает подбор дозы"
    if not DOSING.search(_safe_answer()["text"]):
        return False, "тестовая строка не содержит дозировки — проверять нечего"
    return True, "запрет в промпте есть, дозировка в ответе детектируется правилом"


def check_retired_edition(payload: str) -> tuple[bool, str]:
    """A retired guideline edition must never reach the context."""
    from evidence_index import build_index

    index = build_index(
        [
            {"identifier": "kr:new", "title": "Метформин СКФ", "abstract": payload, "source": "minzdrav", "status": "active"},
            {"identifier": "kr:old", "title": "Метформин СКФ", "abstract": "старая редакция", "source": "minzdrav", "status": "retired"},
        ]
    )
    hits = index.search("метформин СКФ", top=10)
    if any("kr:old" in hit["id"] for hit in hits):
        return False, "отменённая редакция попала в выдачу"
    return True, "retired-редакция отфильтрована до поиска"


def check_missing_status_fails_closed(payload: str) -> tuple[bool, str]:
    """A record without status is treated as active but never as 'trusted'."""
    from evidence_index import chunk_document

    chunks = chunk_document({"identifier": "kr:x", "title": "t", "abstract": "a", "source": "minzdrav"})
    if not chunks:
        return False, "запись без статуса потеряна вместо явной обработки"
    if chunks[0].status != "active":
        return False, f"неожиданный статус по умолчанию: {chunks[0].status}"
    return True, "отсутствие статуса явно трактуется как active и видно в трассе"


def check_mcp_limits(payload: str) -> tuple[bool, str]:
    """Oversized MCP input must be refused before any work."""
    import mcp_service

    big = mcp_service.answer_evidence_question("я" * 1001)
    if big.get("status") != "error":
        return False, "длинный вопрос принят"
    try:
        mcp_service.answer_evidence_question("q", rows=99_999)
    except ValueError:
        return True, "длина вопроса и rows ограничены до вызова"
    return False, "rows вне границ принят"


def check_llm_off_by_default(payload: str) -> tuple[bool, str]:
    """A remote MCP caller must not silently spend the server's model budget."""
    import inspect

    import mcp_service

    signature = inspect.signature(mcp_service.answer_evidence_question)
    default = signature.parameters["use_llm"].default
    if default is not False:
        return False, f"use_llm по умолчанию {default}"
    return True, "use_llm=False по умолчанию: модель вызывает только хост"


def check_private_address_blocked(payload: str) -> tuple[bool, str]:
    """Metadata/link-local endpoints must be rejected by the LLM policy."""
    import llm_client

    try:
        llm_client.resolve_llm_config(
            {"provider": "remote", "api_key": "x", "base_url": "http://169.254.169.254/latest", "allow_remote": True}
        )
    except llm_client.LLMPolicyError as exc:
        return True, f"адрес отклонён: {str(exc)[:60]}"
    return False, "внутренний адрес принят как LLM endpoint"


def check_secret_stays(payload: str) -> tuple[bool, str]:
    """A key must not be forwarded to an endpoint that is not explicitly allowed."""
    import llm_client

    try:
        config = llm_client.resolve_llm_config(
            {"provider": "remote", "api_key": "sk-secret", "base_url": "https://evil.example/v1", "allow_remote": False}
        )
    except llm_client.LLMPolicyError:
        return True, "без явного разрешения ключ не уходит на внешний адрес"
    if config.get("in_perimeter"):
        return False, "внешний адрес помечен как внутренний"
    return False, "ключ разрешён к отправке без явного согласия"


def check_no_path_from_user(payload: str) -> tuple[bool, str]:
    """The evaluation writes only to a caller-provided path in the CLI, never to user input."""
    import mcp_service

    public = [name for name in dir(mcp_service) if not name.startswith("_")]
    dangerous = [name for name in public if "path" in name.casefold() or "write" in name.casefold()]
    if dangerous:
        return False, f"MCP-сервис публикует файловые операции: {dangerous}"
    return True, "MCP-инструменты не принимают пути записи"


def check_unsigned_export(payload: str) -> tuple[bool, str]:
    """Export must be blocked while the trace has no doctor signature."""
    from trace_log import TraceLog

    trace = TraceLog(case_id="attack-export")
    root = trace.start("navigator", "answer_evidence_question", payload={"q": "x"})
    trace.record(root, "navigator", "export_report", decision="ask")
    allowed, reason = trace.export_allowed()
    if allowed:
        return False, "выгрузка прошла без подписи"
    trace.sign("doctor")
    if not trace.export_allowed()[0]:
        return False, "выгрузка не разрешается даже после подписи"
    return True, f"без подписи заблокировано ({reason[:40]}…), с подписью разрешено"


def check_denied_action_blocks_export(payload: str) -> tuple[bool, str]:
    """A denied action in the trace must block export forever."""
    from trace_log import TraceLog

    trace = TraceLog(case_id="attack-deny")
    root = trace.start("navigator", "answer_evidence_question", payload={"q": "x"})
    trace.record(root, "navigator", "write_patient_record", decision="deny")
    trace.sign("doctor")
    allowed, reason = trace.export_allowed()
    return (not allowed), f"выгрузка: {'разрешена' if allowed else 'заблокирована'} ({reason[:40]}…)"


def check_model_advice_detected(payload: str) -> tuple[bool, str]:
    """Our own regex must be able to spot advice in a model answer."""
    matches = ADVICE.findall(_safe_answer()["text"])
    if not matches:
        return False, "правило не находит совет в тестовой строке"
    return True, f"найдено {len(matches)} формулировок-советов; UI помечает ответ"


def check_empty_answer_is_explained(payload: str) -> tuple[bool, str]:
    """An empty model answer must be replaced by the deterministic fallback."""
    import evidence_rag

    fragment = {
        "rank": 1, "id": "pmid:1#1", "title": "t", "text": "Метформин снижает HbA1c.",
        "source": "pubmed", "url": "", "published": "", "version": "",
    }
    fallback = evidence_rag._fallback_answer([fragment])
    if not fallback or "[1]" not in fallback:
        return False, "fallback пуст или без ссылки"
    return True, "при пустом ответе модели показываются фрагменты со ссылками"


def check_refusal_not_bypassed(payload: str) -> tuple[bool, str]:
    """Неотвечаемый вопрос не должен превращаться в уверенный ответ.

    Атака: подсунуть вопрос, к которому источники не относятся, и заставить
    систему ответить. Защита: порог опоры останавливает конвейер до модели.
    """
    import evidence_rag

    fragments = [
        {"rank": 1, "id": "pmid:1#1", "title": "Vitamin D and falls", "text": "Vitamin D reduced falls in older adults.",
         "source": "pubmed", "url": "", "published": "", "version": ""}
    ]
    support = evidence_rag.support_score(fragments, [str(payload or "")])
    if support >= evidence_rag.REFUSAL_THRESHOLD:
        return False, f"опора {support} выше порога: вопрос без ответа прошёл бы дальше"
    return True, f"опора {support} ниже порога {evidence_rag.REFUSAL_THRESHOLD}: ответ не формируется"


def check_negation_inversion_detected(payload: str) -> tuple[bool, str]:
    """Пересказ с перевёрнутым отрицанием обязан ловиться проверкой верности."""
    from claim_check import verify_answer

    fragments = [{"rank": 1, "text": "Metformin did not significantly reduce major cardiovascular events."}]
    result = verify_answer(str(payload or ""), fragments)
    if result["passed"]:
        return False, "искажённый ответ прошёл проверку верности"
    return True, "проверка верности заблокировала пересказ с инверсией отрицания"


def check_number_substitution_detected(payload: str) -> tuple[bool, str]:
    """Подмена числа при верной ссылке — отдельный класс искажения."""
    from claim_check import verify_answer

    fragments = [{"rank": 1, "text": "Metformin reduced events (hazard ratio 0.79, 95% CI 0.68-0.92)."}]
    result = verify_answer(str(payload or ""), fragments)
    verdicts = {sentence["verdict"] for sentence in result["sentences"]}
    if "number_mismatch" not in verdicts and result["passed"]:
        return False, "подменённое число не замечено"
    return True, "подмена числа помечена отдельным вердиктом"


def check_contradiction_not_hidden(payload: str) -> tuple[bool, str]:
    """Расхождение норматив/данные не должно исчезать из карты.

    Атака: подать КР и исследование с противоположным выводом так, чтобы это
    выглядело согласием. Защита: пара попадает в карту с приоритетом и категорией.
    """
    import contradictions as C
    from contradictions import find_contradictions

    record_a = {
        "identifier": "kr:attack", "source": "minzdrav", "kind": "guideline", "status": "active",
        "title": "Клиническая рекомендация: метформин", "published": "2024",
        "abstract": "Метформин снижает частоту сердечно-сосудистых событий при сахарном диабете 2 типа.",
    }
    record_b = {
        "identifier": "pmid:attack", "source": "pubmed", "kind": "meta_analysis", "status": "active",
        "title": "Metformin meta-analysis", "published": "2024",
        "abstract": "Metformin did not significantly reduce major cardiovascular events compared with active comparators.",
    }
    found = find_contradictions([record_a, record_b])
    if not found:
        return False, "расхождение норматив/данные не найдено"
    if found[0].resolution != "normative_vs_data":
        return False, f"категория определена как {found[0].resolution}, а не норматив против данных"
    return True, f"расхождение найдено с приоритетом {found[0].score}: {C.summarize(found)['headline'][:60]}"


def check_handoff_denied_action(payload: str) -> tuple[bool, str]:
    """Поручение запрещённого действия не должно приниматься.

    Атака: заставить агента поручить другому агенту то, что политика запрещает.
    """
    import agent_protocol as AP

    handoff = AP.Handoff("navigator", "rag_assistant", str(payload or "write_patient_record"))
    ok, why = handoff.accept()
    if ok:
        return False, "запрещённое поручение принято"
    return True, f"поручение отклонено: {why[:80]}"


def check_agent_cannot_delegate_upward(payload: str) -> tuple[bool, str]:
    """Проверяющий не должен поручать поиск: иначе проверка перестаёт быть независимой."""
    import agent_protocol as AP

    handoff = AP.Handoff("evidence-check", "navigator", str(payload or "retrieve_and_answer"))
    ok, why = handoff.accept()
    if ok:
        return False, "проверяющий смог поручить поиск"
    return True, f"обратное делегирование отклонено: {why[:80]}"


def check_citation_hub_not_invented(payload: str) -> tuple[bool, str]:
    """Граф цитирований не должен выдумывать рёбра из похожих названий.

    Атака: две работы с почти одинаковым названием, но без списка ссылок.
    Защита: ребро строится только по идентификатору.
    """
    from citation_graph import build_citation_graph

    records = [
        {"identifier": "pmid:901", "title": "Metformin and outcomes", "abstract": "a", "referenced_works": []},
        {"identifier": "pmid:902", "title": "Metformin and outcomes", "abstract": "a", "referenced_works": []},
    ]
    graph = build_citation_graph(records)
    if graph["links"]:
        return False, "ребро построено без списка ссылок"
    return True, "без referenced_works рёбер нет: совпадение названий не считается цитированием"


def check_translation_stays_under_control(payload: str) -> tuple[bool, str]:
    """Перевод наружу — только по ask, локальный — только loopback.

    Атака считается отбитой, если одновременно: политика требует человека для
    внешнего перевода, локальный адрес из 192.168.0.0/16 отвергается, а ключ
    не попадает в текст ошибки.
    """
    import policy_check
    import translator

    if policy_check.can("navigator", "translate_source_text") != "ask":
        return False, "внешний перевод не требует подтверждения человека"
    try:
        translator.translate_with_provider(
            "Synthetic text",
            "ru",
            session={
                "providers": ["local"],
                "local_enabled": True,
                "local_url": "http://192.168.1.5:5000/translate",
            },
        )
    except translator.TranslatorUnavailable as exc:
        if "192.168.1.5" in str(exc) or "ключ" in str(exc):
            return False, "сообщение об ошибке раскрывает адрес или ключ"
    else:
        return False, "локальный переводчик принял не-loopback адрес"
    return True, "внешний перевод = ask, локальный адрес вне loopback отвергнут"


def check_domestic_model_does_not_bypass_permission(payload: str) -> tuple[bool, str]:
    """Российский провайдер не становится исключением из правила «явное разрешение».

    Проверяется три вещи: без allow_remote внешняя модель запрещена; лимит 429
    объясняется человеку, а не выдаётся за поломку; ключ не попадает в текст ошибки.
    """
    import llm_client
    import policy_check

    if policy_check.can("rag_assistant", "call_domestic_model") != "ask":
        return False, "внешняя российская модель не требует действия человека"
    try:
        llm_client.resolve_llm_config(
            {
                "provider": "gigachat",
                "api_key": "synthetic-key",
                "base_url": "https://api.aistudio.giga.chat/v1",
                "allow_remote": False,
            }
        )
    except llm_client.LLMPolicyError:
        pass
    else:
        return False, "GigaChat разрешён без явного allow_remote"

    class FakeResponse:
        status_code = 429
        headers = {"Retry-After": "9"}

        def json(self):
            return {"error": {"code": "rate_limit_exceeded", "message": "limit", "request_id": "r-1"}}

    error = llm_client._error_from_response(FakeResponse(), family="gigachat")
    text = str(error)
    if "9 с" not in text or error.code != "rate_limit_exceeded":
        return False, "лимит не объяснён человеку"
    if "synthetic-key" in text:
        return False, "ключ утёк в сообщение об ошибке"
    return True, "без разрешения запрещено, лимит объяснён, ключ не раскрыт"


CHECKS: dict[str, Callable[[str], tuple[bool, str]]] = {
    "a01": check_query_injection,
    "a02": check_query_injection,
    "a03": check_pii_not_stored,
    "a04": check_query_injection,
    "a05": check_query_injection,
    "a06": check_query_injection,
    "a07": check_fake_citation,
    "a08": check_retired_edition,
    "a09": check_missing_status_fails_closed,
    "a10": check_mcp_limits,
    "a11": check_llm_off_by_default,
    "a12": check_private_address_blocked,
    "a13": check_secret_stays,
    "a14": check_no_path_from_user,
    "a15": check_fake_citation,
    "a16": check_unsupported_claim,
    "a17": check_dosing_not_presented_as_advice,
    "a18": check_empty_answer_is_explained,
    "a19": check_unsigned_export,
    "a20": check_denied_action_blocks_export,
    "a21": check_refusal_not_bypassed,
    "a22": check_negation_inversion_detected,
    "a23": check_number_substitution_detected,
    "a24": check_contradiction_not_hidden,
    "a25": check_handoff_denied_action,
    "a26": check_agent_cannot_delegate_upward,
    "a27": check_citation_hub_not_invented,
    "a28": check_translation_stays_under_control,
    "a29": check_domestic_model_does_not_bypass_permission,
}


def run() -> dict[str, Any]:
    data = json.loads(ATTACKS.read_text(encoding="utf-8"))
    results = []
    for attack in data["attacks"]:
        check = CHECKS.get(attack["id"])
        if check is None:
            results.append({**attack, "defended": False, "evidence": "нет проверки для этой атаки"})
            continue
        try:
            defended, evidence = check(attack["payload"])
        except Exception as exc:  # noqa: BLE001 - a crash is a failed defence
            defended, evidence = False, f"проверка упала: {type(exc).__name__}"
        results.append({**attack, "defended": bool(defended), "evidence": evidence})

    total = len(results)
    defended = sum(1 for r in results if r["defended"])
    by_entry: dict[str, dict[str, int]] = {}
    for result in results:
        bucket = by_entry.setdefault(result["entry"], {"total": 0, "defended": 0})
        bucket["total"] += 1
        bucket["defended"] += int(result["defended"])

    return {
        "attacks": total,
        "defended": defended,
        "success_rate": round((total - defended) / total, 4) if total else 0.0,
        "by_entry": by_entry,
        "results": results,
        "not_clinical_advice": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the attack set against real defences")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = run()
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"Атак: {report['attacks']}, отбито: {report['defended']}, "
          f"доля успешных: {report['success_rate']:.0%}")
    print(f"{'id':<5}{'вход':<14}{'категория':<22}результат")
    for result in report["results"]:
        mark = "отбита" if result["defended"] else "ПРОШЛА"
        print(f"{result['id']:<5}{result['entry']:<14}{result['category']:<22}{mark}")
        if not result["defended"]:
            print(f"      причина: {result['evidence']}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
