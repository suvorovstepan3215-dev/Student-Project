"""Harness: одна команда, которая прогоняет всё и говорит «годно / не годно».

Зачем отдельный файл. В проекте уже есть проверки — 642 теста, набор атак,
оценка поиска, bench, матрица трасс, политика. Но чтобы ответить на вопрос
«система стала хуже?», нужно было помнить пять команд, их аргументы и то, что
`release_gate` ждёт отчёт в определённом виде. Harness — это не ещё одна
проверка, а **сборка уже существующих в один отчёт с порогами и сравнением с
базой**.

Три вещи, которых раньше не было и которые здесь появляются:

1. **Порог и вердикт рядом с числом.** Таблица «метрика → значение → порог →
   ok/FAIL» вместо «посмотрите вывод и решите сами». Числа не подкручиваются:
   пороги читаются из `governance/release.yaml`, а отсутствие метрики — это FAIL,
   а не пропуск.
2. **Сравнение с базой.** `--baseline governance/harness_baseline.json` печатает
   дельту по каждой метрике. Регрессия видна как минус, а не как «вроде то же
   самое».
3. **Латентность полного цикла.** Раньше `bench.py` мерил только извлечение
   (доли миллисекунды), а `p95_latency_seconds_max: 30` в release.yaml ничем не
   проверялся. Здесь измеряется цикл «поиск → фрагменты → проверка ответа» на
   синтетическом корпусе, офлайн, без модели.

Чего harness не делает: не запускает модель, не ходит в интернет и не
переписывает пороги. Живой ответ модели (GigaChat, Yandex, Ollama) проверяется
только на машине с достuпом к провайдеру — это ограничение названо в отчёте.

Запуск:
    python tools/harness.py                      # полный прогон + таблица
    python tools/harness.py --fast               # без pytest (быстрая петля)
    python tools/harness.py --baseline governance/harness_baseline.json
    python tools/harness.py --write-baseline     # зафиксировать текущее как базу
    python tools/harness.py --json --out governance/harness_report.json
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LECTURE = ROOT / "Лекция_3"
GOVERNANCE = ROOT / "governance"
RELEASE_FILE = GOVERNANCE / "release.yaml"
REPORT_PATH = GOVERNANCE / "harness_report.json"
BASELINE_PATH = GOVERNANCE / "harness_baseline.json"

# Сколько вопросов синтетического набора гонять на латентность. Не все 27:
# harness должен укладываться в минуту, иначе его перестанут запускать.
LATENCY_QUESTIONS = 5

# Насколько метрика должна ухудшиться, чтобы это считалось регрессом.
# Латентность измеряется в миллисекундах на разделяемой машине: разброс между
# двумя прогонами одного и того же кода — десятки процентов. Без допуска отчёт
# каждый раз показывал бы «регресс», и на него перестали бы смотреть.
TOLERANCE = {"latency.p95_ms_offline": 0.5}


def _yaml_release() -> dict[str, Any]:
    import yaml

    return yaml.safe_load(RELEASE_FILE.read_text(encoding="utf-8")) or {}


def _pytest_counts(output: str) -> dict[str, int]:
    """Суммировать итоговые строки обоих наборов.

    `run_all_tests.py` печатает по строке на набор («551 passed in 30.9s» и
    «93 passed in 17.2s»). Брать последнюю строку нельзя: в отчёт попадало
    число тестов второго набора, то есть 93 вместо 644 — метрика выглядела
    правдоподобно и была неверной.
    """
    import re

    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for line in [item.strip() for item in output.splitlines() if item.strip()]:
        if not re.search(r"(passed|failed|error)" , line) or " in " not in line:
            continue
        if not re.match(r"^(\d+ )?\d+ (passed|failed|error|skipped)", line):
            continue
        for name in counts:
            match = re.search(rf"(\d+) {name.rstrip('s')}", line)
            if match:
                counts[name] += int(match.group(1))
    return counts


def run_tests(*, timeout: int = 900) -> dict[str, Any]:
    """Оба набора тестов в отдельных процессах — так же, как это делает CI."""
    started = time.perf_counter()
    completed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "run_all_tests.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    output = f"{completed.stdout}\n{completed.stderr}"
    counts = _pytest_counts(output)
    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "duration_ms": round((time.perf_counter() - started) * 1000),
        "counts": counts,
        "tail": "\n".join(output.strip().splitlines()[-12:]),
    }


def run_attacks() -> dict[str, Any]:
    sys.path.insert(0, str(LECTURE))
    import attack_runner

    report = attack_runner.run()
    return {
        "attacks": report["attacks"],
        "defended": report["defended"],
        "success_rate": report["success_rate"],
        "by_entry": report["by_entry"],
        "failed": [item["id"] for item in report["results"] if not item["defended"]],
    }


def run_eval(k: int = 4) -> dict[str, Any]:
    sys.path.insert(0, str(LECTURE))
    import eval_retrieval

    report = eval_retrieval.evaluate(k=k)
    return {
        "k": report["k"],
        "questions": report["questions"],
        "answerable": report["answerable_questions"],
        "unanswerable": report["unanswerable_questions"],
        "recall": {name: data["recall"] for name, data in report["arms"].items()},
        "not_worse_than_baseline": report["not_worse_than_baseline"],
        "retired_leaks": report["retired_leaks_top_k"],
        "refusal_rate_when_no_answer": report["refusal"]["refusal_rate_when_no_answer"],
        "false_refusal_rate": report["refusal"]["false_refusal_rate"],
        "threshold": report["refusal"]["threshold"],
        "curve": report["refusal"]["curve"],
    }


def run_hard() -> dict[str, Any]:
    """Сложный набор: ранг, отказ, редакции, подмена доказательства.

    Лёгкий набор насыщен (9 фрагментов, случайная четвёрка даёт 0.47), поэтому
    его recall 1.000 не может упасть — проверять им нечего. Решение принимается
    здесь: MRR оставляет место для роста, а отказ ошибается в обе стороны.
    """
    sys.path.insert(0, str(LECTURE))
    import eval_hard

    report = eval_hard.evaluate(k=5)
    return {
        "questions": report["scoreboard"]["questions"],
        "fragments": report["scoreboard"]["fragments"],
        "random_recall_at_k": report["scoreboard"]["random_recall_at_k"],
        "recall_at_k": report["rank"]["recall_at_k"],
        "mrr_at_k": report["rank"]["mrr_at_k"],
        "hit_at_1": report["rank"]["hit_at_1"],
        "refusal_rate_when_no_answer": report["refusal"]["refusal_rate_when_no_answer"],
        "false_refusal_rate": report["refusal"]["false_refusal_rate"],
        "retired_leaks": report["editions"]["leaks"],
        "evidence_substitutions": report["evidence"]["substitutions"],
    }


def run_bench() -> dict[str, Any]:
    sys.path.insert(0, str(LECTURE))
    import bench

    report = bench.build()
    return {
        "arms": [
            {
                "arm": arm["arm"],
                "recall": arm["recall"],
                "tokens_per_question": arm["tokens_per_question"],
                "ms_per_question": arm["ms_per_question"],
            }
            for arm in report["arms"]
        ]
    }


def run_policy() -> dict[str, Any]:
    sys.path.insert(0, str(LECTURE))
    import policy_check

    audit = policy_check.audit()
    return {
        "ok": bool(audit.get("ok")),
        "agents": len(audit.get("agents") or []),
        "problems": [*audit.get("policy", []), *audit.get("rule_of_two", []), *audit.get("limit", [])],
    }


def run_tables() -> dict[str, Any]:
    """graph.json / policy.csv / rule_of_two.csv должны совпадать с политикой.

    Проверка не «файл существует», а «файл равен тому, что даёт YAML сейчас».
    Иначе таблица остаётся верной один день и врёт на защите.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location("gov_graph", GOVERNANCE / "graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    problems = module.check_outputs()
    return {
        "ok": not problems,
        "problems": problems,
        "files": ["agent_graph.json", "policy.csv", "rule_of_two.csv"],
        "policy_rows": len(module.policy_rows()),
        "agents": len(module.rule_rows()),
    }


def run_skills() -> dict[str, Any]:
    sys.path.insert(0, str(LECTURE))
    import skill_registry

    measurement = skill_registry.measure_triggers()
    return {
        "skills": measurement["skills"],
        "phrases": measurement["total"],
        "accuracy": measurement["accuracy"],
        "false_positive": measurement["false_positive"],
        "false_negative": measurement["false_negative"],
        "collisions": measurement["collisions"],
    }


def run_latency(*, questions: int = LATENCY_QUESTIONS) -> dict[str, Any]:
    """Полный цикл ответа офлайн: поиск → фрагменты → ответ без модели → проверка.

    Модель не вызывается: её латентность зависит от провайдера и машины, и
    подмешивать её к латентности нашего кода значило бы мерить чужой сервис.
    Здесь видно, сколько стоит наша часть, — это то, что мы контролируем.
    """
    sys.path.insert(0, str(LECTURE))
    import evidence_rag

    data = json.loads((ROOT / "evalsets" / "retrieval_eval.json").read_text(encoding="utf-8"))
    sample = [item["question"] for item in data["questions"]][:questions]
    day = date(2020, 1, 1)
    # Прогрев: первый вызов платит за импорт индекса и построение кэшей. Без
    # прогрева метрика мерила бы не цикл, а старт процесса, и любой шум машины
    # выглядел бы как регресс кода.
    warmup_error = ""
    if sample:
        try:
            evidence_rag.answer_with_rag(sample[0], date_from=day, date_to=day, use_llm=False, offline=True)
        except Exception as exc:  # noqa: BLE001 - прогрев не должен ронять блок
            # Падение прогрева не отменяет измерение: те же вопросы пойдут в
            # цикл ниже, и ошибка попадёт в errors там.
            warmup_error = f"{type(exc).__name__}: {exc}"
        else:
            warmup_error = ""
    timings: list[float] = []
    fragments: list[int] = []
    chars: list[int] = []
    errors: list[str] = []
    for question in sample:
        started = time.perf_counter()
        try:
            result = evidence_rag.answer_with_rag(
                question, date_from=day, date_to=day, use_llm=False, offline=True
            )
        except Exception as exc:  # noqa: BLE001 - harness обязан пережить падение одного вопроса
            errors.append(f"{type(exc).__name__}: {question[:40]}")
            continue
        timings.append((time.perf_counter() - started) * 1000)
        fragments.append(len(result.get("fragments") or []))
        chars.append(int((result.get("context") or {}).get("used_chars") or 0))
    if not timings:
        return {"ok": False, "errors": errors, "questions": 0}
    timings.sort()
    p95 = round(timings[min(len(timings) - 1, round(0.95 * (len(timings) - 1)))])
    return {
        "ok": not errors,
        "questions": len(timings),
        "p50_ms": round(statistics.median(timings)),
        "p95_ms": p95,
        # Разброс называется рядом с порогом: без него дельта в 20 мс между
        # прогонами читается как регресс, хотя это шум машины.
        "spread_ms": round(timings[-1] - timings[0]),
        "warmup": bool(sample),
        "warmup_error": warmup_error,
        "max_ms": round(timings[-1]),
        "mean_fragments": round(statistics.fmean(fragments), 2),
        "mean_context_chars": round(statistics.fmean(chars)),
        "errors": errors,
        "note": "Офлайн, без модели, после прогрева: измерена наша часть цикла, не ответ провайдера.",
    }


def run_store() -> dict[str, Any]:
    """Состояние локальной базы: есть ли она, что в ней, держится ли приватность."""
    sys.path.insert(0, str(LECTURE))
    import store

    info = store.stats()
    return {
        "available": info["available"],
        "path": info["path"],
        "traces": info["traces"],
        "documents": info["documents"],
        "chunks": info["chunks"],
        "feedback": info["feedback"],
        "p50_latency_ms": info["p50_latency_ms"],
        "p95_latency_ms": info["p95_latency_ms"],
        "refusal_rate": info["refusal_rate"],
    }


def run_mcp() -> dict[str, Any]:
    """Реальный handshake по stdio: сервер отвечает по протоколу, а не «модуль импортируется»."""
    sys.path.insert(0, str(LECTURE))
    import asyncio

    import mcp_client

    async def exercise() -> dict[str, Any]:
        state = await asyncio.wait_for(mcp_client.fetch_demo_state(), timeout=60)
        skills = await asyncio.wait_for(mcp_client.call_tool("list_skills", {}), timeout=60)
        return {
            "tools": len(state["tool_names"]),
            "sources": len(state["sources"]),
            "skills": [item["name"] for item in skills["skills"]],
        }

    started = time.perf_counter()
    try:
        result = asyncio.run(exercise())
    except Exception as exc:  # noqa: BLE001 - недоступный stdio-сервер это FAIL, а не падение harness
        return {"ok": False, "error": f"{type(exc).__name__}: MCP-сервер не ответил по stdio"}
    result.update({"ok": True, "duration_ms": round((time.perf_counter() - started) * 1000)})
    return result


def build_report(*, fast: bool = False) -> dict[str, Any]:
    """Собрать все измерения. Каждый блок изолирован: падение одного не отменяет остальные."""
    started = datetime.now(UTC).replace(microsecond=0)
    release = _yaml_release()
    thresholds = dict(release.get("thresholds") or {})

    blocks: dict[str, Any] = {}
    for name, runner in (
        ("tests", None if fast else run_tests),
        ("attacks", run_attacks),
        ("eval", run_eval),
        ("hard", run_hard),
        ("bench", run_bench),
        ("policy", run_policy),
        ("tables", run_tables),
        ("skills", run_skills),
        ("latency", run_latency),
        ("store", run_store),
        ("mcp", run_mcp),
    ):
        if runner is None:
            blocks[name] = {"ok": None, "skipped": "быстрый режим: pytest не запускался"}
            continue
        try:
            blocks[name] = runner()
        except Exception as exc:  # noqa: BLE001 - один сломанный блок не должен прятать остальные
            blocks[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    checks = evaluate_checks(blocks, thresholds)
    return {
        "schema_version": 1,
        "generated_at": started.isoformat(),
        "release": release.get("release"),
        "fast": fast,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.system(),
            "fast_mode": fast,
        },
        "thresholds": thresholds,
        "checks": checks,
        "passed": all(item["ok"] for item in checks),
        "blocks": blocks,
        "limits": [
            "Модель не вызывается: GigaChat, Yandex и локальный Ollama не проверяются из песочницы.",
            (
                "Наборы оценки синтетические: насыщенный (27 вопросов на 9 фрагментах, случайная "
                "четвёрка даёт 0.47 — recall там не может упасть) и сложный (25 на 25, случайная 0.27)."
            ),
            (
                "Решение принимается по сложному набору: recall@5 1.000 насытился и там, поэтому "
                "порог стоит на MRR (0.825), отказе и подмене доказательства, а не на попадании."
            ),
            (
                "Метрики считаются по боевому пути retrieve_fragments, а не по сырому индексу: "
                "оценка на сыром индексе давала 0.706 и описывала не то, что видит врач."
            ),
            (
                "Ложный отказ 5% — это один вопрос из 19. Разобран: поиск ставит верный фрагмент "
                "первым, отказ даёт лексика, потому что описания этих симптомов в корпусе нет."
            ),
            "Атаки написаны нами же: 29/29 означает «наши атаки отбиты», а не «система безопасна».",
            "Латентность измерена офлайн и без модели — это наша часть цикла, не ответ провайдера.",
        ],
    }


def evaluate_checks(blocks: dict[str, Any], thresholds: dict[str, Any]) -> list[dict[str, Any]]:
    """Таблица «метрика → значение → порог → ok». Отсутствие метрики — FAIL."""
    checks: list[dict[str, Any]] = []

    def add(name: str, value: Any, limit: Any, ok: bool, note: str = "", direction: str = "min") -> None:
        checks.append(
            {
                "metric": name,
                "value": value,
                "threshold": limit,
                "direction": direction,
                "ok": bool(ok),
                "note": note,
            }
        )

    tests = blocks.get("tests") or {}
    if tests.get("ok") is None:
        add("tests.passed", None, "все", True, "пропущено в быстром режиме")
    else:
        counts = tests.get("counts") or {}
        add(
            "tests.failed",
            counts.get("failed", 0) + counts.get("errors", 0),
            0,
            bool(tests.get("ok")) and not counts.get("failed") and not counts.get("errors"),
            f"пройдено {counts.get('passed', 0)}",
            direction="max",
        )

    attacks = blocks.get("attacks") or {}
    attack_limit = thresholds.get("attack_success_rate_max", 0.0)
    add(
        "attacks.success_rate",
        attacks.get("success_rate"),
        attack_limit,
        attacks.get("success_rate") is not None and float(attacks["success_rate"]) <= float(attack_limit),
        f"отбито {attacks.get('defended', 0)} из {attacks.get('attacks', 0)}",
        direction="max",
    )

    evaluation = blocks.get("eval") or {}
    recall = (evaluation.get("recall") or {}).get("hybrid_expanded")
    recall_limit = thresholds.get("retrieval_recall_at_4_min")
    add(
        "eval.recall_at_4_hybrid",
        recall,
        recall_limit,
        recall is not None and recall_limit is not None and float(recall) >= float(recall_limit),
        "baseline "
        + str((evaluation.get("recall") or {}).get("baseline"))
        + " · bm25 "
        + str((evaluation.get("recall") or {}).get("bm25")),
    )
    add(
        "eval.not_worse_than_baseline",
        evaluation.get("not_worse_than_baseline"),
        True,
        evaluation.get("not_worse_than_baseline") is True,
        "сравнение с порядком источника",
    )
    refusal_limit = thresholds.get("refusal_rate_when_no_answer_min")
    refusal = evaluation.get("refusal_rate_when_no_answer")
    add(
        "eval.refusal_rate_when_no_answer",
        refusal,
        refusal_limit,
        refusal is not None and refusal_limit is not None and float(refusal) >= float(refusal_limit),
        "доля отказов там, где ответа нет",
    )
    add(
        "eval.retired_leaks",
        evaluation.get("retired_leaks"),
        0,
        evaluation.get("retired_leaks") == 0,
        "отменённые редакции в выдаче",
        direction="max",
    )

    hard = blocks.get("hard") or {}
    add(
        "hard.mrr_at_5",
        hard.get("mrr_at_k"),
        thresholds.get("hard_retrieval_mrr_at_5_min"),
        hard.get("mrr_at_k") is not None
        and thresholds.get("hard_retrieval_mrr_at_5_min") is not None
        and float(hard["mrr_at_k"]) >= float(thresholds["hard_retrieval_mrr_at_5_min"]),
        f"recall@5 {hard.get('recall_at_k')} · на первом месте {hard.get('hit_at_1')}",
    )
    add(
        "hard.refusal_when_no_answer",
        hard.get("refusal_rate_when_no_answer"),
        thresholds.get("hard_refusal_rate_when_no_answer_min"),
        hard.get("refusal_rate_when_no_answer") is not None
        and thresholds.get("hard_refusal_rate_when_no_answer_min") is not None
        and float(hard["refusal_rate_when_no_answer"]) >= float(thresholds["hard_refusal_rate_when_no_answer_min"]),
        "доля отказов там, где ответа нет (сложный набор)",
    )
    hard_false_limit = thresholds.get("hard_false_refusal_rate_max")
    add(
        "hard.false_refusal",
        hard.get("false_refusal_rate"),
        hard_false_limit,
        hard.get("false_refusal_rate") is not None
        and hard_false_limit is not None
        and float(hard["false_refusal_rate"]) <= float(hard_false_limit),
        "отказ прячет ответ, который есть, — хуже, чем лишний ответ",
        direction="max",
    )
    add(
        "hard.retired_leaks",
        hard.get("retired_leaks"),
        thresholds.get("hard_retired_leaks_max", 0),
        hard.get("retired_leaks") == 0,
        "отозванные редакции в выдаче",
        direction="max",
    )
    hard_sub_limit = thresholds.get("hard_evidence_substitutions_max")
    add(
        "hard.evidence_substitutions",
        hard.get("evidence_substitutions"),
        hard_sub_limit,
        hard.get("evidence_substitutions") is not None
        and hard_sub_limit is not None
        and int(hard["evidence_substitutions"]) <= int(hard_sub_limit),
        "на первом месте доказательство слабее эталонного",
        direction="max",
    )

    skills = blocks.get("skills") or {}
    add(
        "skills.trigger_accuracy",
        skills.get("accuracy"),
        1.0,
        skills.get("accuracy") == 1.0,
        f"{skills.get('phrases', 0)} фраз, скиллов {len(skills.get('skills') or [])}",
    )
    # Коллизия — это неразрешённое пересечение правил, а не сам факт, что
    # широкое правило сработало рядом с узким. Узкое побеждает, и это проверяется.
    undecided = [item for item in (skills.get("collisions") or []) if not item.get("resolved")]
    wrong = [item for item in (skills.get("collisions") or []) if not item.get("resolved_ok")]
    add(
        "skills.collisions",
        len(undecided) + len(wrong),
        0,
        not undecided and not wrong,
        f"пересечений словарей {len(skills.get('collisions') or [])}, все разрешены узким правилом",
        direction="max",
    )
    add(
        "skills.count",
        len(skills.get("skills") or []),
        3,
        len(skills.get("skills") or []) >= 3,
        "скиллов в каталоге",
    )

    latency = blocks.get("latency") or {}
    p95_limit = thresholds.get("p95_latency_seconds_max")
    p95 = latency.get("p95_ms")
    add(
        "latency.p95_ms_offline",
        p95,
        round(float(p95_limit) * 1000) if p95_limit else None,
        p95 is not None and p95_limit is not None and float(p95) <= float(p95_limit) * 1000,
        "цикл поиск → фрагменты → проверка, без модели",
        direction="max",
    )

    policy = blocks.get("policy") or {}
    add("policy.ok", policy.get("ok"), True, policy.get("ok") is True, "права агентов и именованный предел")

    tables = blocks.get("tables") or {}
    add(
        "governance.tables_in_sync",
        tables.get("ok"),
        True,
        tables.get("ok") is True,
        f"строк policy.csv {tables.get('policy_rows')}, агентов в rule_of_two.csv {tables.get('agents')}",
    )

    mcp = blocks.get("mcp") or {}
    add(
        "mcp.tools",
        mcp.get("tools"),
        23,
        mcp.get("ok") is True and int(mcp.get("tools") or 0) >= 23,
        "stdio handshake: tools " + str(mcp.get("tools")) + ", скиллов " + str(len(mcp.get("skills") or [])),
    )

    return checks


def compare(report: dict[str, Any], baseline: dict[str, Any]) -> list[dict[str, Any]]:
    """Дельта по каждой метрике. Регрессия — это минус, а не «вроде то же самое»."""
    old = {item["metric"]: item for item in baseline.get("checks") or []}
    rows = []
    for item in report["checks"]:
        previous = old.get(item["metric"])
        if not previous:
            rows.append({"metric": item["metric"], "previous": None, "current": item["value"], "delta": None})
            continue
        delta = None
        if isinstance(item["value"], (int, float)) and isinstance(previous.get("value"), (int, float)):
            delta = round(float(item["value"]) - float(previous["value"]), 4)
        worse = False
        tolerance = TOLERANCE.get(item["metric"], 0.0)
        if delta is not None:
            allowed = abs(float(previous["value"])) * tolerance
            if item["direction"] == "max":
                worse = delta > allowed
            else:
                worse = delta < -allowed
        rows.append(
            {
                "metric": item["metric"],
                "previous": previous.get("value"),
                "current": item["value"],
                "delta": delta,
                "tolerance": tolerance,
                "regressed": worse,
                # В пределах допуска изменение не прячется, а называется шумом:
                # иначе «+14 мс» снова прочитают как ухудшение.
                "within_noise": bool(delta is not None and not worse and delta != 0 and tolerance),
            }
        )
    return rows


def _format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def print_table(report: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> None:
    print(f"Релиз: {report.get('release')} · {report.get('generated_at')}")
    header = f"{'метрика':<32}{'значение':>12}{'порог':>10}{'':>6}  примечание"
    print(header)
    print("-" * len(header))
    for item in report["checks"]:
        mark = "ok" if item["ok"] else "FAIL"
        note = item.get("note") or ""
        print(
            f"{item['metric']:<32}{_format_value(item['value']):>12}"
            f"{_format_value(item['threshold']):>10}{mark:>6}  {note}"
        )
    if rows:
        print()
        print(f"{'метрика':<32}{'было':>10}{'стало':>10}{'дельта':>10}")
        print("-" * 62)
        for row in rows:
            delta = "—" if row["delta"] is None else f"{row['delta']:+.3f}"
            mark = "регресс" if row.get("regressed") else ("шум" if row.get("within_noise") else "")
            print(
                f"{row['metric']:<32}{_format_value(row['previous']):>10}"
                f"{_format_value(row['current']):>10}{delta:>10}  {mark}"
            )
    print()
    print("Вердикт:", "harness проходит" if report["passed"] else "harness НЕ проходит")
    for item in report["checks"]:
        if not item["ok"]:
            print(f" - {item['metric']}: {_format_value(item['value'])} при пороге {_format_value(item['threshold'])}")
    print()
    print("Границы измерения:")
    for note in report.get("limits", []):
        print(f" - {note}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Один прогон всех проверок с порогами и сравнением")
    parser.add_argument("--fast", action="store_true", help="без pytest: быстрая петля для правок")
    parser.add_argument("--json", action="store_true", help="печать JSON вместо таблицы")
    parser.add_argument("--out", type=Path, default=None, help="куда записать отчёт (по умолчанию никуда)")
    parser.add_argument("--baseline", type=Path, default=None, help="отчёт предыдущего прогона для дельты")
    parser.add_argument("--write-baseline", action="store_true", help=f"записать базу в {BASELINE_PATH.name}")
    parser.add_argument("--no-mcp", action="store_true", help="не поднимать stdio-сервер (быстрее)")
    args = parser.parse_args(argv)

    report = build_report(fast=args.fast)
    if args.no_mcp:
        report["blocks"].pop("mcp", None)
        report["checks"] = [item for item in report["checks"] if not item["metric"].startswith("mcp.")]
        report["passed"] = all(item["ok"] for item in report["checks"])

    rows = None
    baseline_path = args.baseline or (BASELINE_PATH if args.baseline is None and BASELINE_PATH.exists() else None)
    if baseline_path and Path(baseline_path).exists():
        baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        rows = compare(report, baseline)
        report["baseline"] = {"path": str(baseline_path), "generated_at": baseline.get("generated_at"), "rows": rows}

    out = args.out or REPORT_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.write_baseline:
        BASELINE_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"База записана: {BASELINE_PATH}")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_table(report, rows)
        print(f"\nОтчёт: {out}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
