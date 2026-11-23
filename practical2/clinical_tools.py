"""Deterministic, explainable clinical calculators for the MCP practical.

These functions contain no network access and no patient persistence. They are
educational calculation aids, not a diagnostic or treatment system.
"""

from __future__ import annotations

import math
from typing import Any, Literal

PROJECT_DISCLAIMER = (
    "Учебный справочный инструмент. Не ставит диагноз и не заменяет клиническую оценку "
    "или локальный протокол. Используйте синтетические данные для демонстрации."
)

SOURCES: dict[str, dict[str, str]] = {
    "bmi": {
        "title": "WHO Europe: Nutrition for a healthy life",
        "url": "https://www.who.int/europe/news-room/fact-sheets/item/nutrition---maintaining-a-healthy-lifestyle",
    },
    "egfr": {
        "title": "National Kidney Foundation: CKD-EPI Creatinine Equation (2021)",
        "url": "https://www.kidney.org/ckd-epi-creatinine-equation-2021",
    },
    "gcs": {
        "title": "Glasgow Coma Scale: official site",
        "url": "https://www.glasgowcomascale.org/",
    },
    "qsofa": {
        "title": "Singer et al. The Third International Consensus Definitions for Sepsis and Septic Shock (Sepsis-3), JAMA, 2016",
        "url": "https://jamanetwork.com/journals/jama/fullarticle/2492881",
    },
    "news2": {
        "title": "Royal College of Physicians: National Early Warning Score (NEWS) 2 observation chart",
        "url": "https://www.rcp.ac.uk/media/eczf5mvm/news2-chart-3_news-observation-chart_2022_0_0.pdf",
    },
    "cha2ds2": {
        "title": "2024 ESC Guidelines for the management of atrial fibrillation",
        "url": "https://doi.org/10.1093/eurheartj/ehae176",
    },
    "curb65": {
        "title": "NICE NG250: Pneumonia — diagnosis and management",
        "url": "https://www.nice.org.uk/guidance/ng250",
    },
    "wells_dvt": {
        "title": "NICE NG158: Venous thromboembolic diseases",
        "url": "https://www.nice.org.uk/guidance/ng158",
    },
    "has_bled": {
        "title": "Pisters et al. HAS-BLED score, Chest 2010",
        "url": "https://doi.org/10.1378/chest.10-0134",
    },
}

CALCULATORS: list[dict[str, Any]] = [
    {
        "name": "calculate_bmi",
        "title": "Индекс массы тела (ИМТ / BMI)",
        "category": "Общая практика",
        "description": "ИМТ для взрослых: масса тела / рост²; диапазон категории показан справочно.",
        "population": "Взрослые от 18 лет; не применять взрослые границы к детям и подросткам.",
        "limitations": "ИМТ — скрининговый показатель, не измеряет состав тела и сам по себе не определяет состояние здоровья.",
        "reference": SOURCES["bmi"],
        "parameters": [
            {"name": "weight_kg", "label": "Масса тела", "unit": "кг", "minimum": 20, "maximum": 500},
            {"name": "height_cm", "label": "Рост", "unit": "см", "minimum": 80, "maximum": 250},
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
        ],
    },
    {
        "name": "calculate_egfr_ckd_epi_2021",
        "title": "Расчётная СКФ (CKD-EPI 2021)",
        "category": "Нефрология",
        "description": "Рассчитывает eGFR по креатинину, возрасту и коэффициенту пола в уравнении CKD-EPI 2021 без расового коэффициента.",
        "population": "Взрослые со стабильным уровнем креатинина.",
        "limitations": "Не предназначено для беременности и острого изменения креатинина. Одна eGFR не устанавливает диагноз ХБП.",
        "reference": SOURCES["egfr"],
        "parameters": [
            {"name": "serum_creatinine", "label": "Креатинин сыворотки", "unit": "µmol/L или mg/dL", "minimum": 0.1, "maximum": 5000},
            {"name": "creatinine_unit", "label": "Единица креатинина", "enum": ["umol/L", "mg/dL"]},
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
            {"name": "sex_factor", "label": "Коэффициент уравнения", "enum": ["female", "male"]},
        ],
    },
    {
        "name": "calculate_gcs",
        "title": "Шкала комы Глазго (GCS)",
        "category": "Неврология / неотложная помощь",
        "description": "Суммирует лучшие наблюдаемые ответы глаз, речи и движений; всегда показывает компоненты отдельно.",
        "population": "Оценка по стандартной взрослой шкале; требует корректного клинического наблюдения.",
        "limitations": "Интубация, седация, паралич, травмы и другие помехи могут сделать отдельный компонент непроверяемым; не выводить балл по догадке.",
        "reference": SOURCES["gcs"],
        "parameters": [
            {"name": "eye_response", "label": "Открывание глаз (E)", "unit": "баллы", "minimum": 1, "maximum": 4},
            {"name": "verbal_response", "label": "Речевая реакция (V)", "unit": "баллы", "minimum": 1, "maximum": 5},
            {"name": "motor_response", "label": "Двигательная реакция (M)", "unit": "баллы", "minimum": 1, "maximum": 6},
            {"name": "confounders_present", "label": "Есть помехи оценке", "unit": "да/нет"},
        ],
    },
    {
        "name": "calculate_qsofa",
        "title": "Быстрая шкала qSOFA",
        "category": "Неотложная помощь / инфекция",
        "description": "Считает три критерия qSOFA: частоту дыхания, систолическое давление и изменение сознания.",
        "population": "Взрослые с подозрением на инфекцию.",
        "limitations": "qSOFA не является диагнозом сепсиса и не предназначена для исключения сепсиса при низком балле.",
        "reference": SOURCES["qsofa"],
        "parameters": [
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
            {"name": "respiratory_rate", "label": "Частота дыхания", "unit": "вдохов/мин", "minimum": 1, "maximum": 100},
            {"name": "systolic_bp_mm_hg", "label": "Систолическое давление", "unit": "мм рт. ст.", "minimum": 30, "maximum": 300},
            {"name": "altered_mentation", "label": "Новое изменение сознания", "unit": "да/нет"},
        ],
    },
    {
        "name": "calculate_news2",
        "title": "Шкала раннего предупреждения NEWS2",
        "category": "Неотложная помощь / общая медицина",
        "description": "Суммирует семь параметров NEWS2 и показывает вклад каждого параметра.",
        "population": "Взрослые; для SpO₂ Scale 2 требуется подтверждённое решение квалифицированного клинициста.",
        "limitations": "Пороговые уровни не заменяют осмотр, оценку динамики и локальный протокол эскалации помощи.",
        "reference": SOURCES["news2"],
        "parameters": [
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 16, "maximum": 120},
            {"name": "respiratory_rate", "label": "Частота дыхания", "unit": "вдохов/мин", "minimum": 1, "maximum": 100},
            {"name": "spo2_percent", "label": "SpO₂", "unit": "%", "minimum": 0, "maximum": 100},
            {"name": "spo2_scale", "label": "Шкала SpO₂", "enum": ["scale_1", "scale_2"]},
            {"name": "scale2_authorized", "label": "Scale 2 подтверждена клиницистом", "unit": "да/нет"},
            {"name": "supplemental_oxygen", "label": "Получает дополнительный кислород", "unit": "да/нет"},
            {"name": "systolic_bp_mm_hg", "label": "Систолическое давление", "unit": "мм рт. ст.", "minimum": 30, "maximum": 300},
            {"name": "heart_rate_bpm", "label": "Пульс", "unit": "уд/мин", "minimum": 20, "maximum": 300},
            {"name": "consciousness", "label": "Сознание", "enum": ["alert", "new_confusion", "voice", "pain", "unresponsive"]},
            {"name": "temperature_c", "label": "Температура", "unit": "°C", "minimum": 25, "maximum": 45},
        ],
    },
    {
        "name": "calculate_cha2ds2_vasc_va",
        "title": "CHA₂DS₂-VASc и CHA₂DS₂-VA",
        "category": "Кардиология",
        "description": "Возвращает компоненты и оба варианта балла при фибрилляции предсердий; не выдаёт решение об антикоагуляции.",
        "population": "Для обсуждения риска тромбоэмболии при фибрилляции предсердий у взрослых.",
        "limitations": "Рекомендации и выбранная шкала зависят от руководства и клинической ситуации; здесь рассчитываются баллы, а не назначается лечение.",
        "reference": SOURCES["cha2ds2"],
        "parameters": [
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
            {"name": "female_sex_category", "label": "Женская категория пола для CHA₂DS₂-VASc", "unit": "да/нет"},
            {"name": "heart_failure", "label": "Сердечная недостаточность / дисфункция ЛЖ", "unit": "да/нет"},
            {"name": "hypertension", "label": "Артериальная гипертензия", "unit": "да/нет"},
            {"name": "diabetes", "label": "Сахарный диабет", "unit": "да/нет"},
            {"name": "prior_stroke_tia_thromboembolism", "label": "Инсульт / ТИА / тромбоэмболия в анамнезе", "unit": "да/нет"},
            {"name": "vascular_disease", "label": "Сосудистое заболевание", "unit": "да/нет"},
        ],
    },
    {
        "name": "calculate_curb65",
        "title": "CURB-65 при внебольничной пневмонии",
        "category": "Неотложная помощь / пульмонология",
        "description": "Суммирует пять критериев CURB-65; возвращает только балл и компоненты.",
        "population": "Взрослые с диагностированной внебольничной пневмонией.",
        "limitations": "Не заменяет клиническую оценку и не является самостоятельным решением о месте лечения; показатель мочевины вводится в ммоль/л.",
        "reference": SOURCES["curb65"],
        "parameters": [
            {"name": "confusion", "label": "Новое спутанное сознание", "unit": "да/нет"},
            {"name": "urea_mmol_l", "label": "Мочевина", "unit": "ммоль/л", "minimum": 0, "maximum": 100},
            {"name": "respiratory_rate", "label": "Частота дыхания", "unit": "вдохов/мин", "minimum": 1, "maximum": 100},
            {"name": "systolic_bp_mm_hg", "label": "Систолическое давление", "unit": "мм рт. ст.", "minimum": 30, "maximum": 300},
            {"name": "diastolic_bp_mm_hg", "label": "Диастолическое давление", "unit": "мм рт. ст.", "minimum": 20, "maximum": 200},
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
        ],
    },
    {
        "name": "calculate_wells_dvt",
        "title": "Шкала Wells для тромбоза глубоких вен",
        "category": "Неотложная помощь / сосудистая медицина",
        "description": "Рассчитывает двухуровневый балл Wells по клиническим критериям; диагноз не устанавливает.",
        "population": "Взрослые при клиническом подозрении на тромбоз глубоких вен нижней конечности.",
        "limitations": "Критерии требуют клинической оценки; пороги не заменяют диагностический алгоритм, визуализацию или локальный протокол.",
        "reference": SOURCES["wells_dvt"],
        "parameters": [
            {"name": "active_cancer", "label": "Активное онкологическое заболевание", "unit": "да/нет"},
            {"name": "paralysis_or_immobilization", "label": "Парез/паралич или иммобилизация конечности", "unit": "да/нет"},
            {"name": "bedridden_or_recent_surgery", "label": "Постельный режим ≥3 дней или недавняя операция", "unit": "да/нет"},
            {"name": "localized_deep_vein_tenderness", "label": "Локальная болезненность по ходу глубоких вен", "unit": "да/нет"},
            {"name": "entire_leg_swollen", "label": "Отёк всей ноги", "unit": "да/нет"},
            {"name": "calf_difference_cm", "label": "Разница окружности голеней (см)", "unit": "см", "minimum": 0, "maximum": 50},
            {"name": "pitting_edema", "label": "Ямочный отёк только симптомной ноги", "unit": "да/нет"},
            {"name": "collateral_superficial_veins", "label": "Коллатеральные поверхностные вены", "unit": "да/нет"},
            {"name": "previous_dvt", "label": "Тромбоз глубоких вен в анамнезе", "unit": "да/нет"},
            {"name": "alternative_diagnosis_at_least_as_likely", "label": "Альтернативный диагноз не менее вероятен", "unit": "да/нет"},
        ],
    },
    {
        "name": "calculate_has_bled",
        "title": "Шкала HAS-BLED",
        "category": "Кардиология / фибрилляция предсердий",
        "description": "Суммирует факторы шкалы HAS-BLED для обсуждения риска кровотечения; не является основанием самостоятельно отменять лечение.",
        "population": "Взрослые с фибрилляцией предсердий, у которых клиницист оценивает риск кровотечения.",
        "limitations": "Требует клинической оценки; шкала не предназначена для отказа от антикоагуляции без врачебного решения и не заменяет коррекцию модифицируемых факторов риска.",
        "reference": SOURCES["has_bled"],
        "parameters": [
            {"name": "systolic_bp_mm_hg", "label": "Систолическое давление", "unit": "мм рт. ст.", "minimum": 30, "maximum": 300},
            {"name": "abnormal_renal_function", "label": "Нарушение функции почек по критериям шкалы", "unit": "да/нет"},
            {"name": "abnormal_liver_function", "label": "Нарушение функции печени по критериям шкалы", "unit": "да/нет"},
            {"name": "prior_stroke", "label": "Инсульт в анамнезе", "unit": "да/нет"},
            {"name": "prior_bleeding_or_predisposition", "label": "Кровотечение в анамнезе или предрасположенность", "unit": "да/нет"},
            {"name": "labile_inr", "label": "Лабильное МНО (если применимо)", "unit": "да/нет"},
            {"name": "age_years", "label": "Возраст", "unit": "лет", "minimum": 18, "maximum": 120},
            {"name": "antiplatelet_or_nsaid_use", "label": "Антиагреганты или НПВП", "unit": "да/нет"},
            {"name": "alcohol_excess", "label": "Избыточное употребление алкоголя по критериям шкалы", "unit": "да/нет"},
        ],
    },
]


def _numeric(name: str, value: Any, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"Поле «{name}» должно быть числом.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Поле «{name}» должно быть конечным числом.")
    if not minimum <= number <= maximum:
        raise ValueError(f"Поле «{name}» вне допустимого диапазона {minimum:g}–{maximum:g}.")
    return number


def _integer(name: str, value: Any, minimum: int, maximum: int) -> int:
    if type(value) is not int:
        raise ValueError(f"Поле «{name}» должно быть целым числом.")
    if not minimum <= value <= maximum:
        raise ValueError(f"Поле «{name}» вне допустимого диапазона {minimum}–{maximum}.")
    return value


def _boolean(name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise ValueError(f"Поле «{name}» должно быть true или false.")
    return value


def _base_result(
    tool: str,
    value: Any,
    unit: str,
    interpretation: str,
    reference: dict[str, str],
    *,
    risk_level: str | None = None,
    components: Any = None,
    warnings: list[str] | None = None,
    method: str = "",
) -> dict[str, Any]:
    return {
        "tool": tool,
        "value": value,
        "unit": unit,
        "interpretation": interpretation,
        "risk_level": risk_level,
        "components": components if components is not None else {},
        "warnings": warnings or [],
        "method": method,
        "reference": reference,
        "disclaimer": PROJECT_DISCLAIMER,
    }


def list_calculators() -> dict[str, Any]:
    """Metadata for forms, clinical scope, units, limitations, and references."""
    return {
        "project": "ClinicTools MCP — учебный набор клинических калькуляторов",
        "calculators": CALCULATORS,
        "policy": {
            "calculations": "Детерминированные; LLM не вычисляет баллы.",
            "patient_data": "Данные калькуляторов не сохраняются и не передаются PubMed MCP; не вводите сведения о пациентах в поле внешнего поиска.",
            "clinical_use": "Не ставит диагноз и не назначает лечение; сверяйте первоисточник и локальный протокол.",
        },
    }


def calculate_bmi(weight_kg: float, height_cm: float, age_years: int) -> dict[str, Any]:
    age = _integer("age_years", age_years, 18, 120)
    weight = _numeric("weight_kg", weight_kg, 20, 500)
    height = _numeric("height_cm", height_cm, 80, 250)
    bmi_raw = weight / (height / 100) ** 2
    bmi = round(bmi_raw, 1)
    if bmi_raw < 18.5:
        category, level = "Ниже взрослого референсного диапазона (<18.5)", "attention"
    elif bmi_raw < 25:
        category, level = "Референсный диапазон взрослого (18.5–24.9)", "low"
    elif bmi_raw < 30:
        category, level = "Выше взрослого референсного диапазона (25.0–29.9)", "attention"
    elif bmi_raw < 35:
        category, level = "Ожирение, класс I (30.0–34.9)", "high"
    elif bmi_raw < 40:
        category, level = "Ожирение, класс II (35.0–39.9)", "high"
    else:
        category, level = "Ожирение, класс III (≥40)", "high"
    warnings = ["Взрослые пороги BMI не применяются к детям и подросткам."]
    if bmi_raw < 12 or bmi_raw > 60:
        warnings.append("Получено крайнее значение BMI: проверьте введённые рост и массу.")
    return _base_result(
        "calculate_bmi",
        bmi,
        "kg/m²",
        category,
        SOURCES["bmi"],
        risk_level=level,
        components={
            "weight_kg": weight,
            "height_cm": height,
            "age_years": age,
            "bmi_before_rounding": round(bmi_raw, 3),
        },
        warnings=warnings,
        method="BMI = масса тела (кг) / рост (м)²; категории WHO определяются до округления результата.",
    )


def calculate_egfr_ckd_epi_2021(
    serum_creatinine: float,
    age_years: int,
    sex_factor: Literal["female", "male"],
    creatinine_unit: Literal["umol/L", "mg/dL"] = "umol/L",
) -> dict[str, Any]:
    age = _integer("age_years", age_years, 18, 120)
    creatinine = _numeric("serum_creatinine", serum_creatinine, 0.1, 5000)
    if creatinine_unit not in ("umol/L", "mg/dL"):
        raise ValueError("Единица креатинина должна быть «umol/L» или «mg/dL».")
    if not isinstance(sex_factor, str) or sex_factor not in ("female", "male"):
        raise ValueError("Для CKD-EPI 2021 укажите применимый коэффициент female или male.")
    if creatinine_unit == "umol/L":
        scr_mg_dl = creatinine / 88.4
    else:
        scr_mg_dl = creatinine
        if creatinine > 50:
            raise ValueError("Креатинин в mg/dL должен быть не выше 50; проверьте выбранную единицу.")
    kappa, alpha, female_multiplier = (0.7, -0.241, 1.012) if sex_factor == "female" else (0.9, -0.302, 1.0)
    ratio = scr_mg_dl / kappa
    egfr_raw = 142 * min(ratio, 1) ** alpha * max(ratio, 1) ** -1.2 * 0.9938**age * female_multiplier
    egfr = round(egfr_raw, 1)
    if egfr_raw >= 90:
        category = "G1 (≥90)"
    elif egfr_raw >= 60:
        category = "G2 (60–89)"
    elif egfr_raw >= 45:
        category = "G3a (45–59)"
    elif egfr_raw >= 30:
        category = "G3b (30–44)"
    elif egfr_raw >= 15:
        category = "G4 (15–29)"
    else:
        category = "G5 (<15)"
    level = "high" if egfr_raw < 30 else "attention" if egfr_raw < 60 else "neutral"
    warnings = [
        "Категория eGFR сама по себе не устанавливает диагноз ХБП; учитываются длительность изменений и другие маркеры, включая альбуминурию.",
        "Уравнение предназначено для взрослых со стабильным креатинином; не используйте как точный GFR при беременности или остром изменении функции почек.",
        "Коэффициент female/male — параметр исходного уравнения, а не самостоятельное клиническое заключение о гендере.",
    ]
    if creatinine > (1000 if creatinine_unit == "umol/L" else 11.3):
        warnings.append("Креатинин очень высокий: проверьте единицы и интерпретируйте результат с клиницистом.")
    return _base_result(
        "calculate_egfr_ckd_epi_2021",
        egfr,
        "mL/min/1.73 m²",
        category,
        SOURCES["egfr"],
        risk_level=level,
        components={
            "serum_creatinine_input": creatinine,
            "creatinine_unit": creatinine_unit,
            "serum_creatinine_mg_dl": round(scr_mg_dl, 4),
            "age_years": age,
            "sex_factor": sex_factor,
            "egfr_before_rounding": round(egfr_raw, 3),
        },
        warnings=warnings,
        method="CKD-EPI 2021 creatinine equation, race-free; reported per 1.73 m²; category uses the pre-rounded estimate.",
    )


def calculate_gcs(
    eye_response: int,
    verbal_response: int,
    motor_response: int,
    confounders_present: bool = False,
) -> dict[str, Any]:
    eye = _integer("eye_response", eye_response, 1, 4)
    verbal = _integer("verbal_response", verbal_response, 1, 5)
    motor = _integer("motor_response", motor_response, 1, 6)
    confounders = _boolean("confounders_present", confounders_present)
    total = eye + verbal + motor
    if total <= 8:
        category, level = "Низкий суммарный балл (≤8); требуется клиническая интерпретация", "high"
    elif total <= 12:
        category, level = "Суммарный балл 9–12; требуется клиническая интерпретация", "attention"
    else:
        category, level = "Суммарный балл 13–15; оценивайте вместе с компонентами", "low"
    warnings = ["Документируйте компоненты E, V и M вместе с суммой; один общий балл теряет клиническую детализацию."]
    if confounders:
        warnings.append("Отмечены возможные помехи (например, седация, интубация или травма): автоматическую интерпретацию суммы считать ненадёжной.")
        category = "Сумма рассчитана, но отмечены помехи оценке; требуется квалифицированная проверка"
        level = "attention"
    return _base_result(
        "calculate_gcs",
        total,
        "балла (3–15)",
        category,
        SOURCES["gcs"],
        risk_level=level,
        components={"E": eye, "V": verbal, "M": motor, "confounders_present": confounders},
        warnings=warnings,
        method="GCS = E + V + M; диапазоны E 1–4, V 1–5, M 1–6.",
    )


def calculate_qsofa(
    age_years: int,
    respiratory_rate: int,
    systolic_bp_mm_hg: int,
    altered_mentation: bool,
) -> dict[str, Any]:
    age = _integer("age_years", age_years, 18, 120)
    respiratory_rate = _integer("respiratory_rate", respiratory_rate, 1, 100)
    systolic_bp = _integer("systolic_bp_mm_hg", systolic_bp_mm_hg, 30, 300)
    altered = _boolean("altered_mentation", altered_mentation)
    components = {
        "respiratory_rate_ge_22": int(respiratory_rate >= 22),
        "systolic_bp_le_100": int(systolic_bp <= 100),
        "altered_mentation": int(altered),
    }
    score = sum(components.values())
    positive = score >= 2
    interpretation = (
        "2 или более критерия qSOFA; при подозрении на инфекцию требуется дальнейшая клиническая оценка."
        if positive
        else "0–1 критерий qSOFA; низкий балл не исключает сепсис или ухудшение состояния."
    )
    warnings = [
        "qSOFA — не диагноз и не самостоятельный инструмент для исключения сепсиса; применяйте клиническую оценку и локальный протокол.",
    ]
    if respiratory_rate > 60 or systolic_bp < 50:
        warnings.append("Показатель находится за пределами обычного диапазона; проверьте измерение и срочно оцените клиническую ситуацию.")
    return _base_result(
        "calculate_qsofa",
        score,
        "балла (0–3)",
        interpretation,
        SOURCES["qsofa"],
        risk_level="high" if positive else "low",
        components={
            "criteria": components,
            "age_years": age,
            "respiratory_rate_bpm": respiratory_rate,
            "systolic_bp_mm_hg": systolic_bp,
            "altered_mentation": altered,
            "positive_threshold": 2,
        },
        warnings=warnings,
        method="По 1 баллу за RR ≥22/мин, систолическое АД ≤100 мм рт. ст. и новое изменение сознания.",
    )


def _score_news2_spo2(spo2: int, scale: str, on_oxygen: bool) -> int:
    if scale == "scale_1":
        if spo2 <= 91:
            return 3
        if spo2 <= 93:
            return 2
        if spo2 <= 95:
            return 1
        return 0
    if scale != "scale_2":
        raise ValueError("Шкала SpO₂ должна быть «scale_1» или «scale_2».")
    if spo2 <= 83:
        return 3
    if spo2 <= 85:
        return 2
    if spo2 <= 87:
        return 1
    if spo2 <= 92:
        return 0
    if not on_oxygen:
        return 0
    if spo2 <= 94:
        return 1
    if spo2 <= 96:
        return 2
    return 3


def calculate_news2(
    age_years: int,
    respiratory_rate: int,
    spo2_percent: int,
    systolic_bp_mm_hg: int,
    heart_rate_bpm: int,
    consciousness: Literal["alert", "new_confusion", "voice", "pain", "unresponsive"],
    supplemental_oxygen: bool,
    temperature_c: float,
    spo2_scale: Literal["scale_1", "scale_2"] = "scale_1",
    scale2_authorized: bool = False,
) -> dict[str, Any]:
    age = _integer("age_years", age_years, 16, 120)
    rr = _integer("respiratory_rate", respiratory_rate, 1, 100)
    spo2 = _integer("spo2_percent", spo2_percent, 0, 100)
    systolic_bp = _integer("systolic_bp_mm_hg", systolic_bp_mm_hg, 30, 300)
    heart_rate = _integer("heart_rate_bpm", heart_rate_bpm, 20, 300)
    temperature = round(_numeric("temperature_c", temperature_c, 25, 45), 1)
    oxygen = _boolean("supplemental_oxygen", supplemental_oxygen)
    authorized = _boolean("scale2_authorized", scale2_authorized)
    if not isinstance(consciousness, str) or consciousness not in ("alert", "new_confusion", "voice", "pain", "unresponsive"):
        raise ValueError("Неизвестная категория сознания для NEWS2.")
    if spo2_scale == "scale_2" and not authorized:
        raise ValueError("SpO₂ Scale 2 допустима только при подтверждённом назначении/решении квалифицированного клинициста.")

    if rr <= 8:
        rr_score = 3
    elif rr <= 11:
        rr_score = 1
    elif rr <= 20:
        rr_score = 0
    elif rr <= 24:
        rr_score = 2
    else:
        rr_score = 3
    spo2_score = _score_news2_spo2(spo2, spo2_scale, oxygen)
    if systolic_bp <= 90:
        bp_score = 3
    elif systolic_bp <= 100:
        bp_score = 2
    elif systolic_bp <= 110:
        bp_score = 1
    elif systolic_bp <= 219:
        bp_score = 0
    else:
        bp_score = 3
    if heart_rate <= 40:
        hr_score = 3
    elif heart_rate <= 50:
        hr_score = 1
    elif heart_rate <= 90:
        hr_score = 0
    elif heart_rate <= 110:
        hr_score = 1
    elif heart_rate <= 130:
        hr_score = 2
    else:
        hr_score = 3
    if temperature <= 35.0:
        temp_score = 3
    elif temperature <= 36.0:
        temp_score = 1
    elif temperature <= 38.0:
        temp_score = 0
    elif temperature <= 39.0:
        temp_score = 1
    else:
        temp_score = 2
    consciousness_score = 0 if consciousness == "alert" else 3
    oxygen_score = 2 if oxygen else 0
    components = {
        "respiratory_rate": rr_score,
        "oxygen_saturation": spo2_score,
        "supplemental_oxygen": oxygen_score,
        "systolic_blood_pressure": bp_score,
        "heart_rate": hr_score,
        "consciousness_or_new_confusion": consciousness_score,
        "temperature": temp_score,
    }
    score = sum(components.values())
    red_parameter = any(
        component_score == 3
        for component_name, component_score in components.items()
        if component_name != "supplemental_oxygen"
    )
    if score >= 7:
        interpretation, level = "Высокий агрегированный уровень по порогам NEWS2 (≥7).", "high"
    elif score >= 5:
        interpretation, level = "Средний агрегированный уровень по порогам NEWS2 (5–6).", "attention"
    elif red_parameter:
        interpretation, level = "Общий балл 0–4, но есть параметр с 3 баллами (single red score).", "single_red"
    else:
        interpretation, level = "Низкий агрегированный уровень по порогам NEWS2 (0–4); это не исключает клинический риск.", "low"
    warnings = [
        "NEWS2 — инструмент наблюдения и эскалации, не диагноз; действуйте по локальному протоколу и общей клинической оценке.",
        "Scale 2 предназначена для отдельных пациентов с назначенным целевым диапазоном SpO₂ 88–92% и применяется только по решению квалифицированного клинициста.",
    ]
    if rr > 60 or heart_rate > 220 or systolic_bp < 50 or temperature < 30 or temperature > 43:
        warnings.append("Один или несколько показателей экстремальны; перепроверьте ввод и срочно оцените ситуацию.")
    return _base_result(
        "calculate_news2",
        score,
        "баллов",
        interpretation,
        SOURCES["news2"],
        risk_level=level,
        components={
            "parameter_scores": components,
            "single_red_parameter": red_parameter,
            "inputs": {
                "age_years": age,
                "respiratory_rate_bpm": rr,
                "spo2_percent": spo2,
                "spo2_scale": spo2_scale,
                "supplemental_oxygen": oxygen,
                "systolic_bp_mm_hg": systolic_bp,
                "heart_rate_bpm": heart_rate,
                "consciousness": consciousness,
                "temperature_c": temperature,
            },
            "threshold_note": "RCP NEWS2: 5–6 medium, ≥7 high; any individual parameter scored 3 is a single red score.",
        },
        warnings=warnings,
        method="NEWS2 chart scoring: respiratory rate, SpO₂, supplemental oxygen, systolic BP, pulse, consciousness and temperature.",
    )


def calculate_cha2ds2_vasc_va(
    age_years: int,
    female_sex_category: bool,
    heart_failure: bool,
    hypertension: bool,
    diabetes: bool,
    prior_stroke_tia_thromboembolism: bool,
    vascular_disease: bool,
) -> dict[str, Any]:
    age = _integer("age_years", age_years, 18, 120)
    female = _boolean("female_sex_category", female_sex_category)
    chf = _boolean("heart_failure", heart_failure)
    htn = _boolean("hypertension", hypertension)
    dm = _boolean("diabetes", diabetes)
    stroke = _boolean("prior_stroke_tia_thromboembolism", prior_stroke_tia_thromboembolism)
    vascular = _boolean("vascular_disease", vascular_disease)
    age_points = 2 if age >= 75 else 1 if age >= 65 else 0
    components = {
        "heart_failure": int(chf),
        "hypertension": int(htn),
        "age_65_74_or_ge_75": age_points,
        "diabetes": int(dm),
        "prior_stroke_tia_or_thromboembolism": 2 * int(stroke),
        "vascular_disease": int(vascular),
        "female_sex_category_for_vasc_only": int(female),
    }
    va_score = sum(value for key, value in components.items() if key != "female_sex_category_for_vasc_only")
    vasc_score = va_score + int(female)
    return _base_result(
        "calculate_cha2ds2_vasc_va",
        {"CHA2DS2-VA": va_score, "CHA2DS2-VASc": vasc_score},
        "балла",
        "Показаны два варианта счёта. Порог для клинического решения зависит от выбранного руководства; приложение не даёт рекомендации по лечению.",
        SOURCES["cha2ds2"],
        risk_level="neutral",
        components={
            "points_by_factor": components,
            "age_years": age,
            "maximum_score_va": 8,
            "maximum_score_vasc": 9,
        },
        warnings=[
            "ESC 2024 использует CHA₂DS₂-VA; другие руководства могут использовать CHA₂DS₂-VASc. Сверяйте применимое руководство и клинический контекст.",
            "Расчёт баллов не является индивидуальным риском в процентах и не является рекомендацией или решением об антикоагуляции.",
        ],
        method="Суммируются опубликованные факторы риска; CHA₂DS₂-VA не включает sex category, CHA₂DS₂-VASc добавляет 1 балл за женскую категорию пола.",
    )


def calculate_curb65(
    confusion: bool,
    urea_mmol_l: float,
    respiratory_rate: int,
    systolic_bp_mm_hg: int,
    diastolic_bp_mm_hg: int,
    age_years: int,
) -> dict[str, Any]:
    confusion = _boolean("confusion", confusion)
    urea = _numeric("urea_mmol_l", urea_mmol_l, 0, 100)
    rr = _integer("respiratory_rate", respiratory_rate, 1, 100)
    systolic = _integer("systolic_bp_mm_hg", systolic_bp_mm_hg, 30, 300)
    diastolic = _integer("diastolic_bp_mm_hg", diastolic_bp_mm_hg, 20, 200)
    age = _integer("age_years", age_years, 18, 120)
    points = {
        "confusion": int(confusion),
        "urea_greater_than_7_mmol_l": int(urea > 7),
        "respiratory_rate_at_least_30": int(rr >= 30),
        "low_blood_pressure_systolic_lt_90_or_diastolic_le_60": int(systolic < 90 or diastolic <= 60),
        "age_at_least_65": int(age >= 65),
    }
    score = sum(points.values())
    return _base_result(
        "calculate_curb65", score, "баллов из 5",
        "Рассчитана сумма критериев CURB-65; интерпретируйте только в контексте клинической оценки.",
        SOURCES["curb65"], risk_level="neutral",
        components={"points_by_criterion": points, "inputs": {
            "urea_mmol_l": urea, "respiratory_rate": rr,
            "systolic_bp_mm_hg": systolic, "diastolic_bp_mm_hg": diastolic, "age_years": age,
        }},
        warnings=["CURB-65 не определяет автоматически место лечения и не заменяет клиническую оценку."],
        method="1 балл за каждый критерий: спутанность сознания, мочевина >7 ммоль/л, ЧДД ≥30, низкое АД (САД <90 или ДАД ≤60), возраст ≥65 лет.",
    )


def calculate_wells_dvt(
    active_cancer: bool,
    paralysis_or_immobilization: bool,
    bedridden_or_recent_surgery: bool,
    localized_deep_vein_tenderness: bool,
    entire_leg_swollen: bool,
    calf_difference_cm: float,
    pitting_edema: bool,
    collateral_superficial_veins: bool,
    previous_dvt: bool,
    alternative_diagnosis_at_least_as_likely: bool,
) -> dict[str, Any]:
    boolean_inputs = {
        "active_cancer": active_cancer,
        "paralysis_or_immobilization": paralysis_or_immobilization,
        "bedridden_or_recent_surgery": bedridden_or_recent_surgery,
        "localized_deep_vein_tenderness": localized_deep_vein_tenderness,
        "entire_leg_swollen": entire_leg_swollen,
        "pitting_edema": pitting_edema,
        "collateral_superficial_veins": collateral_superficial_veins,
        "previous_dvt": previous_dvt,
        "alternative_diagnosis_at_least_as_likely": alternative_diagnosis_at_least_as_likely,
    }
    checked = {name: _boolean(name, value) for name, value in boolean_inputs.items()}
    calf_difference = _numeric("calf_difference_cm", calf_difference_cm, 0, 50)
    points = {
        "active_cancer": int(checked["active_cancer"]),
        "paralysis_or_immobilization": int(checked["paralysis_or_immobilization"]),
        "bedridden_or_recent_surgery": int(checked["bedridden_or_recent_surgery"]),
        "localized_deep_vein_tenderness": int(checked["localized_deep_vein_tenderness"]),
        "entire_leg_swollen": int(checked["entire_leg_swollen"]),
        "calf_difference_at_least_3_cm": int(calf_difference >= 3),
        "pitting_edema": int(checked["pitting_edema"]),
        "collateral_superficial_veins": int(checked["collateral_superficial_veins"]),
        "previous_dvt": int(checked["previous_dvt"]),
        "alternative_diagnosis_at_least_as_likely": -2 * int(checked["alternative_diagnosis_at_least_as_likely"]),
    }
    score = sum(points.values())
    category = "ТГВ вероятен" if score >= 2 else "ТГВ маловероятен"
    return _base_result(
        "calculate_wells_dvt", score, "баллов", category, SOURCES["wells_dvt"], risk_level="neutral",
        components={"points_by_criterion": points, "calf_difference_cm": calf_difference,
                    "two_level_category": category},
        warnings=["Шкала не подтверждает и не исключает ТГВ; требуется соответствующий диагностический алгоритм и клиническая оценка."],
        method="Двухуровневая шкала Wells: +1 за каждый из девяти клинических критериев; −2, если альтернативный диагноз не менее вероятен; ≥2 — вероятен, ≤1 — маловероятен.",
    )


def calculate_has_bled(
    systolic_bp_mm_hg: int,
    abnormal_renal_function: bool,
    abnormal_liver_function: bool,
    prior_stroke: bool,
    prior_bleeding_or_predisposition: bool,
    labile_inr: bool,
    age_years: int,
    antiplatelet_or_nsaid_use: bool,
    alcohol_excess: bool,
) -> dict[str, Any]:
    systolic = _integer("systolic_bp_mm_hg", systolic_bp_mm_hg, 30, 300)
    age = _integer("age_years", age_years, 18, 120)
    booleans = {
        "abnormal_renal_function": abnormal_renal_function,
        "abnormal_liver_function": abnormal_liver_function,
        "prior_stroke": prior_stroke,
        "prior_bleeding_or_predisposition": prior_bleeding_or_predisposition,
        "labile_inr": labile_inr,
        "antiplatelet_or_nsaid_use": antiplatelet_or_nsaid_use,
        "alcohol_excess": alcohol_excess,
    }
    checked = {name: _boolean(name, value) for name, value in booleans.items()}
    points = {
        "uncontrolled_hypertension_systolic_gt_160": int(systolic > 160),
        "abnormal_renal_function": int(checked["abnormal_renal_function"]),
        "abnormal_liver_function": int(checked["abnormal_liver_function"]),
        "prior_stroke": int(checked["prior_stroke"]),
        "bleeding_history_or_predisposition": int(checked["prior_bleeding_or_predisposition"]),
        "labile_inr": int(checked["labile_inr"]),
        "age_over_65": int(age > 65),
        "antiplatelet_or_nsaid_use": int(checked["antiplatelet_or_nsaid_use"]),
        "alcohol_excess": int(checked["alcohol_excess"]),
    }
    score = sum(points.values())
    return _base_result(
        "calculate_has_bled", score, "баллов из 9",
        "Рассчитана сумма факторов HAS-BLED; используйте её для структурированной клинической оценки.",
        SOURCES["has_bled"], risk_level="neutral",
        components={"points_by_factor": points, "inputs": {"systolic_bp_mm_hg": systolic, "age_years": age}},
        warnings=["Баллы не являются абсолютной вероятностью кровотечения и не должны использоваться самостоятельно для отказа от антикоагуляции или её отмены."],
        method="По 1 баллу за каждый отмеченный фактор HAS-BLED; возраст учитывается при >65 лет, неконтролируемая гипертензия — при САД >160 мм рт. ст.",
    )
