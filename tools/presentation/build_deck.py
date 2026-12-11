"""Сборка презентации проекта: 12 слайдов, 16:9, с заметками докладчика.

Запуск из корня репозитория:
    .venv/bin/python tools/presentation/build_deck.py      (Linux/macOS)
    .venv\\Scripts\\python.exe tools\\presentation\build_deck.py   (Windows, cmd)

Требует python-pptx (не входит в requirements.txt приложения: нужен только
для пересборки презентации, а не для работы приложения).
Шрифт Segoe UI — системный в Windows; на других ОС PowerPoint подставит
ближайший, вёрстка при этом не разъедется (все рамки с запасом).
"""

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
from reportlab.lib.colors import Color
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

INK = RGBColor(0x14, 0x21, 0x2B)
MUTED = RGBColor(0x5B, 0x6B, 0x77)
ACCENT = RGBColor(0x0F, 0x6B, 0x7A)
ACCENT2 = RGBColor(0xC2, 0x5E, 0x2E)
PANEL = RGBColor(0xEE, 0xF4, 0xF6)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
LINE = RGBColor(0xD3, 0xDE, 0xE3)

FONT = "Segoe UI"
MONO = "Consolas"

W, H = 13.333, 7.5


def new_deck():
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)
    return prs


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def rect(slide, x, y, w, h, fill=None, line=None):
    """Прямоугольник в дюймах. Один и тот же вызов рисует и pptx, и PDF:
    у PDF-слайда add_shape принимает любую «фигуру» и всё равно рисует
    прямоугольник — других фигур в макете нет."""
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.shadow.inherit = False
    if fill is None:
        shape.fill.background()
    else:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = Pt(0.75)
    return shape


def text(slide, x, y, w, h, *, runs, anchor=MSO_ANCHOR.TOP, align=PP_ALIGN.LEFT, space_after=6):
    """runs — список кортежей (текст, размер, жирность, цвет, моноширинный)."""
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = anchor
    frame.margin_left = 0
    frame.margin_right = 0
    frame.margin_top = 0
    frame.margin_bottom = 0
    first = True
    for item in runs:
        content, size, bold, color = item[0], item[1], item[2], item[3]
        mono = item[4] if len(item) > 4 else False
        para = frame.paragraphs[0] if first else frame.add_paragraph()
        first = False
        para.alignment = align
        para.space_after = Pt(space_after)
        run = para.add_run()
        run.text = content
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
        run.font.name = MONO if mono else FONT
    return box


def header(slide, title, kicker=None, number=None):
    if kicker:
        text(slide, 0.9, 0.52, 11.5, 0.3, runs=[(kicker.upper(), 11, True, ACCENT)])
        text(slide, 0.9, 0.86, 11.5, 0.9, runs=[(title, 30, True, INK)])
    else:
        text(slide, 0.9, 0.82, 11.5, 0.9, runs=[(title, 30, True, INK)])
    rect(slide, 0.9, 1.78, 1.1, 0.045, fill=ACCENT2)
    if number is not None:
        text(slide, 12.0, 7.0, 0.6, 0.3, runs=[(str(number), 10, False, MUTED)], align=PP_ALIGN.RIGHT)


def notes(slide, content):
    """Заметки докладчика. В pptx — отдельная панель, в PDF не переносятся:
    там notes_slide нет, и заметки молча пропускаются."""
    notes_slide = getattr(slide, "notes_slide", None)
    if notes_slide is not None:
        notes_slide.notes_text_frame.text = content


# ─────────────────────────────────────────────────────────────── 1. титул
def slide_title(prs):
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=RGBColor(0x0E, 0x2A, 0x33))
    rect(s, 0, 0, 0.16, H, fill=ACCENT2)

    text(s, 1.2, 1.35, 9.4, 0.4, runs=[("КУРС F[26] · МУЛЬТИАГЕНТНЫЕ ИИ-СИСТЕМЫ В МЕДИЦИНЕ", 11, True, RGBColor(0x8F, 0xC2, 0xC9))])
    text(
        s, 1.2, 1.95, 10.4, 2.2,
        runs=[
            ("Справочный чат по", 38, True, WHITE),
            ("клиническим рекомендациям", 38, True, WHITE),
        ],
        space_after=2,
    )
    text(
        s, 1.2, 3.95, 10.2, 1.0,
        runs=[("RAG · harness · скиллы · MCP — ответы только из базы фрагментов", 16, False, RGBColor(0xB9, 0xD3, 0xD8))],
    )

    rect(s, 1.2, 5.35, 3.2, 0.03, fill=RGBColor(0x3C, 0x5C, 0x66))
    text(s, 1.2, 5.7, 6.0, 0.45, runs=[("Суворов Степан", 22, True, WHITE)])
    text(s, 1.2, 6.15, 7.5, 0.4, runs=[("декабрь 2026 · прототип, не медицинское изделие", 12, False, RGBColor(0x8F, 0xB2, 0xBA))])

    text(
        s, 7.6, 5.7, 4.4, 1.1,
        runs=[
            ("multilingual-e5-small · 384", 12, True, RGBColor(0x8F, 0xC2, 0xC9)),
            ("SQLite · MCP · Streamlit", 12, True, RGBColor(0x8F, 0xC2, 0xC9)),
            ("учебный прототип", 12, True, RGBColor(0x8F, 0xC2, 0xC9)),
        ], align=PP_ALIGN.RIGHT,
    )

    notes(
        s,
        "Не начинайте с «я сделал приложение». Начните с проблемы.\n\n"
        "«Врач не может прочитать двести статей. А языковая модель отвечает уверенно и без источников — "
        "и по медицинскому вопросу это опаснее молчания. Я сделал систему, которая отвечает только по найденным "
        "фрагментам, требует ссылки и отказывается отвечать, если предусмотренные проверки не находят опоры.»\n\n"
        "Один тезис на весь доклад: система показывает, где это написано, и молчит, когда не написано.\n"
        "Семь минут. Переходите сразу.",
    )
    return s


# Одна компактная сетка для PPTX и PDF; подробности — в заметках докладчика.
def content_slide(prs, title, number, rows, footer, speaker_notes):
    slide = blank(prs)
    header(slide, title, kicker="итоговая работа", number=number)
    y = 2.1
    for label, body in rows:
        rect(slide, 0.9, y, 11.45, 0.015, fill=LINE)
        text(slide, 0.95, y + 0.18, 2.65, 0.4, runs=[(label, 15, True, ACCENT)])
        text(slide, 3.8, y + 0.16, 8.4, 0.72, runs=[(body, 12.5, False, INK)])
        y += 1.06
    rect(slide, 0.9, 6.55, 11.45, 0.02, fill=LINE)
    text(slide, 0.95, 6.72, 11.1, 0.55, runs=[(footer, 10.5, True, ACCENT2)])
    notes(slide, speaker_notes)
    return slide


def slide_goals(prs):
    return content_slide(prs, "Цели и границы", 2, [
        ("Направление", "Сахарный диабет 2 типа и функция почек: справочный чат по фрагментам."),
        ("Назначение", "Найти текст источника и показать его ID, происхождение и версию."),
        ("Не лечение", "Данные учебные; система не предназначена для диагноза и назначения."),
        ("Ответ", "Если опоры не найдено — отказ, без заполнения пробелов из памяти модели."),
    ], "Прототип не прошёл клиническую валидацию.",
    "Около 25 секунд. Объясните тему: справочный чат по сахарному диабету второго типа и функции почек. "
    "Это учебный прототип: он помогает найти текст, но не ставит диагноз и не назначает лечение.")


def slide_problem(prs):
    return content_slide(prs, "Почему не просто чат с моделью", 3, [
        ("Проблема", "Языковая модель может уверенно выдать факт без источника или неверную ссылку."),
        ("Решение", "Выбираем фрагменты до ответа и требуем ссылки на их идентификаторы."),
        ("Остановка", "Заданные тревожные признаки и запросы назначения останавливают цикл."),
        ("Прозрачность", "В интерфейсе видны история, найденные фрагменты и шаги обработки."),
    ], "Правила и фильтры ограничены: они не гарантируют правильности ответа.",
    "Около 25 секунд. Модель может уверенно ошибаться, поэтому приложение сначала ищет опору, "
    "а при некоторых опасных и не относящихся к системе запросах останавливается.")


def slide_product(prs):
    return content_slide(prs, "Корпус и источники", 4, [
        ("База", "9 документов в текущем корпусе, включая учебные записи и 3 реальных PubMed abstract."),
        ("Редакции", "Учебная редакция 2020 отозвана; она остаётся в индексе, но исключается из ответа."),
        ("Фрагмент", "Хранит текст, ID документа и чанка, источник, год, версию и статус."),
        ("Происхождение", "Учебные записи не являются официальными рекомендациями; ссылки example.invalid условны."),
    ], "В задании указаны 2–3 документа; текущий корпус расширен — согласовать с преподавателем.",
    "Около 30 секунд. В корпусе девять документов, а не три: учебные и отдельные реальные записи. "
    "Это расширение относительно задания; лучше заранее уточнить, допускается ли оно. "
    "Старая редакция сохранена для демонстрации фильтра.")


def slide_arch(prs):
    return content_slide(prs, "Путь вопроса в справочном чате", 5, [
        ("1 · Остановка", "Проверки тревожных признаков и запросов назначения — до поиска и модели."),
        ("2 · Поиск", "E5 кодирует запрос; cosine-сходство с векторами фрагментов в SQLite."),
        ("3 · Отказ", "Фильтр статуса и порог; недостаточная опора или известный пробел → «нет в базе»."),
        ("4 · Ответ", "Дословные цитаты или пересказ модели; ID сверяются с найденными фрагментами."),
    ], "Это путь справочного чата; отдельный навигатор использует другой гибридный поиск.",
    "Около 35 секунд. Важно не путать справочный чат и отдельный навигатор: "
    "здесь поиск по косинусу E5. Остановка и отказ проверяются до генерации. "
    "Наличие ссылки не доказывает, что текст модели верен.")


def slide_rag(prs):
    return content_slide(prs, "Эмбеддинги и поиск", 6, [
        ("Модель", "intfloat/multilingual-e5-small работает локально; вектор — 384 измерения."),
        ("Вход", "Текст кодируется с префиксом passage:, запрос — с префиксом query:."),
        ("Хранение", "Нормированные векторы и метаданные сохраняются в SQLite; search считает cosine."),
        ("Настройка", "Порог сходства и число фрагментов меняются в интерфейсе; до фильтра виден максимум."),
    ], "Первый запуск требует загрузки весов; качество и порог нужно оценивать повторно.",
    "Около 35 секунд. Это локальная нейросетевая модель multilingual-e5-small с 384 измерениями. "
    "Для запроса и текста разные префиксы, векторы нормированы. Сходство не доказывает наличие ответа.")


def slide_refusal(prs):
    return content_slide(prs, "Ответ, отказ и остановка", 7, [
        ("Нет опоры", "Если подходящих фрагментов нет, чат отвечает «нет в базе» без вызова модели."),
        ("Тревога", "Найденный признак из списка останавливает цикл; шаг и причина видны на экране."),
        ("Назначение", "Распознанный запрос назначения также останавливается без рекомендации."),
        ("Предел", "Списки и эвристики конечны: возможны пропуски и ложные срабатывания."),
    ], "Это не триаж и не гарантия безопасности.",
    "Около 30 секунд. Покажите отказ и две остановки на демонстрационных вопросах. "
    "Не утверждайте, что ограниченный список распознаёт все опасные ситуации.")


def slide_prompt(prs):
    return content_slide(prs, "Модель и проверка ссылок", 8, [
        ("Промпт", "Только выданные фрагменты; ссылки на ID; без назначений и числовых значений."),
        ("Проверка", "check_citations проверяет допустимость ID, но не доказывает смысловую опору."),
        ("Защита", "При недопустимых ссылках, числах или явных инструкциях пересказ заменяется цитатами."),
        ("Числа", "На распознанные числовые вопросы показывается дословный текст, без расчёта моделью."),
    ], "Эвристика не распознаёт все формулировки; полный контекст надо проверять вручную.",
    "Около 35 секунд. Проверка ID подтверждает только то, что ссылка есть среди найденных. "
    "Числовые вопросы обходят генеративную модель и показывают исходный текст. "
    "Ограниченный фильтр инструкций не является медицинской проверкой.")


def slide_mcp(prs):
    return content_slide(prs, "MCP и отдельный harness", 9, [
        ("Два инструмента", "search_reference ищет фрагменты; egfr_stage классифицирует введённую СКФ."),
        ("Протокол", "Свой сервер вызывается через MCP stdio; схемы инструментов закрыты."),
        ("В интерфейсе", "egfr_stage вызывается отдельно по вымышленному значению, не подставляется в ответ чата."),
        ("Harness", "Отдельный run_plan умеет вызвать оба MCP-инструмента и записать пошаговый JSONL."),
    ], "Демо чата не вызывает оба MCP-инструмента автоматически — показать harness отдельно.",
    "Около 40 секунд. Число СКФ задаётся пользователем, инструмент классифицирует его; "
    "это не расчёт СКФ и не подстановка в ответ чата. Оба инструмента доступны через отдельный "
    "harness, однако демонстрационный чат не прогоняет их оба автоматически.")


def slide_numbers(prs):
    return content_slide(prs, "Harness и навыки", 10, [
        ("Цикл", "В отдельном harness: лимит шагов, реестр, политика allow / ask / deny из YAML."),
        ("Контроль", "ask останавливает выполнение; неизвестный инструмент отклоняется; есть хук чтения."),
        ("Трасса", "run_plan формирует JSONL по шагам; экран чата показывает свою отдельную трассу."),
        ("Скиллы", "Каталог SKILL.md, чтение и запуск скриптов из scripts/ соответствующего навыка."),
    ], "Не представлять трассу чата как трассу отдельного run_plan.",
    "Около 40 секунд. Чат и агентный harness — отдельные пути. Harness имеет реестр и политику, "
    "хук чтения и пошаговый JSONL; навыки обнаруживаются, читаются и выполняются через реестр. "
    "Пять навыков прошли локальную проверку skills-ref; повторите её на ноутбуке перед защитой.")


def slide_safety(prs):
    return content_slide(prs, "Демонстрация на защите", 11, [
        ("1 · Поиск", "Покажите запрос, порог, ID и полный текст найденного фрагмента."),
        ("2 · Числа", "Задайте вопрос о дозе или СКФ: ответ — дословная цитата, не расчёт."),
        ("3 · Отказ", "Покажите «нет в базе», тревожный признак и запрос назначения; откройте трассу."),
        ("4 · Инструмент", "Введите вымышленную СКФ в отдельной форме MCP и покажите результат."),
    ], "Проверьте запуск и вопросы на ноутбуке заранее; не вводите данные пациентов.",
    "Оставьте на демонстрацию не менее двух минут. Покажите живой интерфейс, "
    "отказ и остановку, потом отдельный вызов MCP с вымышленным значением. "
    "Второй вызов инструмента через harness нужно показать отдельно.")


def slide_limits(prs):
    return content_slide(prs, "Что осталось проверить", 12, [
        ("Полный прогон", "Повторить тесты на ноутбуке с локальными весами E5; GigaChat проверить отдельно."),
        ("Качество", "Порог и прежние метрики после смены поиска заново не валидированы."),
        ("Интеграция", "Чат и harness разделены; оба MCP-вызова не видны в трассе одного диалога."),
        ("Безопасность", "Ограниченные правила и учебный корпус не заменяют клиническую валидацию."),
    ], "Учебный прототип: решение о диагнозе и лечении принимает специалист.",
    "Около 30 секунд. Честно назовите оставшиеся ограничения: полный прогон с настоящей E5, "
    "проверка GigaChat, соответствие единого сценария harness и MCP, и отсутствие клинической валидации. "
    "Спасибо, готов ответить на вопросы.")


SLIDES = (slide_title, slide_goals, slide_problem, slide_product, slide_arch,
          slide_rag, slide_refusal, slide_prompt, slide_mcp, slide_numbers,
          slide_safety, slide_limits)


def build(path: str) -> int:
    """Собирает pptx. Возвращает число страниц — для проверки из теста."""
    prs = new_deck()
    for make in SLIDES:
        make(prs)
    prs.save(path)
    print(f"сохранено: {path} · слайдов: {len(prs.slides)}")
    return len(prs.slides)


# ─────────────────────────────────────────────────────────── экспорт в PDF
# Зачем второй формат: pptx открывается только там, где есть PowerPoint, и
# вёрстка зависит от шрифтов машины. PDF открывается везде, выглядит одинаково
# и весит в разы меньше — им и показывать. Собирается тем же кодом слайдов.

PDF_W, PDF_H = 960, 540   # 16:9: те же 13,33 × 7,5 дюйма в масштабе 72 dpi
PT = 72.0                 # дюйм pptx → пункты PDF (1 дюйм = 72 pt)
EMU_PER_INCH = 914400     # Inches() из python-pptx возвращает EMU, не дюймы
LINE_SPACING = 1.32       # межстрочный интервал как доля кегля

FONT_DIRS = ("/usr/share/fonts/truetype/dejavu/", "C:/Windows/Fonts/", "/Library/Fonts/")
FONT_FILES = {
    "sans": "DejaVuSans.ttf",
    "sans-bold": "DejaVuSans-Bold.ttf",
    "mono": "DejaVuSansMono.ttf",
    "mono-bold": "DejaVuSansMono-Bold.ttf",
}
# В Windows DejaVu может отсутствовать — берём близкие по метрикам системные.
WINDOWS_FALLBACK = {
    "sans": "segoeui.ttf",
    "sans-bold": "segoeuib.ttf",
    "mono": "consola.ttf",
    "mono-bold": "consolab.ttf",
}


def _register_fonts() -> dict:
    """Регистрирует в reportlab шрифты с кириллицей и возвращает их имена.

    Без TTF-шрифта reportlab рисует кириллицу пустыми квадратами, поэтому
    отсутствие шрифта — ошибка сборки, а не молчаливый дефект PDF.
    """
    from pathlib import Path

    found = {}
    for key, filename in FONT_FILES.items():
        for directory in FONT_DIRS:
            for name in (filename, WINDOWS_FALLBACK[key]):
                path = Path(directory) / name
                if path.exists():
                    found[key] = str(path)
                    break
            if key in found:
                break

    if "sans" not in found or "sans-bold" not in found:
        raise RuntimeError(
            "не найден шрифт с кириллицей: нужен DejaVu (fonts-dejavu-core) "
            "или Segoe UI. Без него PDF выйдет с пустыми квадратами."
        )

    registry = {}
    for key, path in found.items():
        name = f"deck-{key}"
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, path))
        registry[key] = name
    # Курсив в макете не используется; если встретится — уводим на базовый.
    registry["sans-italic"] = registry["sans"]
    registry["sans-bold-italic"] = registry["sans-bold"]
    return registry


def _color(value):
    """RGBColor из pptx → Color из reportlab."""
    return Color(value[0] / 255, value[1] / 255, value[2] / 255)


class _PdfStyle:
    """Оформление фигуры (заливка или обводка) в терминах python-pptx.

    Код rect() пишет в стиль так же, как в pptx: `shape.fill.solid()`,
    `shape.fill.fore_color.rgb = цвет`. Здесь те же вызовы складывают цвет в
    состояние фигуры, а рисует она уже по готовому состоянию.
    """

    def __init__(self, shape, target):
        self.shape = shape
        self.target = target  # "fill" или "line"

    @property
    def fill(self):
        """`shape.line.fill.background()` — «линии нет»."""
        return self

    # методы, которые есть у pptx и которые нам не нужны
    def background(self):
        return self

    def solid(self):
        return self

    @property
    def fore_color(self):
        return self

    @property
    def color(self):
        return self

    @property
    def rgb(self):
        return self.shape.state[self.target]

    @rgb.setter
    def rgb(self, value):
        self.shape.state[self.target] = value

    @property
    def width(self):
        return self.shape.state["line_width"]

    @width.setter
    def width(self, value):
        # из pptx приходит Pt(0.75) — это EMU (9525), а не пункты: без
        # перевода в pt линия толщиной 9525 pt залила бы всю страницу
        self.shape.state["line_width"] = float(getattr(value, "pt", value) or 0)


class _PdfShape:
    """Прямоугольник из pptx-разметки, нарисованный в PDF."""

    def __init__(self, slide, x, y, w, h):
        # дюймы → пункты: дальше всё считается в одной единице (pt)
        self.slide = slide
        self.x, self.y, self.w, self.h = x * PT, y * PT, w * PT, h * PT
        self.state = {"fill": None, "line": None, "line_width": 0.75}
        # shadow.inherit = False — у PDF теней нет вовсе
        self.shadow = self

    @property
    def fill(self):
        return _PdfStyle(self, "fill")

    @property
    def line(self):
        return _PdfStyle(self, "line")

    @property
    def inherit(self):
        return True

    @inherit.setter
    def inherit(self, _value):
        pass

    def draw(self):
        pdf = self.slide.pdf
        # pptx считает от левого верхнего угла, PDF — от левого нижнего
        x = self.x
        y = PDF_H - (self.y + self.h)
        w, h = self.w, self.h
        fill = self.state["fill"]
        line = self.state["line"]
        if fill is not None:
            pdf.setFillColor(_color(fill))
            pdf.rect(x, y, w, h, stroke=0, fill=1)
        if line is not None:
            pdf.setStrokeColor(_color(line))
            pdf.setLineWidth(max(0.8, self.state["line_width"]))
            pdf.rect(x, y, w, h, stroke=1, fill=0)


class _PdfPara:
    def __init__(self):
        self.runs = []
        self.alignment = PP_ALIGN.LEFT
        self._space_after = 0.0

    @property
    def space_after(self):
        return self._space_after

    @space_after.setter
    def space_after(self, value):
        # сюда приходит Pt(6) из python-pptx — это EMU, а не пункты
        self._space_after = float(getattr(value, "pt", value) or 0)

    def add_run(self):
        run = _PdfRun()
        self.runs.append(run)
        return run


class _PdfRun:
    """Кусок текста с оформлением — как run в python-pptx."""

    def __init__(self):
        self.text = ""
        self.size = 12.0
        self.bold = False
        self.name = ""
        self.color = None

    @property
    def font(self):
        return _PdfFont(self)

    @property
    def color_setter(self):
        return self

    @property
    def rgb(self):
        return self.color

    @rgb.setter
    def rgb(self, value):
        self.color = value


class _PdfFont:
    """`run.font.color.rgb = ...` и `run.font.size/bold/name` в терминах PDF."""

    def __init__(self, run):
        self.run = run

    @property
    def color(self):
        return self.run

    @property
    def size(self):
        return self.run.size

    @size.setter
    def size(self, value):
        # Pt(...) — это EMU; .pt отдаёт пункты, обычное число тоже пункты
        self.run.size = float(getattr(value, "pt", value) or 0)

    @property
    def bold(self):
        return self.run.bold

    @bold.setter
    def bold(self, value):
        self.run.bold = bool(value)

    @property
    def name(self):
        return self.run.name

    @name.setter
    def name(self, value):
        self.run.name = str(value)


class _PdfFrame:
    def __init__(self, box):
        self.box = box
        self.paragraphs = [_PdfPara()]
        self.word_wrap = True
        self.vertical_anchor = MSO_ANCHOR.TOP
        # поля в pptx по умолчанию 0,1 дюйма; в слайдах они обнуляются
        self.margin_left = self.margin_right = self.margin_top = self.margin_bottom = 0

    def add_paragraph(self):
        para = _PdfPara()
        self.paragraphs.append(para)
        return para

    def render(self):
        """Раскладывает параграфы сверху вниз, переносит строки по ширине рамки."""
        slide = self.box.slide
        pdf = slide.pdf
        y = self.box.y  # верх рамки, координаты PDF считаются сверху вниз
        for para in self.paragraphs:
            for run in para.runs:
                if not run.text:
                    continue
                key = "mono" if run.name == MONO else "sans"
                key += "-bold" if run.bold else ""
                font = slide.fonts.get(key) or slide.fonts["sans"]
                size = run.size
                pdf.setFont(font, size)
                pdf.setFillColor(_color(run.color or INK))
                for chunk in _wrap(run.text, font, size, self.box.w):
                    width = pdfmetrics.stringWidth(chunk, font, size)
                    if para.alignment == PP_ALIGN.RIGHT:
                        pdf.drawString(self.box.x + self.box.w - width, PDF_H - y - size, chunk)
                    elif para.alignment == PP_ALIGN.CENTER:
                        pdf.drawString(self.box.x + (self.box.w - width) / 2, PDF_H - y - size, chunk)
                    else:
                        pdf.drawString(self.box.x, PDF_H - y - size, chunk)
                    y += size * LINE_SPACING
            y += para.space_after


def _wrap(text, font, size, max_width):
    """Перенос по словам под ширину рамки. Явные \n — жёсткий перенос."""
    lines = []
    for raw in str(text).split("\n"):
        current = ""
        for word in raw.split(" "):
            candidate = f"{current} {word}" if current else word
            if not current or pdfmetrics.stringWidth(candidate, font, size) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


class _PdfText:
    """Текстовое поле pptx, отрисованное в PDF."""

    def __init__(self, slide, x, y, w, h):
        self.slide = slide
        # дюймы → пункты, как и у фигур: ширина рамки сразу в pt
        self.x, self.y, self.w, self.h = x * PT, y * PT, w * PT, h * PT
        self.frame = _PdfFrame(self)

    @property
    def text_frame(self):
        return self.frame

    @property
    def has_text_frame(self):
        return True


class _PdfSlide:
    """Слайд, который вместо pptx-объектов копит объекты PDF.

    Нужен, чтобы общие rect/text и функции slide_* писали в PDF тем же кодом,
    что и в pptx: иначе каждый слайд пришлось бы вести в двух версиях, и
    форматы начали бы расходиться.
    """

    def __init__(self, fonts):
        self.pdf = None
        self.fonts = fonts
        self.objects = []

    @property
    def shapes(self):
        """`slide.shapes.add_shape(...)` как в pptx: методы те же, что ниже."""
        return self

    def add_shape(self, _kind, left, top, width, height):
        # Inches() → EMU; переводим в дюймы, дальше всё считается в дюймах
        shape = _PdfShape(self, float(left) / EMU_PER_INCH, float(top) / EMU_PER_INCH,
                          float(width) / EMU_PER_INCH, float(height) / EMU_PER_INCH)
        self.objects.append(shape)
        return shape

    def add_textbox(self, left, top, width, height):
        box = _PdfText(self, float(left) / EMU_PER_INCH, float(top) / EMU_PER_INCH,
                       float(width) / EMU_PER_INCH, float(height) / EMU_PER_INCH)
        self.objects.append(box)
        return box


class _PdfSlideList(list):
    """Список слайдов с методом add_slide — как prs.slides у python-pptx."""

    def __init__(self, fonts):
        super().__init__()
        self.fonts = fonts

    def add_slide(self, _layout=None):
        slide = _PdfSlide(self.fonts)
        self.append(slide)
        return slide


class _PdfDeck:
    """Вместо Presentation(): тот же `prs.slides.add_slide(...)`, но в PDF."""

    def __init__(self, fonts):
        self.slides = _PdfSlideList(fonts)
        self.slide_layouts = (None,) * 7  # в pptx индекс 6 — пустой макет


def build_pdf(pdf_path: str) -> int:
    """Собирает те же 12 слайдов в PDF. Заметки докладчика в PDF не попадают.

    Возвращает число страниц — для проверки из теста, что формат не отстал.
    """
    deck = _PdfDeck(_register_fonts())
    for make in SLIDES:
        make(deck)

    pdf = canvas.Canvas(pdf_path, pagesize=(PDF_W, PDF_H))
    pdf.setTitle("Навигатор медицинских доказательств — Суворов Степан")
    pdf.setAuthor("Суворов Степан")
    for slide in deck.slides:
        slide.pdf = pdf
        # сначала подложки и линии, потом текст — иначе панели закроют буквы
        for obj in slide.objects:
            if isinstance(obj, _PdfShape):
                obj.draw()
        for obj in slide.objects:
            if isinstance(obj, _PdfText):
                obj.frame.render()
        pdf.showPage()
    pdf.save()
    print(f"сохранено: {pdf_path} · страниц: {len(deck.slides)}")
    return len(deck.slides)


if __name__ == "__main__":
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    build(str(root / "Суворов_Степан_Александрович.pptx"))
    build_pdf(str(root / "Суворов_Степан_Александрович.pdf"))
