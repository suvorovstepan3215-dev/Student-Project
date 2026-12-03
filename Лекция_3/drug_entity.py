"""Curated drug entity resolver for navigation and MCP tools.

The dictionary is intentionally small, explicit and provenance-labeled.
It is NOT exhaustive and NOT a prescribing/interaction database.
"""

from __future__ import annotations

import re
from typing import Any

CURATED_DRUGS: list[dict[str, Any]] = [
    {"mnn": "metformin", "mnn_ru": "метформин", "atc": "A10BA02", "drug_class": "Бигуаниды", "synonyms": ["metformin", "метформин", "glucophage", "глюкофаж", "siofor", "сиофор", "formetin", "форметин"]},
    {"mnn": "semaglutide", "mnn_ru": "семаглутид", "atc": "A10BJ06", "drug_class": "Агонисты рецептора GLP-1", "synonyms": ["semaglutide", "семаглутид", "ozempic", "оземпик", "rybelsus", "рибелсус", "wegovy", "вегови"]},
    {"mnn": "empagliflozin", "mnn_ru": "эмпаглифлозин", "atc": "A10BK03", "drug_class": "Ингибиторы SGLT2", "synonyms": ["empagliflozin", "эмпаглифлозин", "jardiance", "джардинс"]},
    {"mnn": "dapagliflozin", "mnn_ru": "дапаглифлозин", "atc": "A10BK01", "drug_class": "Ингибиторы SGLT2", "synonyms": ["dapagliflozin", "дапаглифлозин", "forxiga", "форсига"]},
    {"mnn": "insulin glargine", "mnn_ru": "инсулин гларгин", "atc": "A10AE04", "drug_class": "Инсулины длительного действия", "synonyms": ["insulin glargine", "инсулин гларгин", "lantus", "лантус", "toujeo", "туджео"]},
    {"mnn": "insulin aspart", "mnn_ru": "инсулин аспарт", "atc": "A10AB05", "drug_class": "Инсулины ультракороткого действия", "synonyms": ["insulin aspart", "инсулин аспарт", "novorapid", "новорапид"]},
    {"mnn": "sitagliptin", "mnn_ru": "ситаглиптин", "atc": "A10BH01", "drug_class": "Ингибиторы ДПП-4", "synonyms": ["sitagliptin", "ситаглиптин", "januvia", "янувия"]},
    {"mnn": "gliclazide", "mnn_ru": "гликлазид", "atc": "A10BB09", "drug_class": "Производные сульфонилмочевины", "synonyms": ["gliclazide", "гликлазид", "diabeton", "диабетон"]},
    {"mnn": "amlodipine", "mnn_ru": "амлодипин", "atc": "C08CA01", "drug_class": "Блокаторы кальциевых каналов, дигидропиридины", "synonyms": ["amlodipine", "амлодипин", "norvasc", "норваск"]},
    {"mnn": "losartan", "mnn_ru": "лозартан", "atc": "C09CA01", "drug_class": "БРА II", "synonyms": ["losartan", "лозартан", "cozaar", "козаар"]},
    {"mnn": "valsartan", "mnn_ru": "валсартан", "atc": "C09CA03", "drug_class": "БРА II", "synonyms": ["valsartan", "валсартан", "diovan", "диован"]},
    {"mnn": "perindopril", "mnn_ru": "периндоприл", "atc": "C09AA04", "drug_class": "Ингибиторы АПФ", "synonyms": ["perindopril", "периндоприл", "prestarium", "престариум"]},
    {"mnn": "enalapril", "mnn_ru": "эналаприл", "atc": "C09AA02", "drug_class": "Ингибиторы АПФ", "synonyms": ["enalapril", "эналаприл", "enap", "энап"]},
    {"mnn": "bisoprolol", "mnn_ru": "бисопролол", "atc": "C07AB07", "drug_class": "Бета-адреноблокаторы селективные", "synonyms": ["bisoprolol", "бисопролол", "concor", "конкор"]},
    {"mnn": "carvedilol", "mnn_ru": "карведилол", "atc": "C07AG02", "drug_class": "Альфа- и бета-адреноблокаторы", "synonyms": ["carvedilol", "карведилол", "dilatrend", "дилатренд"]},
    {"mnn": "atorvastatin", "mnn_ru": "аторвастатин", "atc": "C10AA05", "drug_class": "Статины", "synonyms": ["atorvastatin", "аторвастатин", "lipitor", "липитор"]},
    {"mnn": "rosuvastatin", "mnn_ru": "розувастатин", "atc": "C10AA07", "drug_class": "Статины", "synonyms": ["rosuvastatin", "розувастатин", "crestor", "крестор"]},
    {"mnn": "simvastatin", "mnn_ru": "симвастатин", "atc": "C10AA01", "drug_class": "Статины", "synonyms": ["simvastatin", "симвастатин", "zocor", "зокор"]},
    {"mnn": "acetylsalicylic acid", "mnn_ru": "ацетилсалициловая кислота", "atc": "B01AC06", "drug_class": "Антиагреганты", "synonyms": ["acetylsalicylic acid", "aspirin", "аспирин", "ацетилсалициловая кислота", "аск", "cardiomagnyl", "кардиомагнил"]},
    {"mnn": "clopidogrel", "mnn_ru": "клопидогрел", "atc": "B01AC04", "drug_class": "Антиагреганты", "synonyms": ["clopidogrel", "клопидогрел", "plavix", "плавикс"]},
    {"mnn": "apixaban", "mnn_ru": "апиксабан", "atc": "B01AF02", "drug_class": "Прямые ингибиторы фактора Xa", "synonyms": ["apixaban", "апиксабан", "eliquis", "эликвис"]},
    {"mnn": "rivaroxaban", "mnn_ru": "ривароксабан", "atc": "B01AF01", "drug_class": "Прямые ингибиторы фактора Xa", "synonyms": ["rivaroxaban", "ривароксабан", "xarelto", "ксарелто"]},
    {"mnn": "warfarin", "mnn_ru": "варфарин", "atc": "B01AA03", "drug_class": "Антагонисты витамина K", "synonyms": ["warfarin", "варфарин", "warfarex", "варфарекс"]},
    {"mnn": "heparin sodium", "mnn_ru": "гепарин натрия", "atc": "B01AB01", "drug_class": "Гепарины", "synonyms": ["heparin", "гепарин", "heparin sodium", "гепарин натрия"]},
    {"mnn": "enoxaparin sodium", "mnn_ru": "эноксапарин натрия", "atc": "B01AB05", "drug_class": "Низкомолекулярные гепарины", "synonyms": ["enoxaparin", "эноксапарин", "clexane", "клексан"]},
    {"mnn": "furosemide", "mnn_ru": "фуросемид", "atc": "C03CA01", "drug_class": "Петлевые диуретики", "synonyms": ["furosemide", "фуросемид", "lasix", "лазикс"]},
    {"mnn": "spironolactone", "mnn_ru": "спиронолактон", "atc": "C03DA01", "drug_class": "Калийсберегающие диуретики", "synonyms": ["spironolactone", "спиронолактон", "veroshpiron", "верошпирон"]},
    {"mnn": "hydrochlorothiazide", "mnn_ru": "гидрохлоротиазид", "atc": "C03AA03", "drug_class": "Тиазидные диуретики", "synonyms": ["hydrochlorothiazide", "гидрохлоротиазид", "hypothiazid", "гипотиазид"]},
    {"mnn": "indapamide", "mnn_ru": "индапамид", "atc": "C03BA11", "drug_class": "Тиазидоподобные диуретики", "synonyms": ["indapamide", "индапамид", "arifon", "арифон"]},
    {"mnn": "amoxicillin", "mnn_ru": "амоксициллин", "atc": "J01CA04", "drug_class": "Пенициллины широкого спектра", "synonyms": ["amoxicillin", "амоксициллин", "amoxil", "амоксил"]},
    {"mnn": "amoxicillin/clavulanic acid", "mnn_ru": "амоксициллин+клавулановая кислота", "atc": "J01CR02", "drug_class": "Пенициллины + ингибиторы бета-лактамаз", "synonyms": ["amoxicillin clavulanic acid", "amoxicillin/clavulanate", "амоксициллин клавулановая кислота", "augmentin", "аугментин", "amoxiclav", "амоксиклав"]},
    {"mnn": "azithromycin", "mnn_ru": "азитромицин", "atc": "J01FA10", "drug_class": "Макролиды", "synonyms": ["azithromycin", "азитромицин", "sumamed", "сумамед"]},
    {"mnn": "ceftriaxone", "mnn_ru": "цефтриаксон", "atc": "J01DD04", "drug_class": "Цефалоспорины III поколения", "synonyms": ["ceftriaxone", "цефтриаксон", "rocephin", "роцефин"]},
    {"mnn": "levofloxacin", "mnn_ru": "левофлоксацин", "atc": "J01MA12", "drug_class": "Фторхинолоны", "synonyms": ["levofloxacin", "левофлоксацин", "tavanic", "таваник"]},
    {"mnn": "ciprofloxacin", "mnn_ru": "ципрофлоксацин", "atc": "J01MA02", "drug_class": "Фторхинолоны", "synonyms": ["ciprofloxacin", "ципрофлоксацин", "ciprolet", "ципролет"]},
    {"mnn": "omeprazole", "mnn_ru": "омепразол", "atc": "A02BC01", "drug_class": "Ингибиторы протонного насоса", "synonyms": ["omeprazole", "омепразол", "omez", "омез"]},
    {"mnn": "pantoprazole", "mnn_ru": "пантопразол", "atc": "A02BC02", "drug_class": "Ингибиторы протонного насоса", "synonyms": ["pantoprazole", "пантопразол", "nolpaza", "нольпаза"]},
    {"mnn": "paracetamol", "mnn_ru": "парацетамол", "atc": "N02BE01", "drug_class": "Анальгетики-антипиретики", "synonyms": ["paracetamol", "acetaminophen", "парацетамол", "panadol", "панадол"]},
    {"mnn": "ibuprofen", "mnn_ru": "ибупрофен", "atc": "M01AE01", "drug_class": "НПВС", "synonyms": ["ibuprofen", "ибупрофен", "nurofen", "нурофен"]},
    {"mnn": "diclofenac", "mnn_ru": "диклофенак", "atc": "M01AB05", "drug_class": "НПВС", "synonyms": ["diclofenac", "диклофенак", "voltaren", "вольтарен"]},
    {"mnn": "prednisolone", "mnn_ru": "преднизолон", "atc": "H02AB06", "drug_class": "Глюкокортикостероиды", "synonyms": ["prednisolone", "преднизолон"]},
    {"mnn": "dexamethasone", "mnn_ru": "дексаметазон", "atc": "H02AB02", "drug_class": "Глюкокортикостероиды", "synonyms": ["dexamethasone", "дексаметазон", "dexamed", "дексамед"]},
    {"mnn": "levothyroxine sodium", "mnn_ru": "левотироксин натрия", "atc": "H03AA01", "drug_class": "Гормоны щитовидной железы", "synonyms": ["levothyroxine", "левотироксин", "l-thyroxine", "эутирокс", "euthyrox"]},
    {"mnn": "salbutamol", "mnn_ru": "сальбутамол", "atc": "R03AC02", "drug_class": "Бета2-агонисты короткого действия", "synonyms": ["salbutamol", "albuterol", "сальбутамол", "ventolin", "вентолин"]},
    {"mnn": "budesonide", "mnn_ru": "будесонид", "atc": "R03BA02", "drug_class": "Ингаляционные глюкокортикостероиды", "synonyms": ["budesonide", "будесонид", "pulmicort", "пульмикорт"]},
    {"mnn": "mometasone", "mnn_ru": "мометазон", "atc": "R01AD09", "drug_class": "Глюкокортикостероиды для местного применения", "synonyms": ["mometasone", "мометазон", "nasonex", "назонекс"]},
    {"mnn": "sertraline", "mnn_ru": "сертралин", "atc": "N06AB06", "drug_class": "СИОЗС", "synonyms": ["sertraline", "сертралин", "zoloft", "золофт"]},
    {"mnn": "amitriptyline", "mnn_ru": "амитриптилин", "atc": "N06AA09", "drug_class": "Трициклические антидепрессанты", "synonyms": ["amitriptyline", "амитриптилин"]},
]


def _norm(value: str) -> str:
    value = str(value or "").casefold().replace("ё", "е").strip()
    value = re.sub(r"[^\w\s+/.-]+", " ", value, flags=re.UNICODE)
    value = re.sub(r"\s+", " ", value).strip()
    return value


_INDEX: dict[str, dict[str, Any]] = {}
for _entry in CURATED_DRUGS:
    for _syn in [_entry["mnn"], _entry.get("mnn_ru", ""), *_entry.get("synonyms", [])]:
        key = _norm(_syn)
        if key:
            _INDEX.setdefault(key, _entry)


# Русские падежные окончания. Врач пишет «влияние метформина», а не «метформин»:
# без этого словарь не узнавал препарат в косвенном падеже, и запрос уходил в
# PubMed как целая русская фраза — то есть заведомо без результатов.
_RU_ENDINGS = ("ами", "ями", "ов", "ев", "ой", "ей", "ом", "ем", "ах", "ях", "а", "я", "у", "ю", "е", "и", "ы")


def _ru_forms(word: str) -> list[str]:
    """Формы русского слова для поиска: исходная и с падежными окончаниями.

    Это не морфология, а короткий список окончаний: он нужен, чтобы узнать
    препарат в тексте вопроса, а не чтобы склонять произвольные слова.
    """
    value = _norm(word)
    if not value or not re.fullmatch(r"[а-я\- ]+", value):
        return [value] if value else []
    forms = [value]
    stem = value
    for ending in _RU_ENDINGS:
        if value.endswith(ending) and len(value) - len(ending) >= 4:
            stem = value[: -len(ending)]
            break
    for ending in _RU_ENDINGS:
        candidate = stem + ending
        if candidate not in forms:
            forms.append(candidate)
    return forms


def resolve_drug_entity(name: str) -> dict[str, Any]:
    """Resolve a drug name/synonym to a curated entity record.

    Returns a structured dict suitable for MCP/agent use. The dictionary is
    curated and not exhaustive; unresolved names are returned as unknown with
    explicit notes.
    """
    raw = str(name or "").strip()
    key = _norm(raw)
    if not key:
        return {
            "query": raw,
            "resolved": False,
            "canonical_mnn": "",
            "canonical_mnn_ru": "",
            "atc": "",
            "drug_class": "",
            "synonyms": [],
            "match_type": "empty",
            "provenance": "curated_local_dictionary",
            "not_exhaustive": True,
            "notes": ["Пустой запрос."],
        }
    entry = _INDEX.get(key)
    if entry is None:
        for form in _ru_forms(raw):
            entry = _INDEX.get(form)
            if entry is not None:
                break
    if entry is None:
        # try partial match: query contained in synonym or vice versa
        for syn_key, candidate in _INDEX.items():
            if key == syn_key or (len(key) >= 4 and (key in syn_key or syn_key in key)):
                entry = candidate
                break
    if entry is None:
        return {
            "query": raw,
            "resolved": False,
            "canonical_mnn": raw,
            "canonical_mnn_ru": "",
            "atc": "",
            "drug_class": "",
            "synonyms": [raw],
            "match_type": "unresolved",
            "provenance": "curated_local_dictionary",
            "not_exhaustive": True,
            "notes": [
                "Название не найдено в курируемом словаре синонимов.",
                "Поиск будет выполнен по исходному термину; добавьте МНН/синонимы вручную для лучшего покрытия.",
            ],
        }
    synonyms = list(dict.fromkeys([entry["mnn"], entry.get("mnn_ru", ""), *entry.get("synonyms", [])]))
    synonyms = [s for s in synonyms if str(s).strip()]
    return {
        "query": raw,
        "resolved": True,
        "canonical_mnn": entry["mnn"],
        "canonical_mnn_ru": entry.get("mnn_ru", ""),
        "atc": entry.get("atc", ""),
        "drug_class": entry.get("drug_class", ""),
        "synonyms": synonyms,
        "match_type": "exact" if _norm(entry["mnn"]) == key or key in {_norm(s) for s in entry.get("synonyms", [])} else "partial",
        "provenance": "curated_local_dictionary",
        "not_exhaustive": True,
        "notes": [
            "Словарь курируемый и не исчерпывающий; проверяйте состав/форму/дозировку по первоисточнику.",
            "Торговые названия приведены как распространённые примеры, не как полный реестр.",
        ],
    }


# ---------------------------------------------------------------------------
# Классы и немедикаментозные термины: то, чего не хватало единому словарю.
#
# Врач пишет «агонисты рецепторов ГПП-1», а в PubMed это GLP-1 receptor agonist.
# Без этой таблицы русский вопрос по классу не находит англоязычную литературу —
# поиск возвращает случайные записи, и помощник отвечает «нет данных» там, где
# данные есть. Это не улучшение удобства, а исправление ложноотрицательного ответа.
#
# Термины вне лекарств (витамин D, омега-3, натрий) добавлены по той же причине:
# это частые темы вопросов, и у них нет МНН, поэтому словарь МНН их не покрывал.
# ---------------------------------------------------------------------------
TERM_CLASSES: list[dict[str, Any]] = [
    {"id": "glp1", "label": "Агонисты рецептора GLP-1", "ru": ["агонисты рецепторов гпп-1", "агонисты рецептора гпп-1", "агонист рецепторов гпп-1", "гпп-1", "гпп1", "агонисты гпп-1"], "en": ["glp-1 receptor agonist", "glp-1 receptor agonists", "glp1 agonist", "glp-1"]},
    {"id": "sglt2", "label": "Ингибиторы SGLT2", "ru": ["ингибиторы sglt2", "ингибитор sglt2", "и-глифлозины", "глифлозины"], "en": ["sglt2 inhibitor", "sglt2 inhibitors", "sglt2"]},
    {"id": "dpp4", "label": "Ингибиторы ДПП-4", "ru": ["ингибиторы дпп-4", "ингибитор дпп-4", "дпп-4", "глиптины"], "en": ["dpp-4 inhibitor", "dpp-4 inhibitors", "gliptin"]},
    {"id": "statin", "label": "Статины", "ru": ["статины", "статин"], "en": ["statin", "statins"]},
    {"id": "doac", "label": "Прямые оральные антикоагулянты", "ru": ["прямые оральные антикоагулянты", "поак", "прямые антикоагулянты", "доак"], "en": ["direct oral anticoagulant", "direct oral anticoagulants", "doac", "noac"]},
    {"id": "ppi", "label": "Ингибиторы протонного насоса", "ru": ["ингибиторы протонного насоса", "ипн"], "en": ["proton pump inhibitor", "proton pump inhibitors", "ppi"]},
    {"id": "betablocker", "label": "Бета-адреноблокаторы", "ru": ["бета-адреноблокаторы", "бета-блокаторы", "бета адреноблокаторы"], "en": ["beta-blocker", "beta blocker", "beta-blockers", "beta blockers"]},
    {"id": "acei", "label": "Ингибиторы АПФ", "ru": ["ингибиторы апф", "иапф"], "en": ["ace inhibitor", "ace inhibitors", "acei"]},
    {"id": "arb", "label": "Блокаторы рецепторов ангиотензина II", "ru": ["блокаторы рецепторов ангиотензина", "бра ii", "сартаны"], "en": ["angiotensin receptor blocker", "arb", "sartan"]},
    {"id": "vitamin_d", "label": "Витамин D", "ru": ["витамин d", "витамина d", "витамином d", "витамине d", "колекальциферол"], "en": ["vitamin d", "cholecalciferol", "calcitriol"]},
    {"id": "omega3", "label": "Омега-3 жирные кислоты", "ru": ["омега-3", "омега 3", "омега-3 жирные кислоты"], "en": ["omega-3", "omega 3", "omega-3 fatty acid", "omega-3 fatty acids", "fish oil"]},
    {"id": "sodium", "label": "Натрий пищевой", "ru": ["натрий", "натрия", "поваренная соль", "соль", "ограничение соли"], "en": ["sodium", "salt", "sodium restriction", "dietary sodium"]},
]

# Темы вне лекарств, которые врач пишет по-русски, а литература индексируется
# по-английски. Без этих пар вопрос «влияние метформина на сердечно-сосудистые
# исходы при диабете 2 типа» уходил в PubMed одной русской фразой — и находил
# ровно ноль записей. Список короткий и проверяемый глазами; это не переводчик.
CONDITION_CLASSES: list[dict[str, Any]] = [
    {"id": "t2dm", "label": "Сахарный диабет 2 типа",
     "ru": ["сахарный диабет 2 типа", "сахарного диабета 2 типа", "сахарном диабете 2 типа",
            "диабет 2 типа", "диабета 2 типа", "диабете 2 типа", "сд 2 типа", "сд2", "т2дм"],
     "en": ["type 2 diabetes", "type 2 diabetes mellitus", "diabetes mellitus type 2", "t2dm"]},
    {"id": "t1dm", "label": "Сахарный диабет 1 типа",
     "ru": ["сахарный диабет 1 типа", "сахарного диабета 1 типа", "диабет 1 типа", "сд 1 типа", "сд1"],
     "en": ["type 1 diabetes", "type 1 diabetes mellitus", "t1dm"]},
    {"id": "cvd", "label": "Сердечно-сосудистые исходы",
     "ru": ["сердечно-сосудистые исходы", "сердечно-сосудистых исходов", "сердечно-сосудистые события",
            "сердечно-сосудистых событий", "сердечно-сосудистый риск", "сердечно-сосудистые заболевания",
            "сердечно-сосудистых заболеваний", "кардиоваскулярные события"],
     "en": ["cardiovascular outcomes", "cardiovascular events", "major adverse cardiovascular events",
            "cardiovascular disease", "cardiovascular risk", "mace"]},
    {"id": "ckd", "label": "Хроническая болезнь почек",
     "ru": ["хроническая болезнь почек", "хронической болезни почек", "хбп", "почечная недостаточность",
            "функция почек", "функции почек"],
     "en": ["chronic kidney disease", "ckd", "renal impairment", "kidney function", "renal function"]},
    {"id": "obesity", "label": "Ожирение",
     "ru": ["ожирение", "ожирения", "избыточная масса тела", "снижение веса", "похудение"],
     "en": ["obesity", "weight loss", "body weight"]},
    {"id": "af", "label": "Фибрилляция предсердий",
     "ru": ["фибрилляция предсердий", "фибрилляции предсердий", "мерцательная аритмия"],
     "en": ["atrial fibrillation"]},
    {"id": "hf", "label": "Хроническая сердечная недостаточность",
     "ru": ["хроническая сердечная недостаточность", "сердечная недостаточность", "хсн"],
     "en": ["heart failure", "chronic heart failure"]},
    {"id": "htn", "label": "Артериальная гипертензия",
     "ru": ["артериальная гипертензия", "артериальной гипертензии", "артериальная гипертония",
            "гипертония", "гипертензия", "аг"],
     "en": ["hypertension", "arterial hypertension", "blood pressure"]},
    {"id": "mortality", "label": "Смертность",
     "ru": ["смертность", "смертности", "летальность", "общая смертность"],
     "en": ["mortality", "all-cause mortality", "death"]},
    {"id": "safety", "label": "Нежелательные явления",
     "ru": ["нежелательные явления", "нежелательных явлений", "побочные эффекты", "побочных эффектов",
            "безопасность", "переносимость"],
     "en": ["adverse events", "adverse drug reactions", "safety", "tolerability"]},
]

CLASS_INDEX: dict[str, dict[str, Any]] = {}


def _build_class_index() -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for entry in [*TERM_CLASSES, *CONDITION_CLASSES]:
        for term in [*entry["ru"], *entry["en"], entry["label"]]:
            index[_norm(term)] = entry
    return index


def resolve_term_class(text: str) -> list[dict[str, Any]]:
    """Найти классы препаратов и немедикаментозные термины в свободном тексте.

    Возвращает список классов с каноническим названием и английскими формами —
    именно они подставляются в запрос к PubMed/OpenAlex.
    """
    haystack = _norm(text)
    if not haystack:
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in [*TERM_CLASSES, *CONDITION_CLASSES]:
        if entry["id"] in seen:
            continue
        for term in [*entry["ru"], *entry["en"]]:
            normalized = _norm(term)
            if len(normalized) < 3:
                continue
            if re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", haystack):
                seen.add(entry["id"])
                found.append({**entry, "matched": term})
                break
    return found


def expand_class_terms(text: str, *, limit: int = 8) -> list[str]:
    """Расширить текст запроса английскими формами найденных классов."""
    terms: list[str] = []
    for entry in resolve_term_class(text):
        for value in (entry["label"], *entry["en"]):
            if value and _norm(value) not in {_norm(t) for t in terms}:
                terms.append(value)
    return terms[:limit]


def expand_drug_terms(name: str, *, limit: int = 6) -> list[str]:
    """Return canonical MNN plus a few useful synonyms for search."""
    resolved = resolve_drug_entity(name)
    if not resolved.get("resolved"):
        return [str(name).strip()] if str(name).strip() else []
    # Prefer MNN latin, MNN ru, then a couple of common synonyms
    terms = [resolved["canonical_mnn"]]
    mnn_ru = resolved.get("canonical_mnn_ru", "")
    if mnn_ru:
        terms.append(mnn_ru)
    for syn in resolved.get("synonyms", []):
        if _norm(syn) not in {_norm(t) for t in terms}:
            terms.append(syn)
        if len(terms) >= limit:
            break
    return terms[:limit]


def search_drug_dictionary(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search curated dictionary by substring match for UI/autocomplete."""
    key = _norm(query)
    if not key:
        return []
    results = []
    for entry in CURATED_DRUGS:
        haystack = " ".join([entry.get("mnn", ""), entry.get("mnn_ru", ""), entry.get("atc", ""), entry.get("drug_class", ""), *entry.get("synonyms", [])])
        if key in _norm(haystack):
            results.append(resolve_drug_entity(entry["mnn"]))
        if len(results) >= limit:
            break
    return results


# ---------------------------------------------------------------------------
# Двуязычный клинический лексикон: русское понятие вопроса -> английские формы,
# под которыми оно реально индексируется в PubMed.
#
# Зачем это отдельно от TERM_CLASSES. TERM_CLASSES знает названия препаратов и
# классов. Но врач спрашивает «насколько снизился риск госпитализации при
# строгом ограничении соли», а в аннотации написано «strict sodium restriction
# reduced hospitalisation … hazard ratio». Ни одно слово не совпадает, и
# гибридный поиск на английском корпусе возвращает русские клинические
# рекомендации, потому что только в них есть русские слова. Названия классов
# этого не лечат: вопрос не про класс препарата.
#
# Это НЕ переводчик и не модель: таблица понятий, которую можно прочитать
# целиком и проверить глазами. Понятие срабатывает, если в вопросе встретилась
# любая из русских форм. Покрытие ограничено: понятие вне таблицы не расширится,
# и это названо в limits рядом с метрикой.
#
# Почему не «просто перевести вопрос моделью»: перевод — это вызов чужого
# сервиса с текстом пациента. Лексикон работает офлайн и детерминированно, его
# можно проверить тестом, и он не отправляет данные наружу.
# ---------------------------------------------------------------------------
CLINICAL_CONCEPTS: list[dict[str, Any]] = [
    {"id": "reduce", "label": "польза/эффект", "ru": ["снижа", "снизи", "снижен", "уменьша", "уменьши", "защища", "помога",
                           "улучша", "предотвращ", "профилакт", "эффективн"],
     "en": ["reduce", "reduced", "reduction", "lower", "prevent", "improve", "protective", "benefit"]},
    {"id": "risk", "label": "риск", "ru": ["риск", "вероятност", "частота", "чаще"],
     "en": ["risk", "incidence", "rate", "frequency"]},
    {"id": "hospitalisation", "label": "госпитализация", "ru": ["госпитализац", "госпитализ", "стационар", "госпитальн"],
     "en": ["hospitalisation", "hospitalization", "admission", "readmission"]},
    {"id": "mortality", "label": "смертность", "ru": ["смерт", "летальн"],
     "en": ["mortality", "death", "fatal"]},
    {"id": "falls", "label": "падения", "ru": ["падени", "пада от", "падают"],
     "en": ["falls", "fall"]},
    {"id": "adverse", "label": "нежелательные явления", "ru": ["побочн", "нежелательн", "переносимост", "безопасност", "осложнен"],
     "en": ["adverse events", "adverse", "side effects", "tolerability", "safety"]},
    {"id": "discontinuation", "label": "отмена препарата", "ru": ["прекращ", "отмена", "отмены", "непереносимост"],
     "en": ["discontinuation", "withdrawal", "intolerance"]},
    {"id": "dose", "label": "доза", "ru": ["доз", "дозировк", "пересматр"],
     "en": ["dose", "dosage", "dosing", "adjustment"]},
    {"id": "renal", "label": "почки", "ru": ["почк", "почечн", "клубочков", "скф", "фильтрац"],
     "en": ["renal", "kidney", "glomerular", "filtration", "egfr"]},
    {"id": "glucose", "label": "глюкоза крови", "ru": ["сахар в кров", "высок сахар", "гипергликем", "уровень глюкоз", "глюкоз", "гликем"],
     "en": ["glucose", "glycaemia", "hyperglycaemia", "hba1c", "blood sugar"]},
    {"id": "cardiac", "label": "сердце и сосуды", "ru": ["сердц", "сердечн", "кардиоваскуляр", "сосуд"],
     "en": ["cardiac", "heart", "cardiovascular", "vascular"]},
    {"id": "weight", "label": "вес", "ru": ["вес", "массу тела", "масса тела", "похуден", "ожирен"],
     "en": ["weight", "weight loss", "obesity", "body weight"]},
    {"id": "symptoms", "label": "симптомы", "ru": ["жажд", "мочеиспускан", "полиури", "полидипс", "симптом",
                              "учащенное мочеиспускан", "частое мочеиспускан"],
     "en": ["thirst", "polyuria", "urination", "symptoms"]},
    {"id": "treatment", "label": "лечение", "ru": ["лечени", "терапи", "лекарств", "препарат", "чем лечат", "чем лечить"],
     "en": ["treatment", "therapy", "drug", "agent", "medication"]},
    {"id": "first_line", "label": "первая линия", "ru": ["первая линия", "первой линии", "препарат выбора", "начина"],
     "en": ["first-line", "first line", "initial"]},
    {"id": "pregnancy", "label": "беременность", "ru": ["беременност", "триместр", "беременн", "вынашиван"],
     "en": ["pregnancy", "trimester"]},
    {"id": "alcohol", "label": "алкоголь", "ru": ["алкогол"],
     "en": ["alcohol"]},
    {"id": "price", "label": "цена", "ru": ["стоимост", "цена", "цену", "аптек", "аптеках", "рублей"],
     "en": ["cost", "price", "pharmacy"]},
    {"id": "administrative", "label": "оформление/направление", "ru": ["инвалидност", "квот", "оформ", "записаться", "направлени"],
     "en": ["disability", "referral", "administrative"]},
    {"id": "vaccination", "label": "вакцинация", "ru": ["вакцин", "прививк", "грипп"],
     "en": ["vaccination", "vaccine", "influenza"]},
    {"id": "gout", "label": "подагра", "ru": ["подагр", "мочевую кислот", "мочевой кислот", "урат"],
     "en": ["gout", "uric acid"]},
    {"id": "cognitive", "label": "память и мышление", "ru": ["когнитивн", "памят", "деменц", "снижени памяти"],
     "en": ["cognitive", "memory", "dementia"]},
    {"id": "elderly", "label": "пожилой возраст", "ru": ["пожил", "старше", "возраст"],
     "en": ["older adults", "elderly", "aged"]},
    {"id": "trial", "label": "исследование", "ru": ["исследовани", "испытани", "триал"],
     "en": ["trial", "study", "randomized"]},
    {"id": "observational", "label": "наблюдательное исследование", "ru": ["наблюдательн", "регистр", "когорт"],
     "en": ["observational", "cohort", "registry"]},
    {"id": "meta_analysis", "label": "метаанализ", "ru": ["метаанализ", "мета-анализ", "систематическ"],
     "en": ["meta-analysis", "systematic review"]},
    {"id": "infection", "label": "инфекция", "ru": ["инфекц", "кандидоз", "микоз", "молочниц"],
     "en": ["infection", "candidiasis", "mycotic"]},
    {"id": "hypoglycaemia", "label": "гипогликемия", "ru": ["гипогликем", "низкий сахар", "низкого сахара"],
     "en": ["hypoglycaemia", "hypoglycemia"]},
    {"id": "lactic_acidosis", "label": "лактатацидоз", "ru": ["лактатацидоз", "лактат"],
     "en": ["lactic acidosis", "lactate"]},
    {"id": "ketoacidosis", "label": "кетоацидоз", "ru": ["кетоацидоз"],
     "en": ["ketoacidosis"]},
    {"id": "deficiency", "label": "дефицит", "ru": ["дефицит"],
     "en": ["deficiency"]},
    {"id": "conflict", "label": "противоречие источников", "ru": ["противореч", "расхожден", "конфликт", "спорн"],
     "en": ["conflicting", "heterogeneity", "discrepancy", "controversy"]},
    {"id": "change", "label": "что изменилось", "ru": ["что изменилось", "сравн", "разниц", "отлича"],
     "en": ["update", "change", "comparison", "difference"]},
    {"id": "prediabetes", "label": "предиабет", "ru": ["предиабет", "преддиабет", "нарушение толерантности"],
     "en": ["prediabetes", "impaired glucose tolerance"]},
]

_CONCEPT_PATTERNS: list[tuple[re.Pattern[str], list[str]]] = [
    (re.compile(rf"(?<!\w){re.escape(_norm(term))}"), entry["en"])
    for entry in CLINICAL_CONCEPTS
    for term in entry["ru"]
]


def expand_clinical_concepts(text: str, *, limit: int = 24) -> list[str]:
    """Английские формы клинических понятий, найденных в русском вопросе.

    Возвращает только английские варианты: русские слова уже есть в вопросе, и
    дублировать их незачем. Порядок — порядок таблицы, поэтому результат
    воспроизводим и его можно сравнить в двух прогонах.
    """
    haystack = _norm(text)
    if not haystack:
        return []
    found: list[str] = []
    for pattern, english in _CONCEPT_PATTERNS:
        if not pattern.search(haystack):
            continue
        for value in english:
            if value not in found:
                found.append(value)
    return found[:limit]
