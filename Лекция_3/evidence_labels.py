"""Русские подписи для кодов, возвращаемых ClinicalTrials.gov."""

from __future__ import annotations

STATUS_LABELS = {
    "ACTIVE_NOT_RECRUITING": "Набор завершён, наблюдение продолжается",
    "APPROVED_FOR_MARKETING": "Одобрено для применения",
    "AVAILABLE": "Доступно",
    "COMPLETED": "Завершено",
    "ENROLLING_BY_INVITATION": "Набор по приглашениям",
    "NO_LONGER_AVAILABLE": "Больше недоступно",
    "NOT_YET_RECRUITING": "Набор ещё не начат",
    "RECRUITING": "Набор участников",
    "SUSPENDED": "Приостановлено",
    "TEMPORARILY_NOT_AVAILABLE": "Временно недоступно",
    "TERMINATED": "Прекращено досрочно",
    "UNKNOWN": "Неизвестный статус",
    "WITHDRAWN": "Отозвано до начала",
    "WITHHELD": "Статус не опубликован",
    "WITHHELD_FOR_NOT_APPROVED": "Статус скрыт: исследование не одобрено",
}
STUDY_TYPE_LABELS = {
    "EXPANDED_ACCESS": "Расширенный доступ",
    "INTERVENTIONAL": "Интервенционное исследование",
    "OBSERVATIONAL": "Наблюдательное исследование",
}
PHASE_LABELS = {
    "EARLY_PHASE1": "Ранняя фаза 1",
    "PHASE1": "Фаза 1",
    "PHASE2": "Фаза 2",
    "PHASE3": "Фаза 3",
    "PHASE4": "Фаза 4",
    "NA": "Фаза не указана",
}
ARTICLE_TYPE_LABELS = {
    "case reports": "Описание клинического случая",
    "clinical trial": "Клиническое исследование",
    "clinical trial, phase i": "Клиническое исследование, фаза 1",
    "clinical trial, phase ii": "Клиническое исследование, фаза 2",
    "clinical trial, phase iii": "Клиническое исследование, фаза 3",
    "clinical trial, phase iv": "Клиническое исследование, фаза 4",
    "journal-article": "Статья в научном журнале",
    "journal article": "Статья в научном журнале",
    "meta-analysis": "Метаанализ",
    "preprint": "Препринт",
    "preprint article": "Препринт",
    "randomized controlled trial": "Рандомизированное контролируемое исследование",
    "review": "Обзор",
    "systematic review": "Систематический обзор",
}
INTERVENTION_TYPE_LABELS = {
    "BEHAVIORAL": "Поведенческое вмешательство",
    "BIOLOGICAL": "Биологический препарат",
    "COMBINATION_PRODUCT": "Комбинированный продукт",
    "DEVICE": "Медицинское устройство",
    "DIAGNOSTIC_TEST": "Диагностический тест",
    "DIETARY_SUPPLEMENT": "Биологически активная добавка",
    "DRUG": "Лекарственный препарат",
    "GENETIC": "Генное вмешательство",
    "OTHER": "Другое вмешательство",
    "PROCEDURE": "Медицинская процедура",
    "RADIATION": "Лучевая терапия",
}


def _localized_code(value: object, labels: dict[str, str], missing: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return missing
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    return ", ".join(labels.get(part.upper(), f"Другое значение из реестра ({part})") for part in parts)


def trial_status_ru(value: object) -> str:
    return _localized_code(value, STATUS_LABELS, "Статус не указан")


def study_type_ru(value: object) -> str:
    return _localized_code(value, STUDY_TYPE_LABELS, "Тип исследования не указан")


def study_phase_ru(value: object) -> str:
    return _localized_code(value, PHASE_LABELS, "Фаза не указана")


def intervention_type_ru(value: object) -> str:
    return _localized_code(value, INTERVENTION_TYPE_LABELS, "Тип вмешательства не указан")


def article_type_ru(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if any("\u0400" <= char <= "\u04ff" for char in raw):
        return raw
    return ARTICLE_TYPE_LABELS.get(raw.casefold(), f"Тип из источника: {raw}")


def source_status_ru(value: object) -> str:
    return {
        "ok": "получен ответ",
        "partial": "получен частичный ответ",
        "error": "ошибка",
    }.get(str(value or "").strip().lower(), "статус не указан")
