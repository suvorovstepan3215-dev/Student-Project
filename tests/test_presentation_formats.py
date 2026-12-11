"""Презентация существует в двух форматах и оба собраны из одного кода.

Зачем тест. Доклад показывают с PDF, а правят в PowerPoint — значит файлов
два, и они легко расходятся: поправили текст в pptx руками, PDF остался
старым, и на защите на экране одно, в раздатке другое. Здесь проверяется,
что оба файла собираются из `tools/presentation/build_deck.py`, содержат
одинаковое число страниц и что PDF реально содержит русский текст, а не
пустые прямоугольники (так выглядит отсутствие TTF-шрифта с кириллицей).

Тест не требует ни PowerPoint, ни LibreOffice: PDF читается через pymupdf,
pptx — через python-pptx. Если библиотек нет, тесты пропускаются, а не падают:
у приложения они не входят в зависимости.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PPTX = ROOT / "Суворов_Степан_Александрович.pptx"
PDF = ROOT / "Суворов_Степан_Александрович.pdf"
BUILDER = ROOT / "tools" / "presentation" / "build_deck.py"

def _require(*modules: str):
    """Импортирует необязательные пакеты или пропускает тест.

    Импорт внутри теста, а не на уровне модуля: модульный `importorskip`
    убирает из счёта сразу все тесты файла, и задокументированное «сколько
    тестов собирается» начинает зависеть от того, доставлены ли необязательные
    пакеты. Счёт должен быть одинаковым на любой машине.
    """
    imported = []
    for name in modules:
        try:
            imported.append(__import__(name))
        except ImportError:
            pytest.skip(f"{name} не установлен — проверка презентации недоступна")
    return imported[0] if len(imported) == 1 else imported


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Собирает оба файла заново во временный каталог: проверяем сборку, а не
    когда-то сохранённый артефакт."""
    _require("pptx", "pymupdf", "reportlab")
    target = tmp_path_factory.mktemp("deck")
    pptx_path = target / "deck.pptx"
    pdf_path = target / "deck.pdf"

    code = (
        f"import sys; sys.path.insert(0, r'{BUILDER.parent}'); import build_deck as bd; "
        f"print(bd.build(r'{pptx_path}')); print(bd.build_pdf(r'{pdf_path}'))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return pptx_path, pdf_path


def test_both_formats_are_committed_and_nonempty():
    """Оба файла лежат в репозитории: PDF показывать, pptx править."""
    for path in (PPTX, PDF):
        assert path.exists(), f"нет файла презентации: {path.name}"
        assert path.stat().st_size > 20_000, f"{path.name} подозрительно мал"


def test_pdf_has_the_same_pages_as_pptx(built):
    """Число страниц совпадает — форматы собраны из одного списка слайдов."""
    from pptx import Presentation

    pymupdf = _require("pymupdf")

    pptx_path, pdf_path = built
    slides = len(Presentation(str(pptx_path)).slides)
    pages = pymupdf.open(str(pdf_path)).page_count
    # 12 страниц: тема, цели, проблема, что выполнено, путь вопроса, RAG,
    # отказ, контекст промпта, MCP, цифры, границы, слабые места.
    assert slides == 12, f"слайдов {slides}, ожидалось 12"
    assert pages == slides, f"в PDF {pages} страниц, в pptx {slides} слайдов"


def test_pdf_keeps_russian_text(built):
    """Кириллица переносится в PDF шрифтом, а не пустыми квадратами.

    Если TTF-шрифт с кириллицей не найден, reportlab не падает — он рисует
    пустые прямоугольники, и это видно только глазами. Поэтому проверяем, что
    из PDF извлекаются знакомые слова слайдов.
    """
    _, pdf_path = built
    pymupdf = _require("pymupdf")
    doc = pymupdf.open(str(pdf_path))
    text = " ".join(page.get_text() for page in doc)
    for word in ("Справочный", "рекомендациям", "Суворов", "Цели"):
        assert word in text, f"в PDF нет слова «{word}» — вероятно, шрифт без кириллицы"
    assert "multilingual-e5-small" in text
    assert "триграм" not in text.casefold()


def test_speaker_notes_stay_in_pptx(built):
    """Заметки докладчика — часть сценария выступления; в PDF они не попадают,
    но в pptx должны быть у каждого слайда."""
    from pptx import Presentation

    pptx_path, _ = built
    prs = Presentation(str(pptx_path))
    missing = [
        index
        for index, slide in enumerate(prs.slides, 1)
        if not slide.notes_slide.notes_text_frame.text.strip()
    ]
    assert missing == [], f"слайды без заметок: {missing}"


def test_pdf_text_fits_inside_the_page(built):
    """Ни одно слово не вылезает за границу страницы.

    Ровно этот дефект был найден на первой сборке: координаты считались в
    дюймах и в пунктах одновременно, и текст уезжал на десятки тысяч пунктов
    вправо.
    """
    _, pdf_path = built
    pymupdf = _require("pymupdf")
    doc = pymupdf.open(str(pdf_path))
    width, height = doc[0].rect.width, doc[0].rect.height
    outside = []
    for number, page in enumerate(doc, 1):
        for word in page.get_text("words"):
            x0, y0, x1, y1, text = word[0], word[1], word[2], word[3], word[4]
            if x0 < 0 or y0 < 0 or x1 > width + 0.5 or y1 > height + 0.5:
                outside.append((number, text))
    assert outside == [], f"текст за границей страницы: {outside[:5]}"
