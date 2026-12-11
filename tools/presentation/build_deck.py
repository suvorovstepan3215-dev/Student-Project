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
            ("7 + 25 инструментов MCP", 12, True, RGBColor(0x8F, 0xC2, 0xC9)),
            ("качество поиска требует проверки", 12, True, RGBColor(0x8F, 0xC2, 0xC9)),
        ],
        align=PP_ALIGN.RIGHT,
    )

    notes(s, 'Откройте с проблемы: языковая модель может отвечать без источника. Проект помогает находить фрагменты и показывает ограничения. Это учебный прототип, не медицинское изделие.')
    return s


# ─────────────────────────────────────────────────────── 2. проблема
def slide_problem(prs):
    s = blank(prs)
    header(s, "Что не так с «просто спросить у модели»", kicker="проблема", number=3)

    items = [
        ("Отвечает уверенно", "и когда знает, и когда не знает. Тон ответа не зависит от наличия факта."),
        ("Не показывает источник", "проверить утверждение нечем: ссылка на «исследования» — не ссылка."),
        ("Не умеет молчать", "на вопрос без ответа всё равно выдаёт правдоподобный текст."),
    ]
    y = 2.15
    for title, body in items:
        rect(s, 0.9, y, 5.5, 0.02, fill=LINE)
        text(s, 0.9, y + 0.22, 5.5, 0.35, runs=[(title, 17, True, INK)])
        text(s, 0.9, y + 0.62, 5.4, 0.75, runs=[(body, 12.5, False, MUTED)])
        y += 1.62

    rect(s, 6.95, 2.15, 5.5, 3.5, fill=PANEL)
    text(
        s, 7.4, 2.5, 4.7, 2.9,
        runs=[
            ("Правило, на котором", 13, True, ACCENT),
            ("построен весь проект", 13, True, ACCENT),
        ],
        space_after=10,
    )
    text(
        s, 7.4, 3.35, 4.7, 1.9,
        runs=[
            ("Молчание лучше", 25, True, INK),
            ("правдоподобного", 25, True, INK),
            ("ответа.", 25, True, INK),
        ],
        space_after=0,
    )
    text(s, 7.4, 5.05, 4.7, 0.5, runs=[("Ограниченные правила отказа помогают не выдавать догадку за ответ.", 10.5, False, MUTED)])

    notes(
        s,
        "Три пункта — по одному предложению каждый, не объясняйте.\n\n"
        "«Языковая модель не различает, где знает, а где нет. И на медицинском вопросе это дороже, чем отказ.»\n\n"
        "Правая панель — ваш главный тезис. Скажите его и сделайте паузу. Дальше весь доклад — доказательства "
        "этого правила.",
    )
    return s


# ─────────────────────────────────────────────────────── 2. цели
def slide_goals(prs):
    s = blank(prs)
    header(s, "Цели проекта", kicker="зачем", number=2)

    goals = [
        ("1", "Отвечать только по найденным фрагментам", "каждое утверждение — со ссылкой на id, у фрагмента видны источник, год и версия"),
        ("2", "Не отвечать, когда опоры нет", "отказ решается до вызова модели, а не редактируется после"),
        ("3", "Держать агента в рамках", "политика разрешено / спросить / запрещено, лимит шагов, пауза и подпись врача"),
        ("4", "Сделать это проверяемым", "метрики, трасса каждого шага и тесты — а не «на глаз выглядит хорошо»"),
    ]
    y = 2.05
    for number, title, body in goals:
        text(s, 0.9, y - 0.04, 0.6, 0.5, runs=[(number, 22, True, ACCENT2)])
        text(s, 1.6, y, 6.2, 0.4, runs=[(title, 15, True, INK)])
        text(s, 1.6, y + 0.42, 6.1, 0.5, runs=[(body, 11.5, False, MUTED)])
        rect(s, 0.9, y + 0.98, 6.9, 0.015, fill=LINE)
        y += 1.2

    rect(s, 8.15, 2.05, 4.3, 3.6, fill=PANEL)
    text(
        s, 8.5, 2.35, 3.7, 3.1,
        runs=[
            ("Тема работы", 11, True, ACCENT),
            ("Справочный чат по клиническим рекомендациям", 17, True, INK),
            ("Ответы только из базы фрагментов, со ссылкой на фрагмент и с остановкой, когда опоры нет.", 11.5, False, MUTED),
            ("Предмет — навигация по медицинским доказательствам, а не постановка диагноза.", 10.5, False, ACCENT),
        ],
        space_after=9,
    )

    notes(
        s,
        "Двадцать секунд, не больше. Здесь задача формулируется один раз, дальше — доказательства.\n\n"
        "«Четыре цели. Первая и вторая — технические: отвечать только по найденному и молчать, когда не "
        "найдено. Третья — про агента: он не должен выйти за рамки самовольно. Четвёртая — про честность: "
        "любое из первых трёх утверждений должно проверяться командой, а не на слово.\n\n"
        "Тема — справочный чат по клиническим рекомендациям. Не диагноз и не лечение: навигация по тому, "
        "что написано в источниках.»",
    )
    return s


# ──────────────────────────────────────────────── 3. что выполнено
def slide_product(prs):
    s = blank(prs)
    header(s, "Что выполнено", kicker="результат", number=4)

    cards = [
        ("RAG и векторная база", "Справочник: 9 документов, 15 фрагментов · SQLite + E5 · порог и top-k", ACCENT),
        ("Отказ вместо догадки", "проверка опоры · «нет в базе» при отказе · устаревшая редакция отфильтрована", ACCENT),
        ("Harness", "отдельный цикл · allow / ask / deny из YAML · лимит шагов · трасса JSONL", ACCENT2),
        ("Скиллы", "5 по спецификации agentskills.io · validate 5/5 · два уровня чтения · скрипт только из своего каталога", ACCENT),
        ("MCP", "два своих сервера: 25 и 7 инструментов · схемы закрыты · стадия по введённой СКФ и поиск — на сервере", ACCENT2),
        ("Веб-чат", "история диалога · панель фрагментов с id и версией · причина и шаг остановки видны", ACCENT),
    ]
    positions = [(0.9, 2.1), (4.85, 2.1), (8.8, 2.1), (0.9, 4.35), (4.85, 4.35), (8.8, 4.35)]
    for (title, body, color), (x, y) in zip(cards, positions):
        rect(s, x, y, 3.7, 1.95, fill=PANEL)
        rect(s, x, y, 3.7, 0.07, fill=color)
        text(s, x + 0.28, y + 0.3, 3.15, 0.4, runs=[(title, 13.5, True, INK)])
        text(s, x + 0.28, y + 0.78, 3.15, 1.0, runs=[(body, 10.5, False, MUTED)])

    text(
        s, 0.9, 6.6, 11.5, 0.4,
        runs=[("E5 · 5 скиллов · MCP · пороги поиска и найденные фрагменты на экране", 11, True, ACCENT)],
    )

    notes(s, 'Шесть компонентов: RAG, отказ, отдельный harness, навыки, MCP и веб-чат. У справочника девять документов и пятнадцать фрагментов; его поиск по E5 не надо путать с гибридным поиском навигатора. Связь чата с отдельным harness не является сквозной.')
    return s


# ───────────────────────────────────────────────────── 4. архитектура
def slide_arch(prs):
    s = blank(prs)
    header(s, "Путь вопроса", kicker="как работает", number=5)

    steps = [
        ("Вопрос", "русский, свободная форма"),
        ("Сбор", "публичные источники"),
        ("Нарезка", "около 700 символов"),
        ("Поиск", "BM25 + вектор + RRF"),
        ("Отказ", "решается до модели"),
        ("Ответ", "ссылки на фрагменты"),
        ("Проверка", "ссылки и утверждения"),
    ]
    width, gap = 1.48, 0.17
    x = 0.9
    for title, sub in steps:
        color = ACCENT2 if title == "Отказ" else PANEL
        mark = WHITE if title == "Отказ" else INK
        rect(s, x, 2.35, width, 1.5, fill=color, line=None if title == "Отказ" else LINE)
        text(s, x + 0.1, 2.55, width - 0.2, 0.35, runs=[(title, 12.5, True, mark)], align=PP_ALIGN.CENTER)
        text(s, x + 0.1, 2.97, width - 0.2, 0.75, runs=[(sub, 9.5, False, mark)], align=PP_ALIGN.CENTER)
        x += width + gap

    # стрелки — отдельным проходом, поверх плашек
    x = 0.9 + width
    for _ in range(len(steps) - 1):
        text(s, x + 0.01, 2.98, gap - 0.02, 0.35, runs=[("›", 18, True, MUTED)], align=PP_ALIGN.CENTER)
        x += width + gap

    rect(s, 0.9, 4.25, 11.5, 0.02, fill=LINE)

    text(
        s, 0.9, 4.55, 5.5, 2.0,
        runs=[
            ("Почему отказ стоит до модели", 13.5, True, ACCENT2),
            ("Если опоры нет, финальный пересказ не вызывается. При включённом втором поиске модель могла помочь сформулировать запрос.", 12, False, MUTED),
        ],
        space_after=8,
    )
    text(
        s, 6.95, 4.55, 5.4, 1.1,
        runs=[
            ("Почему проверка стоит после", 13.5, True, ACCENT),
            ("Ссылки сверяются с выданными номерами; эвристика сравнивает утверждения с текстом. Это не доказательство достоверности.", 12, False, MUTED),
        ],
        space_after=8,
    )

    # Полоса «что ещё стоит между сбором и моделью» — заполняет низ и по делу
    rect(s, 0.9, 5.95, 11.45, 0.02, fill=LINE)
    text(s, 0.9, 6.15, 11.5, 0.3, runs=[("МЕЖДУ СБОРОМ И МОДЕЛЬЮ", 9.5, True, MUTED)])
    items = [
        ("Расширение запроса", "вопрос + классы + понятия"),
        ("Дедупликация", "DOI · PMID · NCT"),
        ("Фильтр по понятиям", "проверка понятий вопроса"),
        ("Статус редакции", "отозванная не попадает"),
    ]
    x = 0.9
    for name, body in items:
        text(s, x, 6.5, 2.75, 0.3, runs=[(name, 11.5, True, INK)])
        text(s, x, 6.78, 2.75, 0.3, runs=[(body, 10, False, MUTED)])
        x += 2.9

    notes(s, 'Схема относится к ИИ-помощнику RAG: источники, фрагменты, BM25 и E5, отказ, затем финальный пересказ и проверка. При включённом втором поиске модель может вызываться до получения источников для формулировки запроса. Проверки ограничены.')
    return s


# ─────────────────────────────────────────────── 5. RAG: что в конвейере
def slide_rag(prs):
    s = blank(prs)
    header(s, "RAG: что происходит до модели", kicker="как работает", number=6)

    rows = [
        ("1", "Нарезка", "по предложениям · ориентир 700 символов · ID, источник, дата, версия"),
        ("2", "BM25", "k1 = 1.5 · b = 0.75 · усечение слов до 6 знаков вместо морфологии"),
        ("3", "Вектор", "multilingual-e5-small · 384 измерения · L2-норма · локально"),
        ("4", "RRF", "слияние по позициям: Σ 1/(60 + место) · шкалы несравнимы, поэтому баллы не складываем"),
        ("5", "Приоритет", "на вопрос про эффект: метаанализ 4 · РКИ 3 · наблюдение 2 · протокол без результатов 0"),
        ("6", "Бюджет", "до 6000 знаков и 8 фрагментов · пресет меняет оба числа сразу: 3000/5, 6000/8, 9000/10"),
    ]
    y = 2.05
    for num, name, body in rows:
        text(s, 0.9, y, 0.5, 0.45, runs=[(num, 15, True, ACCENT2)])
        text(s, 1.45, y, 2.2, 0.45, runs=[(name, 14, True, INK)])
        text(s, 3.55, y - 0.02, 8.8, 0.7, runs=[(body, 11.5, False, MUTED)])
        rect(s, 0.9, y + 0.62, 11.45, 0.01, fill=LINE)
        y += 0.78

    text(
        s, 0.9, 6.82, 11.5, 0.35,
        runs=[("Индекс собирается под вопрос; время зависит от модели и числа фрагментов.", 10.5, True, ACCENT)],
    )

    notes(s, 'Навигатор объединяет BM25 и локальный multilingual-e5-small через RRF. Для вопроса используется префикс query:, для фрагмента passage:. Размер вектора 384, нормировка L2. В справочном чате применяется отдельный поиск по косинусу. Граница 700 относится к символам и не является строгой проверкой токенов.')
    return s


# ─────────────────────────────────────────────── 6. отказ: тема важнее
def slide_refusal(prs):
    s = blank(prs)
    header(s, "Отказ: тема важнее совпадения слов", kicker="как работает", number=7)

    rect(s, 0.9, 2.1, 5.6, 1.55, fill=PANEL, line=LINE)
    text(s, 1.2, 2.3, 5.0, 0.3, runs=[("БЫЛО", 10, True, MUTED)])
    text(
        s, 1.2, 2.62, 5.0, 0.95,
        runs=[("По совпадению отдельных слов можно ошибочно выбрать близкую, но другую тему.", 12.5, False, INK)],
    )

    rect(s, 0.9, 3.85, 5.6, 1.9, fill=RGBColor(0xFB, 0xEE, 0xE7))
    text(s, 1.2, 4.05, 5.0, 0.3, runs=[("ЧТО СЛУЧИЛОСЬ", 10, True, ACCENT2)])
    text(
        s, 1.2, 4.35, 5.05, 1.3,
        runs=[
            ("Вопрос объединяет несколько понятий →", 12.5, False, INK),
            ("найденный фрагмент может раскрывать только часть.", 12.5, True, ACCENT2),
        ],
        space_after=6,
    )

    text(
        s, 6.95, 2.1, 5.4, 3.6,
        runs=[
            ("ТЕПЕРЬ", 10, True, ACCENT),
            ("При отсутствии распознанного обязательного понятия возможен отказ.", 16, True, INK),
            ("Слова совпали, темы в источниках нет. Врач увидел бы не «нет данных», а чужой ответ по похожим словам.", 12, False, MUTED),
        ],
        space_after=12,
    )

    rect(s, 0.9, 6.05, 11.45, 0.02, fill=LINE)
    text(
        s, 0.9, 6.2, 11.5, 0.5,
        runs=[("Точность отказов и выбранные пороги требуют повторной проверки после изменения поиска.", 11.5, False, MUTED)],
    )

    notes(s, 'Покажите, почему совпадение слов не гарантирует ответа. Проверки обязательных понятий и пороги ограничены и могут ошибаться. Старые оценки после изменения поиска нуждаются в повторной проверке.')
    return s


# ────────────────────────────────────── 7. что уходит в модель
def slide_prompt(prs):
    s = blank(prs)
    header(s, "Что именно уходит в модель", kicker="как работает", number=8)

    rect(s, 0.9, 2.05, 11.45, 4.1, fill=RGBColor(0x1A, 0x25, 0x2E))
    text(
        s, 1.25, 2.28, 10.9, 3.7,
        runs=[
            ("system  —  инструкции модели", 11, True, RGBColor(0x8F, 0xC2, 0xC9)),
            ("Отвечай ТОЛЬКО по фрагментам · после каждого утверждения [n] · запрещено: диагноз, лечение, доза · ответ 3–6 предложений + «Ограничения:»", 11.5, False, RGBColor(0xD6, 0xE3, 0xE8)),
            ("", 6, False, WHITE),
            ("user  —  вопрос и найденные фрагменты", 11, True, RGBColor(0x8F, 0xC2, 0xC9)),
            ("Вопрос: что известно о влиянии метформина на сердечно-сосудистые исходы?", 11.5, False, RGBColor(0xD6, 0xE3, 0xE8)),
            ("", 4, False, WHITE),
            ("[1] Клиническая рекомендация: диабет 2 типа, 2024", 11.5, True, RGBColor(0xF2, 0xC5, 0xA8)),
            ("(учебная редакция · версия 2024) · сокращённый пример фрагмента…", 10.5, False, RGBColor(0xA9, 0xBD, 0xC5)),
            ("[2] Renal function monitoring before metformin initiation", 11.5, True, RGBColor(0xF2, 0xC5, 0xA8)),
            ("(учебная запись · версия 2022) · пример текста аннотации…", 10.5, False, RGBColor(0xA9, 0xBD, 0xC5)),
            ("[3] Metformin versus placebo… (clinicaltrials · протокол без результатов)", 11.5, False, RGBColor(0x8A, 0x9E, 0xA6)),
        ],
        space_after=5,
    )

    text(
        s, 0.9, 6.4, 5.6, 0.7,
        runs=[("Фрагменты — в сообщении пользователя. Системная инструкция не гарантирует защиту от подмены.", 11, False, MUTED)],
    )
    text(
        s, 6.95, 6.4, 5.4, 0.7,
        runs=[("Бюджет контекста зависит от настроек · ссылки проверяются после ответа", 11, True, ACCENT)],
    )

    notes(s, 'На слайде условная схема, а не точный сохранённый запрос. В генеративную модель передаются вопрос и найденные фрагменты. Системная инструкция не исключает ошибок или подмены. В справочном чате распознанные числовые вопросы обходят LLM и показывают цитату.')
    return s


# ───────────────────────────────────────────────────────── 8. MCP
def slide_mcp(prs):
    s = blank(prs)
    header(s, "MCP: система как набор инструментов", kicker="как работает", number=9)

    left = [
        ("7 инструментов", "клинические калькуляторы: ИМТ, СКФ, GCS, qSOFA, NEWS2, CHA₂DS₂-VASc"),
        ("25 инструментов", "поиск по каждому источнику, граф цитирований, противоречия, проверка утверждений"),
        ("Два транспорта", "stdio по умолчанию (весь проект) · SSE как опция у сервера калькуляторов"),
    ]
    y = 2.1
    for title, body in left:
        text(s, 0.9, y, 5.4, 0.4, runs=[(title, 18, True, ACCENT)])
        text(s, 0.9, y + 0.42, 5.4, 0.75, runs=[(body, 11.5, False, MUTED)])
        y += 1.42

    rect(s, 6.95, 2.05, 5.4, 4.15, fill=PANEL)
    text(
        s, 7.3, 2.35, 4.75, 3.6,
        runs=[
            ("Зачем протокол, а не функция", 12.5, True, INK),
            ("Схема параметров передаётся клиенту автоматически — из аннотаций типов. Схема и проверка параметров позволяют отклонить значения за допустимыми пределами.", 11.5, False, MUTED),
            ("Инструмент живёт отдельным процессом: его можно отдать агенту, не отдавая базу и сеть.", 11.5, False, MUTED),
            ("Пометка «только чтение» видна клиенту — вызов разрешается без подтверждения человека.", 11.5, False, MUTED),
        ],
        space_after=11,
    )

    text(
        s, 0.9, 6.5, 11.5, 0.4,
        runs=[("Проверено не моками: тест поднимает настоящий stdio-сервер и проходит handshake, список инструментов, вызов и ответ с ошибкой.", 10.5, False, MUTED)],
    )

    notes(s, 'Покажите локальные инструменты и отдельные серверы. egfr_stage классифицирует введённую СКФ и не рассчитывает её из креатинина. MCP вызывается отдельным harness; чат не запускает оба инструмента автоматически в одном диалоге.')
    return s


# ──────────────────────────────────────────────────────── 9. цифры
def slide_numbers(prs):
    s = blank(prs)
    header(s, "Проверка качества и ограничения", kicker="что получилось", number=10)

    cells = [
        ("E5", "локальная модель\nэмбеддингов", ACCENT),
        ("384", "размер вектора\nфрагмента", ACCENT),
        ("5", "скиллов\nдля проверки", ACCENT),
        ("2", "MCP-сервера\nв проекте", ACCENT2),
    ]
    x = 0.9
    for value, label, color in cells:
        rect(s, x, 2.1, 2.75, 1.85, fill=PANEL)
        text(s, x + 0.25, 2.35, 2.25, 0.7, runs=[(value, 30, True, color)])
        text(
            s, x + 0.25, 3.05, 2.3, 0.75,
            runs=[(line, 10.5, False, MUTED) for line in label.split("\n")],
            space_after=1,
        )
        x += 2.95

    rect(s, 0.9, 4.35, 11.45, 0.02, fill=LINE)

    text(
        s, 0.9, 4.6, 5.5, 2.3,
        runs=[
            ("Почему важен размер набора", 13, True, ACCENT2),
            ("Маленький набор вопросов может давать слишком оптимистичные оценки качества поиска.", 11.5, False, MUTED),
            ("Нужны размеченные вопросы с ответом и без него.", 11.5, True, INK),
        ],
        space_after=8,
    )
    text(
        s, 6.95, 4.6, 5.4, 2.3,
        runs=[
            ("Проверка после изменений", 13, True, ACCENT),
            ("После перехода на E5 и изменения поиска старые результаты не подтверждают новое качество.", 11.5, False, MUTED),
            ("Перепроверить пороги и ошибки на локальном ноутбуке.", 11.5, True, INK),
        ],
        space_after=8,
    )

    notes(s, 'На слайде характеристики, а не новая оценка качества. После изменения поиска старые метрики и пороги надо перепроверить на размеченном наборе. Настоящая E5 и GigaChat должны быть проверены на ноутбуке.')
    return s


# ──────────────────────────────────────────────── 10. безопасность
def slide_safety(prs):
    s = blank(prs)
    header(s, "Что система не делает", kicker="границы и защита", number=11)

    left = [
        ("Не ставит диагноз", "и не назначает лечение — записано в системный промпт и проверяется тестом"),
        ("Не подбирает дозу", "и не оценивает безопасность для конкретного пациента"),
        ("Приватность", "ключи — в памяти сессии; не вводите реальные данные пациентов"),
    ]
    y = 2.1
    for title, body in left:
        text(s, 0.9, y, 5.4, 0.35, runs=[(title, 15, True, INK)])
        text(s, 0.9, y + 0.38, 5.4, 0.55, runs=[(body, 11, False, MUTED)])
        y += 1.15

    right = [
        ("Политика", "агент × действие → разрешено / спросить / запрещено; для опасных — пауза и подпись врача"),
        ("Подпись", "подтверждение БЕЗ подписи не проходит — закрыто тестом, а не только интерфейсом"),
        ("Сеть", "только http/https и стандартные порты; запрет localhost и приватных адресов; адрес пиннится при соединении"),
    ]
    y = 2.1
    for title, body in right:
        text(s, 6.95, y, 5.4, 0.35, runs=[(title, 15, True, ACCENT)])
        text(s, 6.95, y + 0.38, 5.4, 0.7, runs=[(body, 11, False, MUTED)])
        y += 1.15

    rect(s, 0.9, 5.75, 11.45, 0.02, fill=LINE)
    text(
        s, 0.9, 5.95, 11.5, 0.9,
        runs=[("Проверки и защитные правила ограничены; они не заменяют независимую оценку и клиническую валидацию.", 11.5, True, INK)],
    )

    notes(s, 'Правила и проверки снижают риски, но не гарантируют отсутствие опасных ответов и личных данных. Облачной модели передаются вопрос и контекст: не вводите данные пациентов. Трасса отдельного harness не идентична трассе чата.')
    return s


# ─────────────────────────────────────────────────── 11. слабое место
def slide_limits(prs):
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=RGBColor(0x0E, 0x2A, 0x33))
    rect(s, 0, 0, 0.16, H, fill=ACCENT2)

    text(s, 1.2, 0.95, 10.5, 0.4, runs=[("ЧЕСТНО О СЛАБЫХ МЕСТАХ", 11, True, RGBColor(0x8F, 0xC2, 0xC9))])
    text(s, 1.2, 1.4, 10.5, 0.8, runs=[("Три вещи, которые я называю сам", 28, True, WHITE)])

    items = [
        ("Эмбеддинг", "E5 работает локально; качество поиска требует отдельной проверки на медицинских вопросах."),
        ("Корпус", "учебные и отдельные реальные записи; происхождение нужно проверять."),
        ("Слабые типы", "числа и межъязыковые утверждения требуют проверки по первоисточнику."),
    ]
    y = 2.55
    for title, body in items:
        text(s, 1.2, y, 3.0, 0.4, runs=[(title, 15, True, RGBColor(0xF2, 0xC5, 0xA8))])
        text(s, 4.35, y, 7.6, 0.7, runs=[(body, 12.5, False, RGBColor(0xB9, 0xD3, 0xD8))])
        y += 1.0

    rect(s, 1.2, 5.7, 3.2, 0.03, fill=RGBColor(0x3C, 0x5C, 0x66))
    text(
        s, 1.2, 5.95, 10.6, 1.2,
        runs=[
            ("Она показывает, где написано. Решение принимает врач.", 20, True, WHITE),
            ("Суворов Степан · курс F[26] · прототип, не медицинское изделие", 11, False, RGBColor(0x8F, 0xB2, 0xBA)),
        ],
        space_after=6,
    )

    notes(s, 'Векторный поиск и пороги требуют оценки, корпус учебный, а проверка утверждений не доказывает достоверность. Этот проект не предназначен для решений о лечении и не прошёл клиническую валидацию.')
    return s


SLIDES = (
    slide_title,
    slide_goals,
    slide_problem,
    slide_product,
    slide_arch,
    slide_rag,
    slide_refusal,
    slide_prompt,
    slide_mcp,
    slide_numbers,
    slide_safety,
    slide_limits,
)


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
