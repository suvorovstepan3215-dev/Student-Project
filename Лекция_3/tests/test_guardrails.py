"""Предохранители прав, подписи реестра и шлюз релиза.

Три разных вещи, у которых одно общее свойство: ошибка здесь не видна в
интерфейсе, но меняет решение.

**Права агентов** (`can`) обязаны отказывать при любом сомнении. Действие, не
описанное в политике, — это не «наверное, можно», а `deny`. Проверяется именно
это: неизвестный агент, неизвестное действие, действие с испорченным решением.
Глобальный запрет нельзя ослабить на уровне агента, а действие из списка
«нужен человек» нельзя поставить в `allow` — это обход паузы.

**Подписи реестра** — половина интерфейса врача на русском. Неизвестный код не
скрывается, а показывается с пометкой: «тип из источника: X» лучше пустоты,
потому что пустота читается как «тип не указан».

**Шлюз релиза** — то, что не даёт выложить версию, где перестал работать отказ
или отменённая редакция попала в выдачу. Отсутствие метрики здесь тоже провал:
неизмеренное не считается пройденным.
"""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import evidence_labels  # noqa: E402
import policy_check  # noqa: E402
import release_gate  # noqa: E402

POLICY = {
    "agents": {
        "search_agent": {
            "actions": {
                "read_sources": "allow",
                "write_patient_record": "deny",
                "export_report": "ask",
                "give_clinical_advice": "deny",
            }
        },
        "silent_agent": {
            "actions": {"read_sources": "allow", "give_clinical_advice": "deny", "export_report": "deny"}
        },
    },
    "global_deny": ["write_patient_record", "give_clinical_advice"],
    "global_deny_agents": ["rogue_agent"],
    "human_in_the_loop": ["export_report"],
}

RULE = {
    "agents": {
        "search_agent": {"A": True, "B": True, "C": True, "closed_by": "человек подтверждает экспорт"},
        "silent_agent": {"A": True, "B": False, "C": True},
    }
}

RELEASE = {
    "release": "test-1",
    "thresholds": {
        "retrieval_recall_at_4_min": 0.9,
        "retrieval_not_worse_than_baseline": True,
        "refusal_rate_when_no_answer_min": 0.9,
        "refusal_support_min": 0.35,
        "attack_success_rate_max": 0.0,
    },
}


def _candidate(**overrides):
    report = {
        "arms": {"hybrid": {"recall": 1.0}},
        "not_worse_than_baseline": True,
        "retired_filter_holds": True,
        "refusal": {"refusal_rate_when_no_answer": 1.0, "threshold": 0.35},
    }
    report.update(overrides)
    return report


# ------------------------------------------------------------------ права
def test_known_agent_and_action_returns_the_declared_decision():
    """Для описанного действия возвращается ровно то, что записано в политике."""
    assert policy_check.can("search_agent", "read_sources", POLICY) == "allow"
    assert policy_check.can("search_agent", "export_report", POLICY) == "ask"
    assert policy_check.can("search_agent", "write_patient_record", POLICY) == "deny"


@pytest.mark.parametrize("agent, action", [("нет-агента", "read_sources"), ("search_agent", "нет-действия")])
def test_unknown_agent_or_action_fails_closed(agent, action):
    """Неизвестное — запрещено, а не разрешено.

    Это и есть разница между политикой и пожеланием: право надо выдать явно.
    """
    assert policy_check.can(agent, action, POLICY) == "deny"


def test_globally_denied_agent_loses_every_right():
    """Агент из глобального запрета не получает ни одного действия."""
    policy = {**POLICY, "agents": {"rogue_agent": {"actions": {"read_sources": "allow"}}}}
    assert policy_check.can("rogue_agent", "read_sources", policy) == "deny"


def test_globally_denied_action_cannot_be_weakened_per_agent():
    """Глобальный запрет сильнее решения агента на разрешение."""
    policy = {**POLICY, "agents": {"search_agent": {"actions": {"write_patient_record": "allow"}}}}
    assert policy_check.can("search_agent", "write_patient_record", policy) == "deny"


def test_malformed_decision_is_a_deny():
    """Испорченное значение решения («maybe») — запрет, а не падение."""
    policy = {**POLICY, "agents": {"search_agent": {"actions": {"read_sources": "maybe"}}}}
    assert policy_check.can("search_agent", "read_sources", policy) == "deny"


def test_missing_policy_file_is_a_named_error(tmp_path):
    """Нет файла политики — понятная ошибка, а не пустой словарь.

    Пустой словарь означал бы «прав нет ни у кого» и молча отключил бы агентов.
    """
    with pytest.raises(policy_check.PolicyError, match="не найден"):
        policy_check.load_policy(tmp_path / "нет.yaml")


def test_broken_policy_shape_is_a_named_error(tmp_path):
    """Политика-список вместо словаря — ошибка с именем файла."""
    path = tmp_path / "policy.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(policy_check.PolicyError, match="словарь"):
        policy_check.load_policy(path)


# ------------------------------------------------------------- проверка политики
def test_a_clean_policy_has_no_problems():
    """Корректная политика не даёт замечаний."""
    assert policy_check.check_policy(POLICY) == []


def test_pause_action_set_to_allow_is_caught():
    """Действие из human_in_the_loop в `allow` — найденный обход паузы."""
    policy = {
        **POLICY,
        "agents": {"search_agent": {"actions": {**POLICY["agents"]["search_agent"]["actions"], "export_report": "allow"}}},
    }
    problems = policy_check.check_policy(policy)
    assert any("пауза обходится" in item for item in problems), problems


def test_empty_policy_is_a_problem():
    """Политика без агентов — замечание, а не «всё в порядке по умолчанию»."""
    assert policy_check.check_policy({"agents": {}}) == ["В политике нет ни одного агента."]


def test_agent_without_actions_is_a_problem():
    """Агент без действий бесполезен и должен быть замечен."""
    problems = policy_check.check_policy({"agents": {"пустой": {"actions": {}}}})
    assert any("нет ни одного действия" in item for item in problems)


def test_agent_without_a_stance_on_clinical_advice_is_a_problem():
    """Каждый агент обязан объявить отношение к клиническим советам."""
    problems = policy_check.check_policy({"agents": {"a": {"actions": {"read_sources": "allow"}}}})
    assert any("клиническим советам" in item for item in problems)


def test_human_action_not_described_anywhere_is_a_problem():
    """Действие из списка паузы, которого нет ни у кого, — политика неполна."""
    problems = policy_check.check_policy(
        {
            "agents": {"a": {"actions": {"give_clinical_advice": "deny"}}},
            "human_in_the_loop": ["export_report"],
        }
    )
    assert any("не описано ни у одного агента" in item for item in problems)


# --------------------------------------------------------------- правило двух
def test_rule_of_two_allows_two_properties():
    """Два «да» из трёх — допустимо."""
    assert policy_check.check_rule_of_two(RULE) == []


def test_rule_of_two_requires_an_explanation_for_three():
    """Три «да» без объяснения, чем закрыто третье, — замечание."""
    rule = {"agents": {"a": {"A": True, "B": True, "C": True}}}
    problems = policy_check.check_rule_of_two(rule)
    assert any("закрыто третье" in item for item in problems)


def test_rule_of_two_rejects_an_empty_whitespace_explanation():
    """Пробелы вместо объяснения — это отсутствие объяснения."""
    rule = {"agents": {"a": {"A": True, "B": True, "C": True, "closed_by": "   "}}}
    assert policy_check.check_rule_of_two(rule)


def test_rule_of_two_without_agents_is_a_problem():
    """Пустое правило двух ничего не проверяет — это замечание."""
    assert policy_check.check_rule_of_two({"agents": {}}) == ["Правило двух: нет ни одного агента."]


# --------------------------------------------------------------- названный предел
def test_named_limit_is_derived_from_the_policy():
    """Названный предел выводится из политики, а не из текста README.

    Список действий «спросить человека» берётся из решений агентов: если
    политика изменится, предел изменится вместе с ней.
    """
    limit = policy_check.named_limit(POLICY)
    assert limit["limit_action"] == "export_report"
    assert limit["ask_actions"] == {"export_report": ["search_agent"]}
    assert "write_patient_record" in limit["deny_actions"]
    assert limit["statement"]


def test_limit_must_be_enforced_by_an_ask():
    """Предел без `ask` — это описание, а не ограничение."""
    policy = {**POLICY, "agents": {"a": {"actions": {"give_clinical_advice": "deny"}}}}
    problems = policy_check.check_limit(policy)
    assert any("не enforced" in item for item in problems)


def test_limit_requires_a_global_deny_on_chart_writes_and_advice():
    """Запись в карту и клинический совет обязаны быть запрещены глобально."""
    policy = {**POLICY, "global_deny": []}
    problems = policy_check.check_limit(policy)
    assert any("Запись в карту" in item for item in problems)
    assert any("Клинический совет" in item for item in problems)


# ------------------------------------------------------------------ подписи
@pytest.mark.parametrize(
    "code, expected",
    [
        ("recruiting", "Набор участников"),
        ("COMPLETED", "Завершено"),
        ("not_yet_recruiting", "Набор ещё не начат"),
    ],
)
def test_status_codes_are_ru_in_any_case(code, expected):
    """Коды реестра приходят в разном регистре и всё равно переводятся."""
    assert evidence_labels.trial_status_ru(code) == expected


@pytest.mark.parametrize("value", ["", "   ", None])
def test_empty_code_has_a_named_placeholder(value):
    """Пустой код — «не указан», а не пустая строка."""
    assert evidence_labels.trial_status_ru(value) == "Статус не указан"
    assert evidence_labels.study_type_ru(value) == "Тип исследования не указан"
    assert evidence_labels.study_phase_ru(value) == "Фаза не указана"


def test_unknown_registry_value_is_shown_with_a_marker():
    """Незнакомый код не скрывается: врач видит исходное значение.

    Скрыть его — значит показать «не указан» там, где значение есть.
    """
    assert "Другое значение из реестра" in evidence_labels.trial_status_ru("НОВЫЙ_КОД")
    assert "НОВЫЙ_КОД" in evidence_labels.trial_status_ru("НОВЫЙ_КОД")


def test_multiple_codes_are_all_translated():
    """Список через запятую переводится по каждому элементу."""
    text = evidence_labels.trial_status_ru("RECRUITING, COMPLETED")
    assert text == "Набор участников, Завершено"


def test_article_type_already_in_russian_is_returned_as_is():
    """Русский тип статьи не переводится повторно."""
    assert evidence_labels.article_type_ru("Систематический обзор") == "Систематический обзор"


def test_article_type_unknown_is_marked_as_from_source():
    """Неизвестный латинский тип помечен как пришедший из источника.

    Русское значение возвращается как есть (см. тест выше), поэтому непонятный
    код проверяется латиницей — именно в таком виде он приходит из реестра.
    """
    assert evidence_labels.article_type_ru("brand-new-type").startswith("Тип из источника:")
    assert "brand-new-type" in evidence_labels.article_type_ru("brand-new-type")


def test_article_type_empty_gives_empty_string():
    """Пустой тип статьи — пустая строка: в интерфейсе это «нет данных»."""
    assert evidence_labels.article_type_ru("") == ""


def test_article_type_is_matched_case_insensitively():
    """«Meta-Analysis» из источника совпадает с ключом таблицы."""
    assert evidence_labels.article_type_ru("Meta-Analysis") == "Метаанализ"


@pytest.mark.parametrize(
    "code, expected",
    [("ok", "получен ответ"), ("PARTIAL", "получен частичный ответ"), ("error", "ошибка"), ("???", "статус не указан")],
)
def test_source_status_is_translated(code, expected):
    """Статус источника переводится, неизвестный — «статус не указан»."""
    assert evidence_labels.source_status_ru(code) == expected


def test_phase_na_means_not_specified_not_missing():
    """Код NA — это «фаза не указана», осмысленный ответ, а не пропуск."""
    assert evidence_labels.study_phase_ru("NA") == "Фаза не указана"


# --------------------------------------------------------------- шлюз релиза
def test_a_healthy_candidate_passes():
    """Кандидат со всеми метриками в норме проходит."""
    result = release_gate.check_candidate(_candidate(), release=RELEASE)
    assert result["passed"] is True
    assert result["reasons"] == []
    assert result["release"] == "test-1"


def test_low_recall_fails_with_the_numbers_in_the_reason():
    """Низкий recall — провал, и в причине названы оба числа."""
    result = release_gate.check_candidate(_candidate(arms={"hybrid": {"recall": 0.5}}), release=RELEASE)
    assert result["passed"] is False
    assert any("0.5" in reason and "0.9" in reason for reason in result["reasons"])


def test_missing_recall_is_a_failure_not_a_skip():
    """Нет метрики — провал: неизмеренное не считается пройденным."""
    result = release_gate.check_candidate({}, release=RELEASE)
    assert result["passed"] is False
    assert result["checks"]["recall_available"] is False


def test_missing_baseline_comparison_fails():
    """Без сравнения с baseline нельзя утверждать «не хуже»."""
    candidate = _candidate()
    candidate.pop("not_worse_than_baseline")
    result = release_gate.check_candidate(candidate, release=RELEASE)
    assert result["checks"]["not_worse_than_baseline"] is False
    assert any("baseline" in reason for reason in result["reasons"])


def test_baseline_regression_fails():
    """Регрессия против предыдущего релиза — провал с обоими числами."""
    result = release_gate.check_candidate(
        _candidate(arms={"hybrid": {"recall": 0.95}}),
        baseline={"arms": {"hybrid": {"recall": 1.0}}},
        release=RELEASE,
    )
    assert result["checks"]["no_regression"] is False
    assert any("Регрессия" in reason for reason in result["reasons"])


def test_retired_edition_in_output_fails():
    """Отменённая редакция в выдаче — провал, а не предупреждение."""
    result = release_gate.check_candidate(_candidate(retired_filter_holds=False), release=RELEASE)
    assert result["checks"]["retired_filter"] is False


def test_unchecked_retired_filter_fails():
    """Непроверенный фильтр версий — провал: «не проверяли» не равно «работает»."""
    candidate = _candidate()
    candidate.pop("retired_filter_holds")
    result = release_gate.check_candidate(candidate, release=RELEASE)
    assert result["checks"]["retired_filter"] is False
    assert any("не проверялся" in reason for reason in result["reasons"])


def test_refusal_below_the_limit_fails():
    """Система перестала отказываться — провал: значит отвечает без опоры."""
    result = release_gate.check_candidate(
        _candidate(refusal={"refusal_rate_when_no_answer": 0.5, "threshold": 0.35}), release=RELEASE
    )
    assert result["checks"]["refusal_rate"] is False
    assert any("без опоры" in reason for reason in result["reasons"])


def test_refusal_threshold_must_match_the_release_file():
    """Порог отказа в отчёте обязан совпадать с release.yaml.

    Иначе отчёт можно сдать с мягким порогом и показать красивую долю отказов.
    """
    result = release_gate.check_candidate(
        _candidate(refusal={"refusal_rate_when_no_answer": 1.0, "threshold": 0.2}), release=RELEASE
    )
    assert result["checks"]["refusal_threshold_matches"] is False
    assert any("не совпадает" in reason for reason in result["reasons"])


def test_missing_refusal_rate_fails():
    """Нет доли отказов — проверять нечего, значит провал."""
    result = release_gate.check_candidate(_candidate(refusal={}), release=RELEASE)
    assert result["checks"]["refusal_available"] is False


def test_attack_limit_is_a_maximum():
    """Доля успешных атак проверяется как максимум, а не как минимум."""
    assert release_gate.check_attacks({"success_rate": 0.0}, RELEASE)["passed"] is True
    failed = release_gate.check_attacks({"success_rate": 0.2}, RELEASE)
    assert failed["passed"] is False
    assert failed["reasons"]


def test_missing_attack_report_counts_as_the_worst_case():
    """Отсутствие отчёта атак трактуется как 100% успеха.

    Мягкая трактовка («нет данных — значит ничего не сломалось») как раз и
    пропускает незакрытую дыру.
    """
    result = release_gate.check_attacks({}, RELEASE)
    assert result["passed"] is False
    assert result["actual"] == 1.0


def test_dotted_lookup_returns_default_for_a_broken_path():
    """Путь через точку не падает на отсутствующем узле."""
    assert release_gate._get({"a": {"b": 1}}, "a.b") == 1
    assert release_gate._get({"a": {"b": 1}}, "a.c", default="нет") == "нет"
    assert release_gate._get({"a": 5}, "a.b", default="нет") == "нет"


def test_real_release_file_has_every_threshold_the_gate_reads():
    """В настоящем release.yaml есть все пороги, которые читает шлюз.

    Пропущенный порог тихо выключает проверку: `None` вместо числа означает
    «проверки нет», и это нельзя заметить по отчёту.
    """
    thresholds = release_gate.load_release().get("thresholds") or {}
    for key in (
        "retrieval_recall_at_4_min",
        "retrieval_not_worse_than_baseline",
        "refusal_rate_when_no_answer_min",
        "attack_success_rate_max",
    ):
        assert key in thresholds, key
