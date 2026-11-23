from __future__ import annotations

import math

import pytest

from clinical_tools import (
    calculate_bmi,
    calculate_cha2ds2_vasc_va,
    calculate_curb65,
    calculate_egfr_ckd_epi_2021,
    calculate_gcs,
    calculate_has_bled,
    calculate_news2,
    calculate_qsofa,
    calculate_wells_dvt,
    list_calculators,
)


def test_bmi_calculation_and_adult_warning():
    result = calculate_bmi(70, 175, 32)
    assert result["value"] == 22.9
    assert result["risk_level"] == "low"
    assert any("детям" in warning for warning in result["warnings"])


def test_bmi_category_uses_unrounded_formula_value():
    result = calculate_bmi(63.9, 160, 32)
    assert result["value"] == 25.0
    assert result["components"]["bmi_before_rounding"] < 25
    assert "Референсный диапазон взрослого" in result["interpretation"]


def test_bmi_rejects_boolean_as_numeric_input():
    with pytest.raises(ValueError, match="должно быть числом"):
        calculate_bmi(True, 175, 32)


def test_egfr_ckd_epi_2021_unit_conversion_and_categories():
    umol = calculate_egfr_ckd_epi_2021(88.4, 60, "female", "umol/L")
    mgdl = calculate_egfr_ckd_epi_2021(1.0, 60, "female", "mg/dL")
    assert umol["value"] == mgdl["value"]
    assert umol["components"]["serum_creatinine_mg_dl"] == 1.0
    assert umol["unit"] == "mL/min/1.73 m²"
    assert "не устанавливает диагноз ХБП" in umol["warnings"][0]


def test_egfr_category_uses_pre_rounded_estimate():
    result = calculate_egfr_ckd_epi_2021(0.7578161137, 60, "female", "mg/dL")
    assert result["value"] == 90.0
    assert result["components"]["egfr_before_rounding"] < 90
    assert result["interpretation"] == "G2 (60–89)"


def test_egfr_has_no_race_input_and_rejects_unit_mismatch():
    with pytest.raises(ValueError, match="не выше 50"):
        calculate_egfr_ckd_epi_2021(88.4, 60, "female", "mg/dL")
    with pytest.raises(ValueError, match="коэффициент"):
        calculate_egfr_ckd_epi_2021(90, 60, "unknown", "umol/L")  # type: ignore[arg-type]


def test_gcs_keeps_component_breakdown_and_flags_confounders():
    normal = calculate_gcs(4, 5, 6)
    assert normal["value"] == 15
    assert normal["components"] == {"E": 4, "V": 5, "M": 6, "confounders_present": False}
    confounded = calculate_gcs(3, 4, 5, True)
    assert confounded["value"] == 12
    assert confounded["risk_level"] == "attention"
    assert any("помехи" in warning for warning in confounded["warnings"])


def test_qsofa_inclusive_thresholds_and_caveat():
    result = calculate_qsofa(45, 22, 100, False)
    assert result["value"] == 2
    assert result["risk_level"] == "high"
    assert result["components"]["criteria"] == {
        "respiratory_rate_ge_22": 1,
        "systolic_bp_le_100": 1,
        "altered_mentation": 0,
    }
    assert "не диагноз" in result["warnings"][0]


def test_news2_normal_and_single_red_score():
    normal = calculate_news2(
        age_years=40,
        respiratory_rate=16,
        spo2_percent=98,
        systolic_bp_mm_hg=120,
        heart_rate_bpm=75,
        consciousness="alert",
        supplemental_oxygen=False,
        temperature_c=37.0,
    )
    assert normal["value"] == 0
    assert normal["risk_level"] == "low"

    red = calculate_news2(
        age_years=40,
        respiratory_rate=8,
        spo2_percent=96,
        systolic_bp_mm_hg=120,
        heart_rate_bpm=75,
        consciousness="alert",
        supplemental_oxygen=False,
        temperature_c=37.0,
    )
    assert red["value"] == 3
    assert red["risk_level"] == "single_red"
    assert red["components"]["single_red_parameter"] is True


def test_news2_scale_2_requires_clinician_authorization():
    with pytest.raises(ValueError, match="только при подтверждённом"):
        calculate_news2(
            age_years=70,
            respiratory_rate=18,
            spo2_percent=90,
            systolic_bp_mm_hg=120,
            heart_rate_bpm=80,
            consciousness="alert",
            supplemental_oxygen=False,
            temperature_c=37.0,
            spo2_scale="scale_2",
        )
    allowed = calculate_news2(
        age_years=70,
        respiratory_rate=18,
        spo2_percent=90,
        systolic_bp_mm_hg=120,
        heart_rate_bpm=80,
        consciousness="alert",
        supplemental_oxygen=False,
        temperature_c=37.0,
        spo2_scale="scale_2",
        scale2_authorized=True,
    )
    assert allowed["components"]["parameter_scores"]["oxygen_saturation"] == 0


@pytest.mark.parametrize(
    ("field", "value", "component", "expected", "extra"),
    [
        ("respiratory_rate", 8, "respiratory_rate", 3, {}),
        ("respiratory_rate", 9, "respiratory_rate", 1, {}),
        ("respiratory_rate", 11, "respiratory_rate", 1, {}),
        ("respiratory_rate", 12, "respiratory_rate", 0, {}),
        ("respiratory_rate", 20, "respiratory_rate", 0, {}),
        ("respiratory_rate", 21, "respiratory_rate", 2, {}),
        ("respiratory_rate", 24, "respiratory_rate", 2, {}),
        ("respiratory_rate", 25, "respiratory_rate", 3, {}),
        ("spo2_percent", 91, "oxygen_saturation", 3, {}),
        ("spo2_percent", 92, "oxygen_saturation", 2, {}),
        ("spo2_percent", 93, "oxygen_saturation", 2, {}),
        ("spo2_percent", 94, "oxygen_saturation", 1, {}),
        ("spo2_percent", 95, "oxygen_saturation", 1, {}),
        ("spo2_percent", 96, "oxygen_saturation", 0, {}),
        ("spo2_percent", 83, "oxygen_saturation", 3, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 84, "oxygen_saturation", 2, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 85, "oxygen_saturation", 2, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 86, "oxygen_saturation", 1, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 87, "oxygen_saturation", 1, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 88, "oxygen_saturation", 0, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 92, "oxygen_saturation", 0, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 93, "oxygen_saturation", 0, {"spo2_scale": "scale_2", "scale2_authorized": True}),
        ("spo2_percent", 93, "oxygen_saturation", 1, {"spo2_scale": "scale_2", "scale2_authorized": True, "supplemental_oxygen": True}),
        ("spo2_percent", 94, "oxygen_saturation", 1, {"spo2_scale": "scale_2", "scale2_authorized": True, "supplemental_oxygen": True}),
        ("spo2_percent", 95, "oxygen_saturation", 2, {"spo2_scale": "scale_2", "scale2_authorized": True, "supplemental_oxygen": True}),
        ("spo2_percent", 96, "oxygen_saturation", 2, {"spo2_scale": "scale_2", "scale2_authorized": True, "supplemental_oxygen": True}),
        ("spo2_percent", 97, "oxygen_saturation", 3, {"spo2_scale": "scale_2", "scale2_authorized": True, "supplemental_oxygen": True}),
        ("systolic_bp_mm_hg", 90, "systolic_blood_pressure", 3, {}),
        ("systolic_bp_mm_hg", 91, "systolic_blood_pressure", 2, {}),
        ("systolic_bp_mm_hg", 100, "systolic_blood_pressure", 2, {}),
        ("systolic_bp_mm_hg", 101, "systolic_blood_pressure", 1, {}),
        ("systolic_bp_mm_hg", 110, "systolic_blood_pressure", 1, {}),
        ("systolic_bp_mm_hg", 111, "systolic_blood_pressure", 0, {}),
        ("systolic_bp_mm_hg", 219, "systolic_blood_pressure", 0, {}),
        ("systolic_bp_mm_hg", 220, "systolic_blood_pressure", 3, {}),
        ("heart_rate_bpm", 40, "heart_rate", 3, {}),
        ("heart_rate_bpm", 41, "heart_rate", 1, {}),
        ("heart_rate_bpm", 50, "heart_rate", 1, {}),
        ("heart_rate_bpm", 51, "heart_rate", 0, {}),
        ("heart_rate_bpm", 90, "heart_rate", 0, {}),
        ("heart_rate_bpm", 91, "heart_rate", 1, {}),
        ("heart_rate_bpm", 110, "heart_rate", 1, {}),
        ("heart_rate_bpm", 111, "heart_rate", 2, {}),
        ("heart_rate_bpm", 130, "heart_rate", 2, {}),
        ("heart_rate_bpm", 131, "heart_rate", 3, {}),
        ("temperature_c", 35.0, "temperature", 3, {}),
        ("temperature_c", 35.1, "temperature", 1, {}),
        ("temperature_c", 36.0, "temperature", 1, {}),
        ("temperature_c", 36.1, "temperature", 0, {}),
        ("temperature_c", 38.0, "temperature", 0, {}),
        ("temperature_c", 38.1, "temperature", 1, {}),
        ("temperature_c", 39.0, "temperature", 1, {}),
        ("temperature_c", 39.1, "temperature", 2, {}),
        ("consciousness", "new_confusion", "consciousness_or_new_confusion", 3, {}),
        ("supplemental_oxygen", True, "supplemental_oxygen", 2, {}),
    ],
)
def test_news2_parameter_score_boundaries(field, value, component, expected, extra):
    inputs = {
        "age_years": 40,
        "respiratory_rate": 16,
        "spo2_percent": 98,
        "systolic_bp_mm_hg": 120,
        "heart_rate_bpm": 75,
        "consciousness": "alert",
        "supplemental_oxygen": False,
        "temperature_c": 37.0,
    }
    inputs.update(extra)
    inputs[field] = value
    result = calculate_news2(**inputs)
    assert result["components"]["parameter_scores"][component] == expected


def test_cha2ds2_returns_va_and_vasc_without_prescribing():
    result = calculate_cha2ds2_vasc_va(
        age_years=75,
        female_sex_category=True,
        heart_failure=True,
        hypertension=True,
        diabetes=True,
        prior_stroke_tia_thromboembolism=True,
        vascular_disease=True,
    )
    assert result["value"] == {"CHA2DS2-VA": 8, "CHA2DS2-VASc": 9}
    assert result["risk_level"] == "neutral"
    assert "не является рекомендацией" in result["warnings"][1]


def test_catalog_contains_nine_tools_and_primary_references():
    catalog = list_calculators()
    assert len(catalog["calculators"]) == 9
    assert all(item["reference"]["url"].startswith("https://") for item in catalog["calculators"])
    assert "Не ставит диагноз" in catalog["policy"]["clinical_use"]


def test_curb65_scores_five_independent_criteria_and_validates_inputs():
    result = calculate_curb65(True, 7.1, 30, 89, 60, 65)
    assert result["value"] == 5
    assert sum(result["components"]["points_by_criterion"].values()) == 5
    assert "не определяет автоматически место лечения" in result["warnings"][0]
    with pytest.raises(ValueError):
        calculate_curb65(False, -1, 20, 120, 80, 30)


def test_wells_dvt_uses_two_level_threshold_and_alternative_diagnosis_minus_two():
    result = calculate_wells_dvt(True, True, False, False, False, 3.0, False, False, False, False)
    assert result["value"] == 3
    assert result["components"]["two_level_category"] == "ТГВ вероятен"
    reduced = calculate_wells_dvt(False, False, False, False, False, 0, False, False, False, True)
    assert reduced["value"] == -2
    assert reduced["components"]["two_level_category"] == "ТГВ маловероятен"


def test_has_bled_counts_factors_and_warns_against_using_score_to_stop_treatment():
    result = calculate_has_bled(161, True, False, True, False, False, 66, True, True)
    assert result["value"] == 6
    assert result["components"]["points_by_factor"]["age_over_65"] == 1
    assert "не должны использоваться самостоятельно" in result["warnings"][0]


def test_all_news2_scores_are_finite_and_within_expected_range():
    result = calculate_news2(30, 30, 80, 50, 140, "unresponsive", True, 40.0)
    assert isinstance(result["value"], int)
    assert 0 <= result["value"] <= 20
    assert math.isfinite(result["components"]["inputs"]["temperature_c"])
