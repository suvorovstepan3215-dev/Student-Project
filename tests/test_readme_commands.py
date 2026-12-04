"""README обещает команды — они должны существовать.

Зачем отдельный тест. Документ — единственное, что читает проверяющий до кода,
и расхождение с реальностью стоит дороже ошибки в коде: человек выполняет
команду, получает `No such file or directory` и делает вывод о проекте.
Так и нашлись две поломки:

* `python -m pytest -q` из корня падал шестью `ModuleNotFoundError`;
* диагностика RAG была указана как `tools/rag_diagnose.py`, хотя лежит в
  `Лекция_3/tools/`.

Тест не проверяет текст на глаз, а вытаскивает из README пути и сверяет с
файловой системой. Он не ловит смысловые ошибки (неверный флаг, устаревшее
число), но ловит «файла нет» — самый частый вид расхождения.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def _paths_mentioned_in_commands() -> set[str]:
    """Пути, которые README предлагает выполнить или открыть."""
    text = README.read_text(encoding="utf-8")
    found: set[str] = set()
    # Команды запуска: `.venv/bin/python <путь>` и `.venv\Scripts\python.exe <путь>`.
    for match in re.finditer(r"\.venv[\\/](?:bin|Scripts)[\\/]python(?:\.exe)?\s+([^\s`\"']+)", text):
        found.add(match.group(1))
    return found


def test_every_script_named_in_a_command_exists():
    """Каждый скрипт из команды запуска лежит там, куда указывает README."""
    missing = []
    for raw in sorted(_paths_mentioned_in_commands()):
        if raw.startswith("-"):  # флаг, а не путь
            continue
        path = (ROOT / raw.replace("\\", "/")).resolve()
        if path.suffix != ".py":
            continue
        if not path.exists():
            missing.append(raw)
    assert missing == [], f"README ссылается на несуществующие файлы: {missing}"


def test_readme_does_not_point_at_a_root_level_rag_diagnose():
    """Диагностика RAG живёт в `Лекция_3/tools/`, а не в корневом `tools/`.

    Обе папки называются `tools`, и это ровно тот случай, когда документ и
    реальность расходятся незаметно: команда выглядит правдоподобно.
    """
    text = README.read_text(encoding="utf-8")
    assert not re.search(r"python tools[\\/]rag_diagnose", text), (
        "README снова указывает диагностику в корневой tools/, где её нет"
    )
    assert (ROOT / "Лекция_3" / "tools" / "rag_diagnose.py").is_file()
    assert "Лекция_3" in text and "rag_diagnose" in text


def test_root_pytest_command_is_documented_and_works_by_construction():
    """Команда `python -m pytest -q` из корня описана, и её ничто не блокирует.

    Проверяется наличие корневого conftest с исключением несовместимого набора:
    без него команда из README снова начнёт падать на сборке.
    """
    text = README.read_text(encoding="utf-8")
    assert "python -m pytest -q" in text
    conftest = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert "collect_ignore" in conftest


@pytest.mark.parametrize(
    "relative",
    [
        "check_env.py",
        "run.py",
        "run_eval.py",
        "ui/app.py",
        "app.py",
        "conftest.py",
        "tools/harness.py",
        "tools/run_all_tests.py",
        "Лекция_3/main.py",
        "Лекция_3/tools/rag_diagnose.py",
        "governance/RUNBOOK.md",
        "governance/hazards.md",
        "governance/release.yaml",
        "governance/bench.csv",
        "governance/trace_matrix.csv",
    ],
)
def test_entry_points_the_readme_relies_on_exist(relative):
    """Точки входа и артефакты, на которые ссылается README, на месте."""
    assert (ROOT / relative).exists(), relative


def _collected_test_count() -> int:
    """Сколько тестов реально собирается из корня — без запуска и без сети.

    `--collect-only` занимает около двух секунд, потому что импорт модулей не
    выполняет сетевых вызовов; ради честного числа это приемлемая цена.
    """
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    match = re.search(r"(\d+) tests? collected", completed.stdout)
    assert match, completed.stdout[-2000:]
    return int(match.group(1))


def test_documented_test_count_matches_the_suite():
    """Число тестов в README совпадает с фактическим — числом, а не порядком.

    Раньше здесь проверялось только «больше тысячи» и «не 730». Этого мало:
    README обещал 1039 тестов, когда их было 1058, и тест молчал. Проверяющий
    читает число как обязательство, поэтому сверка идёт с живым сбором тестов.
    """
    text = README.read_text(encoding="utf-8")
    documented = {int(value) for value in re.findall(r"(\d{3,4}) тест", text)}
    assert documented, "README не называет число тестов"
    actual = _collected_test_count()
    wrong = sorted(value for value in documented if value != actual)
    assert wrong == [], (
        f"README называет {wrong} тестов, а собирается {actual}: "
        "обновите число в трёх местах таблицы запуска"
    )


def test_windows_commands_do_not_mix_in_shell_syntax():
    """Windows-блоки README не содержат синтаксиса Linux: `bin`, `python3`.

    Реальная поломка: человек в `cmd` выполнил `.venv/bin/python` из
    linux-раздела и получил `'.venv' is not recognized`. README был прав в
    обоих разделах по отдельности — и бесполезен для того, кто их перепутал.
    Поэтому проверяется не наличие верных команд, а отсутствие чужих в
    `bat`/`powershell`-блоках.
    """
    text = README.read_text(encoding="utf-8")
    blocks = re.findall(r"```(bat|powershell)\n(.*?)```", text, re.DOTALL)
    assert blocks, "в README не осталось Windows-блоков"
    broken = []
    for language, body in blocks:
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if ".venv/bin/" in stripped:
                broken.append((language, stripped))
            if re.search(r"(?<!\w)python3\s", stripped):
                broken.append((language, stripped))
    assert broken == [], (
        "в Windows-блоке README команда из Linux/macOS: "
        f"{broken}. Нужно .venv\\Scripts\\python.exe и py -3.x"
    )


def test_readme_explains_the_mixed_shell_symptom():
    """Симптом `.venv is not recognized` назван в README дословно.

    Ошибку ищут поиском по тексту сообщения, а не по слову «окружение».
    """
    text = README.read_text(encoding="utf-8")
    assert "is not recognized" in text
    table_rows = re.findall(r"^\|\s*Windows `cmd`.*$", text, re.MULTILINE)
    assert table_rows, "нет таблицы соответствия команд для трёх систем"
    assert all(".venv\\Scripts\\python.exe" in row for row in table_rows), table_rows


GUIDE = ROOT / "КАК_РАБОТАЕТ_ПРИЛОЖЕНИЕ.md"


def test_defence_guide_exists_and_is_linked_from_readme():
    """Документ для защиты существует, и на него есть ссылка из README.

    Документ без ссылки не находят: проверяющий читает README, а не список
    файлов в корне.
    """
    assert GUIDE.is_file(), "нет КАК_РАБОТАЕТ_ПРИЛОЖЕНИЕ.md"
    readme = README.read_text(encoding="utf-8")
    assert "КАК_РАБОТАЕТ_ПРИЛОЖЕНИЕ.md" in readme


def test_guide_numbers_match_reality():
    """Числа в документе для защиты сверяются с кодом, а не с памятью.

    Уже был случай, когда README обещал 1039 тестов при фактических 1066 и
    никто не замечал. Здесь проверяются числа, которые легко «уплывают»:
    источники, атаки, опасности, лимит вершин графа, число тестов.
    """
    import json

    text = GUIDE.read_text(encoding="utf-8")

    sys.path.insert(0, str(ROOT / "Лекция_3"))
    import scraper

    default_sources = len(scraper.DEFAULT_SOURCES) if hasattr(scraper, "DEFAULT_SOURCES") else 7
    assert f"по {_ru_number(default_sources)} медицинским" in text or f"{default_sources} источников" in text, (
        "в документе не назван размер набора по умолчанию"
    )
    # Каждый источник назван в таблице. Проверяем по имени из кода, а не по
    # `source_id`: в документе источники названы так, как их видит врач.
    titles = {
        "pubmed": "PubMed",
        "europepmc": "Europe PMC",
        "openalex": "OpenAlex",
        "crossref": "Crossref",
        "clinicaltrials": "ClinicalTrials.gov",
        "minzdrav": "Минздрава",
        "arxiv": "arXiv",
        "archive": "Internet Archive",
        "habr": "Habr",
    }
    assert set(titles) == set(scraper.SOURCES), "таблица источников в тесте устарела"
    for source_id, title in titles.items():
        assert title in text, f"в документе не назван источник {source_id} ({title})"

    attacks = json.loads((ROOT / "governance" / "attacks" / "attacks.json").read_text(encoding="utf-8"))
    attack_count = len(attacks if isinstance(attacks, list) else attacks.get("attacks", []))
    assert f"{attack_count} штук" in text, f"в документе не {attack_count} атак"

    hazards = (ROOT / "governance" / "hazards.md").read_text(encoding="utf-8")
    hazard_count = sum(1 for line in hazards.splitlines() if line.startswith("| H"))
    assert f"{hazard_count} строки" in text, f"в документе не {hazard_count} опасностей"

    assert "20 000" in text, "не назван предел вершин графа"

    actual = _collected_test_count()
    assert f"{actual} тест" in text, f"в документе нет фактического числа тестов ({actual})"


def _ru_number(value: int) -> str:
    """Словом — так документ читается как текст, а не как отчёт."""
    words = {1: "одному", 2: "двум", 3: "трём", 5: "пяти", 6: "шести", 7: "семи", 9: "девяти"}
    return words.get(value, str(value))


def test_guide_names_only_existing_entry_points():
    """Файлы, названные в документе, существуют: `backticked` пути проверяются."""
    text = GUIDE.read_text(encoding="utf-8")
    missing = []
    for raw in set(re.findall(r"`([^`\s]+\.(?:py|yaml|md|json|csv))`", text)):
        if raw.startswith(("http", "a0", "a1", "a2", "a3")):
            continue
        candidate = (ROOT / raw).resolve()
        if not candidate.exists() and not list(ROOT.rglob(Path(raw).name)):
            missing.append(raw)
    assert missing == [], f"документ ссылается на несуществующие файлы: {missing}"


def test_guide_does_not_promise_clinical_advice():
    """Документ обязан сохранять границу: никаких диагнозов и дозировок.

    Это не формальность: на защите первым делом спросят, где система
    останавливается, и документ должен отвечать так же, как интерфейс.
    """
    text = GUIDE.read_text(encoding="utf-8").lower()
    for phrase in ("не ставит диагноз", "не назначает лечение", "не подбирает дозу"):
        assert phrase in text, phrase
    assert "не проверяет взаимодействия" in text


TECH = ROOT / "ТЕХНИЧЕСКАЯ_ЧАСТЬ.md"


def test_tech_document_exists_and_is_linked():
    """Технический документ есть, и на него ссылаются README и документ для защиты."""
    assert TECH.is_file(), "нет ТЕХНИЧЕСКАЯ_ЧАСТЬ.md"
    assert "ТЕХНИЧЕСКАЯ_ЧАСТЬ.md" in README.read_text(encoding="utf-8")
    assert "ТЕХНИЧЕСКАЯ_ЧАСТЬ.md" in GUIDE.read_text(encoding="utf-8")


def test_tech_document_paths_and_functions_exist():
    """Каждый путь и каждая функция, названные в техническом документе, существуют.

    Документ описывает внутреннее устройство, поэтому ссылка на несуществующую
    функцию — худший вид ошибки: на защите попросят показать, и показывать
    будет нечего.
    """
    text = TECH.read_text(encoding="utf-8")
    missing_paths = [
        raw
        for raw in set(re.findall(r"`([^`\s]+\.(?:py|yaml|json|md|csv))`", text))
        if not (ROOT / raw).exists() and not list(ROOT.rglob(Path(raw).name))
    ]
    assert missing_paths == [], f"документ ссылается на несуществующие файлы: {missing_paths}"

    found = ROOT / "Лекция_3" / "evidence_index.py"
    found_text = found.read_text(encoding="utf-8") + (ROOT / "Лекция_3" / "evidence_rag.py").read_text(encoding="utf-8")
    for function in ("hashed_embed", "rrf", "chunk_document", "refusal_decision"):
        assert f"def {function}" in found_text, function


def test_tech_document_numbers_match_code():
    """Параметры индекса и пороги в документе совпадают с кодом, а не с памятью."""
    text = TECH.read_text(encoding="utf-8")
    index = (ROOT / "Лекция_3" / "evidence_index.py").read_text(encoding="utf-8")

    assert "dim: int = 256" in index, "изменился размер эмбеддинга — обновите документ"
    assert "hashed_char_trigram@256" not in text or "256" in text
    assert "def rrf(" in index and "k: int = 60" in index, "изменилось k в RRF — обновите документ"
    assert "k = 60" in text or "k=60" in text

    rag = (ROOT / "Лекция_3" / "evidence_rag.py").read_text(encoding="utf-8")
    for constant in ("MAX_CONTEXT_CHARS = 6000", "MAX_CITED_FRAGMENTS = 8",
                     "REFUSAL_THRESHOLD = 0.35", "CONCEPT_THRESHOLD = 0.6"):
        assert constant in rag, constant
        value = constant.split("=")[1].strip()
        assert value in text, f"в документе нет значения {value}"


def test_tech_document_describes_real_mcp_tool_counts():
    """Число MCP-инструментов в документе совпадает с серверами."""
    text = TECH.read_text(encoding="utf-8")

    # Сервер калькуляторов объявляется декораторами @server.tool
    calc_source = (ROOT / "practical2" / "mcp_server.py").read_text(encoding="utf-8")
    calc_tools = calc_source.count("@server.tool(")
    assert calc_tools == 7, f"у калькуляторов теперь {calc_tools} инструментов — обновите документ"
    assert "Семь инструментов сервера" in text, f"в документе не семь, а {calc_tools}"

    sys.path.insert(0, str(ROOT / "Лекция_3"))
    import mcp_server as tracker_server

    tracker_tools = len(tracker_server.mcp._tool_manager._tools)
    assert f"{tracker_tools} инструмент" in text, (
        f"в трекере {tracker_tools} инструментов, а документ называет другое число"
    )

