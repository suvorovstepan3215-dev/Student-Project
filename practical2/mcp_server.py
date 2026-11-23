"""MCP calculator server: run over stdio (default) or local SSE on port 8000."""

from __future__ import annotations

import argparse
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

import clinical_tools as _clinical_tools

_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False, destructive_hint=False)
server = MCPServer(
    name="clinictools-mcp",
    title="ClinicTools MCP",
    description="Детерминированный учебный набор клинических калькуляторов с разбором компонентов и источниками.",
    version="1.0.0",
    instructions=(
        "Используйте инструменты только как справочные калькуляторы. Сначала при необходимости вызовите "
        "list_calculators. Входные данные пациента не сохраняются. Результат не является диагнозом "
        "или назначением лечения; проверяйте методику и клинический контекст."
    ),
    log_level="WARNING",
)


def _run(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@server.tool(
    title="Список калькуляторов",
    description="Каталог клинических инструментов, категорий, единиц, популяций, ограничений и источников.",
    annotations=_READ_ONLY,
)
def list_calculators() -> dict:
    return _clinical_tools.list_calculators()


@server.tool(
    title="Индекс массы тела (BMI)",
    description="Рассчитать BMI для взрослого по массе в кг, росту в см и возрасту. Возвращает категорию WHO и ограничения.",
    annotations=_READ_ONLY,
)
def calculate_bmi(
    weight_kg: Annotated[float, Field(title="Масса тела, кг", strict=True, ge=20, le=500, description="Масса тела, килограммы")],
    height_cm: Annotated[float, Field(title="Рост, см", strict=True, ge=80, le=250, description="Рост, сантиметры")],
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120, description="Возраст взрослого пациента, полных лет")],
) -> dict:
    return _run(_clinical_tools.calculate_bmi, weight_kg, height_cm, age_years)


@server.tool(
    title="Расчётная СКФ CKD-EPI 2021",
    description="Рассчитать eGFR race-free CKD-EPI 2021 из сывороточного креатинина, возраста, коэффициента пола и единиц измерения.",
    annotations=_READ_ONLY,
)
def calculate_egfr_ckd_epi_2021(
    serum_creatinine: Annotated[float, Field(title="Креатинин сыворотки", strict=True, ge=0.1, le=5000, description="Креатинин; единицу задаёт creatinine_unit")],
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120, description="Возраст, полных лет")],
    sex_factor: Annotated[Literal["female", "male"], Field(title="Коэффициент пола в уравнении", description="Коэффициент исходного уравнения CKD-EPI 2021")],
    creatinine_unit: Annotated[Literal["umol/L", "mg/dL"], Field(title="Единица креатинина", description="Единица сывороточного креатинина")] = "umol/L",
) -> dict:
    return _run(_clinical_tools.calculate_egfr_ckd_epi_2021, serum_creatinine, age_years, sex_factor, creatinine_unit)


@server.tool(
    title="Шкала комы Глазго (GCS)",
    description="Сложить компоненты E (1–4), V (1–5), M (1–6); отдельно вернуть компоненты и предупреждение о помехах.",
    annotations=_READ_ONLY,
)
def calculate_gcs(
    eye_response: Annotated[int, Field(title="Открывание глаз (E)", strict=True, ge=1, le=4, description="Открывание глаз E: от 1 до 4")],
    verbal_response: Annotated[int, Field(title="Речевая реакция (V)", strict=True, ge=1, le=5, description="Речевая реакция V: от 1 до 5")],
    motor_response: Annotated[int, Field(title="Двигательная реакция (M)", strict=True, ge=1, le=6, description="Двигательная реакция M: от 1 до 6")],
    confounders_present: Annotated[bool, Field(title="Есть помехи оценке", strict=True, description="Есть ли помехи оценке: например, седация или интубация")],
) -> dict:
    return _run(_clinical_tools.calculate_gcs, eye_response, verbal_response, motor_response, confounders_present)


@server.tool(
    title="Быстрая шкала qSOFA",
    description="Для взрослых с подозрением на инфекцию: 1 балл за RR ≥22, SBP ≤100 и новое изменение сознания.",
    annotations=_READ_ONLY,
)
def calculate_qsofa(
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120, description="Возраст взрослого пациента, полных лет")],
    respiratory_rate: Annotated[int, Field(title="Частота дыхания, /мин", strict=True, ge=1, le=100, description="Частота дыхания, вдохов в минуту")],
    systolic_bp_mm_hg: Annotated[int, Field(title="Систолическое АД, мм рт. ст.", strict=True, ge=30, le=300, description="Систолическое артериальное давление, мм рт. ст.")],
    altered_mentation: Annotated[bool, Field(title="Новое изменение сознания", strict=True, description="Новое изменение уровня сознания относительно исходного состояния")],
) -> dict:
    return _run(_clinical_tools.calculate_qsofa, age_years, respiratory_rate, systolic_bp_mm_hg, altered_mentation)


@server.tool(
    title="Шкала NEWS2",
    description="Рассчитать NEWS2 по семи компонентам; Scale 2 требует явного подтверждения клинициста.",
    annotations=_READ_ONLY,
)
def calculate_news2(
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=16, le=120, description="Возраст, полных лет")],
    respiratory_rate: Annotated[int, Field(title="Частота дыхания, /мин", strict=True, ge=1, le=100, description="Частота дыхания, вдохов в минуту")],
    spo2_percent: Annotated[int, Field(title="SpO₂, %", strict=True, ge=0, le=100, description="Периферическая сатурация, проценты")],
    systolic_bp_mm_hg: Annotated[int, Field(title="Систолическое АД, мм рт. ст.", strict=True, ge=30, le=300, description="Систолическое давление, мм рт. ст.")],
    heart_rate_bpm: Annotated[int, Field(title="ЧСС, уд/мин", strict=True, ge=20, le=300, description="Пульс, ударов в минуту")],
    consciousness: Annotated[Literal["alert", "new_confusion", "voice", "pain", "unresponsive"], Field(title="Уровень сознания", description="Сознание: alert / new_confusion / voice / pain / unresponsive")],
    supplemental_oxygen: Annotated[bool, Field(title="Дополнительный кислород", strict=True, description="Получает ли пациент дополнительный кислород")],
    temperature_c: Annotated[float, Field(title="Температура, °C", strict=True, ge=25, le=45, description="Температура в градусах Цельсия")],
    spo2_scale: Annotated[Literal["scale_1", "scale_2"], Field(title="Шкала SpO₂", description="Шкала SpO₂; Scale 2 только при клиническом назначении")] = "scale_1",
    scale2_authorized: Annotated[bool, Field(title="Scale 2 подтверждена клиницистом", strict=True, description="Подтверждение применения Scale 2 квалифицированным клиницистом")] = False,
) -> dict:
    return _run(
        _clinical_tools.calculate_news2,
        age_years,
        respiratory_rate,
        spo2_percent,
        systolic_bp_mm_hg,
        heart_rate_bpm,
        consciousness,
        supplemental_oxygen,
        temperature_c,
        spo2_scale,
        scale2_authorized,
    )


@server.tool(
    title="CHA₂DS₂-VASc / CHA₂DS₂-VA",
    description="Посчитать оба варианта компонентов риска тромбоэмболии при фибрилляции предсердий; не назначает антикоагулянт.",
    annotations=_READ_ONLY,
)
def calculate_cha2ds2_vasc_va(
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120, description="Возраст, полных лет")],
    female_sex_category: Annotated[bool, Field(title="Женская категория для CHA₂DS₂-VASc", strict=True, description="Женская категория пола для CHA₂DS₂-VASc; не используется в CHA₂DS₂-VA")],
    heart_failure: Annotated[bool, Field(title="Сердечная недостаточность", strict=True, description="Сердечная недостаточность или дисфункция ЛЖ")],
    hypertension: Annotated[bool, Field(title="Артериальная гипертензия", strict=True, description="Артериальная гипертензия")],
    diabetes: Annotated[bool, Field(title="Сахарный диабет", strict=True, description="Сахарный диабет")],
    prior_stroke_tia_thromboembolism: Annotated[bool, Field(title="Инсульт / ТИА / тромбоэмболия в анамнезе", strict=True, description="Инсульт, ТИА или тромбоэмболия в анамнезе")],
    vascular_disease: Annotated[bool, Field(title="Сосудистое заболевание", strict=True, description="Сосудистое заболевание в определении шкалы")],
) -> dict:
    return _run(
        _clinical_tools.calculate_cha2ds2_vasc_va,
        age_years,
        female_sex_category,
        heart_failure,
        hypertension,
        diabetes,
        prior_stroke_tia_thromboembolism,
        vascular_disease,
    )


@server.tool(
    title="Шкала CURB-65",
    description="Суммирует пять критериев CURB-65 при внебольничной пневмонии; не определяет место лечения.",
    annotations=_READ_ONLY,
)
def calculate_curb65(
    confusion: Annotated[bool, Field(title="Новое спутанное сознание", strict=True)],
    urea_mmol_l: Annotated[float, Field(title="Мочевина, ммоль/л", strict=True, ge=0, le=100)],
    respiratory_rate: Annotated[int, Field(title="Частота дыхания, /мин", strict=True, ge=1, le=100)],
    systolic_bp_mm_hg: Annotated[int, Field(title="Систолическое АД, мм рт. ст.", strict=True, ge=30, le=300)],
    diastolic_bp_mm_hg: Annotated[int, Field(title="Диастолическое АД, мм рт. ст.", strict=True, ge=20, le=200)],
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120)],
) -> dict:
    return _run(_clinical_tools.calculate_curb65, confusion, urea_mmol_l, respiratory_rate,
                systolic_bp_mm_hg, diastolic_bp_mm_hg, age_years)


@server.tool(
    title="Шкала Wells для ТГВ",
    description="Рассчитывает двухуровневую клиническую шкалу Wells для тромбоза глубоких вен; диагноз не устанавливает.",
    annotations=_READ_ONLY,
)
def calculate_wells_dvt(
    active_cancer: Annotated[bool, Field(title="Активное онкологическое заболевание", strict=True)],
    paralysis_or_immobilization: Annotated[bool, Field(title="Парез или иммобилизация", strict=True)],
    bedridden_or_recent_surgery: Annotated[bool, Field(title="Постельный режим или недавняя операция", strict=True)],
    localized_deep_vein_tenderness: Annotated[bool, Field(title="Болезненность по ходу глубоких вен", strict=True)],
    entire_leg_swollen: Annotated[bool, Field(title="Отёк всей ноги", strict=True)],
    calf_difference_cm: Annotated[float, Field(title="Разница окружности голеней, см", strict=True, ge=0, le=50)],
    pitting_edema: Annotated[bool, Field(title="Ямочный отёк симптомной ноги", strict=True)],
    collateral_superficial_veins: Annotated[bool, Field(title="Коллатеральные поверхностные вены", strict=True)],
    previous_dvt: Annotated[bool, Field(title="ТГВ в анамнезе", strict=True)],
    alternative_diagnosis_at_least_as_likely: Annotated[bool, Field(title="Альтернативный диагноз не менее вероятен", strict=True)],
) -> dict:
    return _run(_clinical_tools.calculate_wells_dvt, active_cancer, paralysis_or_immobilization,
                bedridden_or_recent_surgery, localized_deep_vein_tenderness, entire_leg_swollen,
                calf_difference_cm, pitting_edema, collateral_superficial_veins, previous_dvt,
                alternative_diagnosis_at_least_as_likely)


@server.tool(
    title="Шкала HAS-BLED",
    description="Суммирует модифицируемые и немодифицируемые факторы HAS-BLED; балл не является решением об отмене антикоагуляции.",
    annotations=_READ_ONLY,
)
def calculate_has_bled(
    systolic_bp_mm_hg: Annotated[int, Field(title="Систолическое АД, мм рт. ст.", strict=True, ge=30, le=300)],
    abnormal_renal_function: Annotated[bool, Field(title="Нарушение функции почек", strict=True)],
    abnormal_liver_function: Annotated[bool, Field(title="Нарушение функции печени", strict=True)],
    prior_stroke: Annotated[bool, Field(title="Инсульт в анамнезе", strict=True)],
    prior_bleeding_or_predisposition: Annotated[bool, Field(title="Кровотечение в анамнезе или предрасположенность", strict=True)],
    labile_inr: Annotated[bool, Field(title="Лабильное МНО", strict=True)],
    age_years: Annotated[int, Field(title="Возраст, лет", strict=True, ge=18, le=120)],
    antiplatelet_or_nsaid_use: Annotated[bool, Field(title="Антиагреганты или НПВП", strict=True)],
    alcohol_excess: Annotated[bool, Field(title="Избыточное употребление алкоголя", strict=True)],
) -> dict:
    return _run(_clinical_tools.calculate_has_bled, systolic_bp_mm_hg, abnormal_renal_function,
                abnormal_liver_function, prior_stroke, prior_bleeding_or_predisposition,
                labile_inr, age_years, antiplatelet_or_nsaid_use, alcohol_excess)


def main() -> None:
    parser = argparse.ArgumentParser(description="ClinicTools MCP server")
    parser.add_argument("--transport", choices=("stdio", "sse"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport="sse", host=args.host, port=args.port, sse_path="/sse", message_path="/messages/")


if __name__ == "__main__":
    main()
