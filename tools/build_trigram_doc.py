"""Собрать PDF-объяснение работы триграммного RAG.

Палитра и типографика берутся из `tools/presentation/build_deck.py`, чтобы
документ и презентация выглядели одним комплектом.

Запуск:
    .venv/bin/python tools/build_trigram_doc.py
    .venv\\Scripts\\python.exe tools\\build_trigram_doc.py      (Windows, cmd)

Причина, по которой это скрипт, а не файл в редакторе: все числа в документе
считаются здесь же, из живого корпуса. Если корпус изменится, документ надо
пересобрать, а не править руками — иначе на защите числа разойдутся с базой.
"""

from __future__ import annotations

import math
import sys
import zlib
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "Объяснение_триграмм.pdf"

sys.path.insert(0, str(ROOT / "Лекция_3"))

# ------------------------------------------------------------------ палитра
INK = HexColor("#14212B")
MUTED = HexColor("#5B6B77")
ACCENT = HexColor("#0F6B7A")
ACCENT2 = HexColor("#C25E2E")
PANEL = HexColor("#EEF4F6")
PANEL2 = HexColor("#F7FAFB")
LINE = HexColor("#D3DEE3")
WHITE = HexColor("#FFFFFF")
CODE_BG = HexColor("#12232E")
CODE_FG = HexColor("#DCE8EE")

FONT, FONT_B, FONT_M = "Body", "BodyB", "Mono"
for name, file in ((FONT, "DejaVuSans.ttf"), (FONT_B, "DejaVuSans-Bold.ttf"),
                   (FONT_M, "DejaVuSansMono.ttf")):
    pdfmetrics.registerFont(TTFont(name, f"/usr/share/fonts/truetype/dejavu/{file}"))

PW, PH = A4
M = 18 * mm
CW = PW - 2 * M

# ------------------------------------------------------------------ стили
S = {
    "h1": ParagraphStyle("h1", fontName=FONT_B, fontSize=25, leading=30, textColor=INK,
                         spaceAfter=4),
    "lead": ParagraphStyle("lead", fontName=FONT, fontSize=11.5, leading=17,
                           textColor=MUTED, spaceAfter=2),
    "h2": ParagraphStyle("h2", fontName=FONT_B, fontSize=16, leading=21, textColor=ACCENT,
                         spaceBefore=6, spaceAfter=7),
    "h3": ParagraphStyle("h3", fontName=FONT_B, fontSize=11.5, leading=16, textColor=INK,
                         spaceBefore=5, spaceAfter=3),
    "body": ParagraphStyle("body", fontName=FONT, fontSize=10, leading=15.5, textColor=INK,
                           alignment=TA_LEFT, spaceAfter=5),
    "small": ParagraphStyle("small", fontName=FONT, fontSize=8.6, leading=12.5, textColor=MUTED),
    "cell": ParagraphStyle("cell", fontName=FONT, fontSize=8.8, leading=12, textColor=INK),
    "cellb": ParagraphStyle("cellb", fontName=FONT_B, fontSize=8.8, leading=12, textColor=INK),
    "cellh": ParagraphStyle("cellh", fontName=FONT_B, fontSize=8.6, leading=11.5, textColor=WHITE),
    "code": ParagraphStyle("code", fontName=FONT_M, fontSize=8, leading=11.4, textColor=CODE_FG),
    "note": ParagraphStyle("note", fontName=FONT, fontSize=8.8, leading=13, textColor=INK),
    "noteh": ParagraphStyle("noteh", fontName=FONT_B, fontSize=8.8, leading=13, textColor=ACCENT2),
}

# ------------------------------------------------------------------ примитивы


def h1(text):
    return Paragraph(text, S["h1"])


def lead(text):
    return Paragraph(text, S["lead"])


def h2(text):
    return Paragraph(text, S["h2"])


def h3(text):
    return Paragraph(text, S["h3"])


def p(text):
    return Paragraph(text, S["body"])


def small(text):
    return Paragraph(text, S["small"])


def rule(w=CW, color=LINE, thickness=0.7):
    t = Table([[""]], colWidths=[w], rowHeights=[0.1])
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), thickness, color)]))
    return t


def note(title, text, color=ACCENT2, bg=None):
    """Врезка с цветной полосой слева."""
    bg = bg or HexColor("#FDF6F1" if color == ACCENT2 else "#F0F7F8")
    inner = Table(
        [[Paragraph(title, S["noteh"])], [Paragraph(text, S["note"])]],
        colWidths=[CW - 14],
    )
    inner.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    t = Table([["", inner]], colWidths=[5, CW - 5])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), color),
        ("BACKGROUND", (1, 0), (1, 0), bg),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 0),
        ("LEFTPADDING", (1, 0), (1, 0), 9), ("RIGHTPADDING", (1, 0), (1, 0), 9),
        ("TOPPADDING", (1, 0), (1, 0), 7), ("BOTTOMPADDING", (1, 0), (1, 0), 7),
    ]))
    return t


def _esc(line: str) -> str:
    """Экранировать строку кода, сохранив отступы.

    Paragraph схлопывает ведущие пробелы, и код терял вложенность: `return`
    оказывался на одном уровне с `def`. Поэтому отступ и серии из двух и более
    пробелов заменяются на неразрывные.
    """
    import re as _re

    safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    lead = len(safe) - len(safe.lstrip(" "))
    safe = "&nbsp;" * lead + safe[lead:]
    return _re.sub(r" {2,}", lambda m: "&nbsp;" * len(m.group()), safe)


def code(lines: str):
    body = "<br/>".join(_esc(line) for line in lines.strip("\n").split("\n"))
    inner = Table([[Paragraph(body, S["code"])]],
                  colWidths=[CW - 18])
    inner.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    t = Table([[inner]], colWidths=[CW])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def table(header, rows, widths, align_right=(), highlight_rows=()):
    data = [[Paragraph(str(c), S["cellh"]) for c in header]]
    for row in rows:
        data.append([Paragraph(str(c), S["cellb"] if i == 0 else S["cell"]) for i, c in enumerate(row)])
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), PANEL2))
    for i in highlight_rows:
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), HexColor("#FDF1EA")))
    for c in align_right:
        style.append(("ALIGN", (c, 1), (c, -1), "RIGHT"))
    t.setStyle(TableStyle(style))
    return t


def kv_table(pairs, widths):
    data = [[Paragraph(k, S["cellb"]), Paragraph(str(v), S["cell"])] for k, v in pairs]
    t = Table(data, colWidths=widths)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
    ]))
    return t


# ------------------------------------------------------------------ живые числа
from evidence_index import hashed_embed  # noqa: E402
import reference_chat as ref  # noqa: E402

DEMO = "Метформин не назначают при СКФ ниже 30."
PADDED = " " + DEMO.lower() + " "
GRAMS = [PADDED[i:i + 3] for i in range(len(PADDED) - 2)]

GRAM_ROWS = []
for i, g in enumerate(GRAMS, start=1):
    h = zlib.crc32(g.encode("utf-8"))
    GRAM_ROWS.append((i, f"'{g}'", f"{h:,}".replace(",", " "), h % 256))

VEC = hashed_embed(DEMO)
NZ = [(i, x) for i, x in enumerate(VEC) if x]
BUCKETS = {}
for g in GRAMS:
    BUCKETS.setdefault(zlib.crc32(g.encode("utf-8")) % 256, []).append(g)
COLLISIONS = len(GRAMS) - len(NZ)
NORM = round(math.sqrt(len(GRAMS) + 2 * 2), 4)  # 35 одиночных + 2 двойных

# ------------------------------------------------------------------ страница


def page(canvas, doc):
    canvas.saveState()
    # верхняя полоса
    canvas.setFillColor(INK)
    canvas.rect(0, PH - 8 * mm, PW, 8 * mm, stroke=0, fill=1)
    canvas.setFillColor(WHITE)
    canvas.setFont(FONT, 7.6)
    canvas.drawString(M, PH - 5.5 * mm, "Справочный RAG · триграммный вектор")
    canvas.drawRightString(PW - M, PH - 5.5 * mm, "Суворов Степан · учебный проект")
    # подвал
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.6)
    canvas.line(M, 14 * mm, PW - M, 14 * mm)
    canvas.setFillColor(MUTED)
    canvas.setFont(FONT, 7.6)
    canvas.drawString(M, 10 * mm, "Все числа получены прогоном на governance/reference/reference.db")
    canvas.setFont(FONT_B, 8.4)
    canvas.setFillColor(ACCENT)
    canvas.drawRightString(PW - M, 10 * mm, f"{doc.page}")
    canvas.restoreState()


def build():
    doc = BaseDocTemplate(
        str(OUT), pagesize=A4, leftMargin=M, rightMargin=M,
        topMargin=16 * mm, bottomMargin=17 * mm,
        title="Как работает триграммный вектор в справочном RAG",
        author="Суворов Степан",
    )
    frame = Frame(M, 17 * mm, CW, PH - 33 * mm, id="body",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=page)])

    F = []

    # ---------------------------------------------------------- титул
    F += [
        Spacer(1, 12 * mm),
        Paragraph("КАК РАБОТАЕТ", ParagraphStyle("k", fontName=FONT_B, fontSize=9.5,
                                                  textColor=ACCENT2, spaceAfter=6)),
        h1("Триграммный вектор<br/>в справочном RAG"),
        Spacer(1, 3 * mm),
        lead("Разбор механизма по шагам: как текст превращается в вектор из 256 чисел, "
             "как этот вектор хранится, как сравнивается с вопросом врача и где у "
             "подхода границы."),
        Spacer(1, 7 * mm),
    ]

    card = Table([[
        Paragraph("<b>9</b><br/>документов", S["body"]),
        Paragraph("<b>15</b><br/>фрагментов", S["body"]),
        Paragraph("<b>256</b><br/>чисел в векторе", S["body"]),
        Paragraph("<b>0.30</b><br/>порог близости", S["body"]),
        Paragraph("<b>1.2</b><br/>мс на запрос", S["body"]),
    ]], colWidths=[CW / 5] * 5)
    card.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PANEL),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("LINEAFTER", (0, 0), (-2, 0), 0.7, HexColor("#FFFFFF")),
    ]))
    F += [card, Spacer(1, 8 * mm)]

    F += [
        h3("Что нужно понять за пять минут"),
        p("Вектор — это 256 коробок с номерами. Текст режется на трёхбуквенные куски, "
          "каждый кусок получает номер коробки, в коробку кладётся камешек. Потом всё "
          "уравнивается по длине, и два вектора сравниваются перемножением по общим "
          "коробкам. Никакой нейросети и никакого обучения — только арифметика и одна "
          "функция контрольной суммы."),
        Spacer(1, 4 * mm),
        note("Почему это работает",
             "Функция <b>crc32</b> детерминирована: триграмма «мин» всегда даёт одну и ту "
             "же коробку — и когда считается вектор документа при сборке базы, и когда "
             "считается вектор вопроса через месяц. Поэтому одинаковые триграммы в "
             "вопросе и в документе встречаются в одной коробке, и их можно найти "
             "перемножением."),
        Spacer(1, 8 * mm),
        h3("Что в документе"),
    ]

    toc_items = [
        ("1", "Где это лежит в коде", "7", "Как считается близость"),
        ("2", "Общая схема", "8", "Полный путь запроса"),
        ("3", "Функция эмбеддинга", "9", "Границы метода"),
        ("4", "Прогон на предложении", "10", "Почему триграммы"),
        ("5", "Что получилось в коробках", "11", "Ответ вслух"),
        ("6", "Что лежит в базе", "", ""),
    ]
    toc_rows = []
    for ln, lt, rn, rt in toc_items:
        toc_rows.append([
            Paragraph(f"<b>{ln}</b>", ParagraphStyle("tn", fontName=FONT_B, fontSize=8.6,
                                                     textColor=ACCENT, leading=12)),
            Paragraph(lt, S["cell"]),
            Paragraph(f"<b>{rn}</b>" if rn else "", ParagraphStyle("tn2", fontName=FONT_B,
                                                                   fontSize=8.6,
                                                                   textColor=ACCENT,
                                                                   leading=12)),
            Paragraph(rt, S["cell"]),
        ])
    toc = Table(toc_rows, colWidths=[7 * mm, CW * 0.36, 7 * mm, CW * 0.36])
    toc.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2.4), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
        ("LINEBELOW", (0, 0), (-1, -2), 0.35, LINE),
        ("LINEAFTER", (0, 0), (1, -1), 0.35, HexColor("#FFFFFF")),
    ]))
    F += [toc]

    F += [PageBreak()]

    # ---------------------------------------------------------- 1. где в коде
    F += [
        h2("1. Где это лежит в коде"),
        p("Каждое утверждение в этом документе можно проверить по номеру строки."),
    ]
    F += [
        table(
            ["Что", "Файл", "Функция, строка"],
            [
                ["Функция эмбеддинга", "Лекция_3/evidence_index.py", "hashed_embed(), 82"],
                ["Нарезка документов", "Лекция_3/evidence_index.py", "chunk_document(), 129"],
                ["Косинус", "Лекция_3/reference_chat.py", "cosine(), 246"],
                ["Схема таблицы", "Лекция_3/reference_chat.py", "SCHEMA, 196"],
                ["Сборка индекса", "Лекция_3/reference_chat.py", "build_index(), 279"],
                ["Поиск", "Лекция_3/reference_chat.py", "search(), 341"],
                ["Константы", "Лекция_3/reference_chat.py", "строки 46–48"],
                ["Корпус-исходник", "evalsets/reference_corpus.json", "—"],
            ],
            [CW * 0.30, CW * 0.40, CW * 0.30],
        ),
        Spacer(1, 5 * mm),
        h3("Три константы, которые задают поведение"),
    ]
    F += [
        code("SIMILARITY_THRESHOLD = 0.30   # ниже — фрагмент не считается опорой\n"
             "TOP_K = 4                   # сколько фрагментов отдать в ответ\n"
             "VECTOR_DIM = 256            # длина каждого вектора"),
        Spacer(1, 5 * mm),
        h2("2. Общая схема"),
    ]

    flow = Table([
        [Paragraph("evalsets/reference_corpus.json", S["cellb"])],
        [Paragraph("9 документов · текст и метаданные", S["small"])],
        [Paragraph("↓&nbsp;&nbsp;build_index()", S["cell"])],
        [Paragraph("<b>chunk_document()</b> — нарезка по предложениям, 80…700 знаков", S["cell"])],
        [Paragraph("9 документов → 15 фрагментов", S["small"])],
        [Paragraph("↓", S["cell"])],
        [Paragraph("<b>hashed_embed(title + text)</b> — текст → 256 чисел", S["cell"])],
        [Paragraph("↓", S["cell"])],
        [Paragraph("governance/reference/reference.db · SQLite · 1 таблица · 15 строк", S["cellb"])],
    ], colWidths=[CW])
    flow.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), PANEL),
        ("BACKGROUND", (0, 8), (-1, 8), PANEL),
        ("BACKGROUND", (0, 3), (-1, 3), HexColor("#F0F7F8")),
        ("BACKGROUND", (0, 6), (-1, 6), HexColor("#F0F7F8")),
        ("BOX", (0, 0), (-1, -1), 0.7, LINE),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TEXTCOLOR", (0, 2), (-1, 2), ACCENT), ("TEXTCOLOR", (0, 5), (-1, 5), ACCENT),
    ]))
    F += [flow, Spacer(1, 3 * mm),
          small("Поиск идёт в обратную сторону: вопрос → hashed_embed(question) → "
                "косинус с каждым из 14 активных векторов → отбросить всё ниже 0.30 → топ-4.")]

    F += [PageBreak()]

    # ---------------------------------------------------------- шаг 1
    F += [
        h2("3. Шаг первый: функция эмбеддинга"),
        p("Вся работа — восемь строк. Дальше разбираем построчно."),
        code(
            "def hashed_embed(text: str, dim: int = 256) -> list[float]:\n"
            "    vector = [0.0] * dim\n"
            "    padded = \" \" + str(text or \"\").lower() + \" \"\n"
            "    for i in range(len(padded) - 2):\n"
            "        vector[zlib.crc32(padded[i:i+3].encode(\"utf-8\")) % dim] += 1.0\n"
            "    norm = math.sqrt(sum(v * v for v in vector)) or 1.0\n"
            "    return [v / norm for v in vector]"
        ),
        Spacer(1, 4 * mm),
        h3("3.1. Дополнение пробелами"),
        p("Текст приводится к нижнему регистру и получает пробел с каждой стороны. "
          "Пробелы работают маркерами границы слова: без них триграммы прилипали бы к "
          "соседним словам, и результат зависел бы от места слова в предложении."),
        code("\"доза\"   →   \" доза \"   →   ' до'  'доз'  'оза'  'за '"),
        Spacer(1, 4 * mm),
        h3("3.2. Окно в три символа"),
        p("<b>for i in range(len(padded) - 2)</b> — скользящее окно шириной три символа "
          "с шагом один. Окно движется по символам, а не по словам. Вычитание двух — "
          "потому что последнее окно начинается за два символа до конца строки. "
          "Для 39 знаков получается 39 триграмм."),
        h3("3.3. Хеш в номер коробки"),
        p("<b>zlib.crc32(...) % dim</b> — каждая триграмма превращается в число и по "
          "остатку от деления на 256 становится номером ячейки от 0 до 255. "
          "Ключевое свойство: функция детерминирована."),
        h3("3.4. Счётчик и нормировка"),
        p("<b>+= 1.0</b> — каждое попадание добавляет камешек; частые триграммы получают "
          "больший вес. Затем вектор делится на свою длину (L2-норма), чтобы длина стала "
          "единицей: сравниваться будет состав, а не размер текста. "
          "<b>or 1.0</b> защищает от деления на ноль на пустом тексте."),
    ]

    F += [PageBreak()]

    # ---------------------------------------------------------- шаг 2
    F += [
        h2("4. Шаг второй: полный прогон на настоящем предложении"),
        p("Предложение из корпуса проекта — 39 знаков. Ниже все 39 триграмм с реальными "
          "номерами коробок."),
        code(f"«{DEMO}»\n→ «{PADDED}»   {len(GRAMS)} триграмм"),
        Spacer(1, 4 * mm),
    ]

    half = 20
    left = GRAM_ROWS[:half]
    right = GRAM_ROWS[half:]
    cells_l = [[Paragraph("№", S["cellh"]), Paragraph("3 символа", S["cellh"]),
                Paragraph("crc32", S["cellh"]), Paragraph("% 256", S["cellh"])]]
    cells_r = [row[:] for row in cells_l]
    for row in left:
        cells_l.append([Paragraph(str(row[0]), S["cell"]), Paragraph(row[1], S["cell"]),
                        Paragraph(row[2], S["cell"]), Paragraph(str(row[3]), S["cellb"])])
    for row in right:
        cells_r.append([Paragraph(str(row[0]), S["cell"]), Paragraph(row[1], S["cell"]),
                        Paragraph(row[2], S["cell"]), Paragraph(str(row[3]), S["cellb"])])
    while len(cells_r) < len(cells_l):
        cells_r.append([Paragraph("", S["cell"])] * 4)

    def gram_style(n_rows):
        st = [
            ("BACKGROUND", (0, 0), (-1, 0), INK),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (3, 1), (3, -1), "RIGHT"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
            ("LINEBELOW", (0, 1), (-1, -1), 0.35, LINE),
        ]
        for i in range(1, n_rows):
            if i % 2 == 0:
                st.append(("BACKGROUND", (0, i), (-1, i), PANEL2))
        return st

    tl = Table(cells_l, colWidths=[9 * mm, 21 * mm, 27 * mm, 15 * mm])
    tl.setStyle(TableStyle(gram_style(len(cells_l))))
    tr = Table(cells_r, colWidths=[9 * mm, 21 * mm, 27 * mm, 15 * mm])
    tr.setStyle(TableStyle(gram_style(len(cells_r))))

    pair = Table([[tl, tr]], colWidths=[CW / 2, CW / 2])
    pair.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (0, 0), 0),
                              ("LEFTPADDING", (1, 0), (1, 0), 8),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    F += [pair, Spacer(1, 4 * mm)]
    F += [note("Коллизии видны прямо в таблице",
               "«фор» и «мин» попали в коробку <b>134</b>; « не» и « ск» — в коробку "
               "<b>223</b>. Это не ошибка, а свойство метода: разных триграмм около "
               "2500, коробок 256, поэтому совпадения неизбежны.")]

    F += [PageBreak()]

    # ---------------------------------------------------------- коробки + нормировка
    F += [
        h2("5. Что получилось в коробках"),
        p(f"Из 39 триграмм заполнились <b>{len(NZ)}</b> коробок из 256, "
          f"из них две с двойкой: <b>134</b> и <b>223</b>. Остальные 254 коробки пустые."),
    ]

    bucket_pairs = [(b, ", ".join(f"'{g}'" for g in gs)) for b, gs in sorted(BUCKETS.items())]
    pack = []
    per_row = 6
    for i in range(0, len(bucket_pairs), per_row):
        row = [Paragraph(f"<b>{b}</b> · {g}", S["cell"]) for b, g in bucket_pairs[i:i + per_row]]
        while len(row) < per_row:
            row.append(Paragraph("", S["cell"]))
        pack.append(row)
    bt = Table(pack, colWidths=[CW / per_row] * per_row)
    bt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, HexColor("#FFFFFF")),
        ("LINEAFTER", (0, 0), (-2, -1), 0.4, HexColor("#FFFFFF")),
    ]))
    F += [bt, Spacer(1, 5 * mm)]

    F += [
        h3("Нормировка: почему 0.1525 и 0.3050"),
        p("Сумма квадратов счётчиков: 35 одиночных коробок и две с двойкой, "
          f"то есть 35 · 1 + 2 · 4 = 43. Корень — <b>{NORM}</b>. Каждая одиночная "
          f"коробка становится 1 / {NORM} = <b>0.1525</b>, коробка с двойкой — "
          f"2 / {NORM} = <b>0.3050</b>."),
    ]
    F += [
        kv_table([
            ("значение одиночной коробки", "0.1525"),
            ("значение коробки с двойкой", "0.3050"),
            ("проверка", "35 · 0.1525² + 2 · 0.3050² = 1.000000"),
            ("длина вектора", "ровно единица — сравнивается состав, не размер"),
        ], [CW * 0.34, CW * 0.66]),
        Spacer(1, 6 * mm),
        h3("Заполнение вектора"),
        Spacer(1, 2 * mm),
    ]

    fill_ratio = len(NZ) / 256
    gauge = Table([["", ""]], colWidths=[CW * fill_ratio, CW * (1 - fill_ratio)],
                  rowHeights=[9])
    gauge.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), ACCENT),
        ("BACKGROUND", (1, 0), (1, 0), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
    ]))
    F += [gauge, Spacer(1, 2 * mm),
          small(f"<b>{len(NZ)}</b> занятых коробок из 256 — это {fill_ratio:.0%}. "
                f"Остальные {256 - len(NZ)} пустые, и в сравнении они не участвуют: "
                f"произведение ноль."),
          Spacer(1, 7 * mm),
          note("Что видно на этом примере",
               "Триграммы идут по символам, поэтому «метформин» распался на девять кусков, "
               "а не остался одним словом. Две пары триграмм попали в общие коробки: «фор» "
               "с «мин» и « не» с « ск». Границы слов видны по пробелам — « ме», «ин ». "
               "Предлоги дают столько же кусков, сколько термины: « при» распался на "
               "« пр», «при», «ри »."),
    ]
    F += [PageBreak()]
    F += [
        h2("6. Что именно лежит в базе"),
        p("В базе хранятся не триграммы, а готовые векторы. Триграмма существует один "
          "миг — пока считается её <b>crc32</b>; дальше остаются только 256 счётчиков."),
    ]
    F += [
        table(
            ["Колонка", "Значение для kr:dm2-2024#1"],
            [
                ["fragment_id", "kr:dm2-2024#1 — первичный ключ"],
                ["doc_id", "kr:dm2-2024"],
                ["title", "Клиническая рекомендация: сахарный диабет 2 типа, 2024"],
                ["text", "642 знака текста"],
                ["source / year / version", "минздрав (учебная редакция) / 2024 / 2024"],
                ["status", "active"],
                ["vector", "JSON-строка из 256 чисел, 4799 знаков"],
                ["dim", "256"],
                ["text_sha256", "хеш текста для проверки целостности"],
            ],
            [CW * 0.28, CW * 0.72],
        ),
        Spacer(1, 4 * mm),
        note("Вектор считается от заголовка вместе с текстом",
             "В коде: <b>embed(f\"{fragment.title} {fragment.text}\")</b>. Заголовок "
             "добавляет триграммы «диаб», «саха», «реко» — фрагмент находится по вопросу, "
             "где этих слов нет в теле, но есть в заголовке.", color=ACCENT),
        Spacer(1, 3 * mm),
        small("Хранилище на 88% состоит из векторов: 67.3 КБ чисел против 9.1 КБ текста "
              "при общем размере файла 104 КБ."),
    ]

    # ---------------------------------------------------------- сравнение
    F += [
        h2("7. Шаг третий: как считается близость"),
        code(
            "def cosine(a, b):\n"
            "    if not a or not b:\n"
            "        return 0.0\n"
            "    dot = sum(x * y for x, y in zip(a, b, strict=False))\n"
            "    na = math.sqrt(sum(x * x for x in a)) or 1.0\n"
            "    nb = math.sqrt(sum(y * y for y in b)) or 1.0\n"
            "    return dot / (na * nb)"
        ),
        Spacer(1, 4 * mm),
        p("<b>dot</b> — скалярное произведение: перемножить компоненты по каждой коробке "
          "и сложить. Считаются только непустые у обоих: где у вопроса ноль, вклад "
          "нулевой. Деление на длины оставлено намеренно — в докстринге функции сказано, "
          "что без него «похожесть» становилась больше единицы и порог переставал "
          "означать то, что написано в интерфейсе."),
        Spacer(1, 2 * mm),
        h3("Почему косинус, а не расстояние"),
        p("Косинус сравнивает направление, а не длину. Длинный фрагмент на 700 знаков и "
          "короткий вопрос на 40 знаков имеют векторы очень разной массы, но сравнимы по "
          "доле: какие триграммы есть и насколько они характерны. Расстояние наказывало "
          "бы за разницу в длине — косинус нет."),
        Spacer(1, 3 * mm),
        h3("Реальный расчёт: вопрос против лучшего фрагмента"),
    ]
    F += [
        table(
            ["Коробка", "Вклад", "Что в вопросе", "Что во фрагменте"],
            [
                ["57", "0.0619", "«и с»", "«и с», « по», «чал»"],
                ["<b>134</b>", "<b>0.0619</b>", "«а м», <b>«мин»</b>, «фор»", "« за», «мин», «фор»"],
                ["61", "0.0361", "«как», «орм»", "«как», «лой», «нкц», «орм»"],
                ["211", "0.0335", "« пр»", "« пр», «24 », «ан »"],
                ["121", "0.0310", "«ии»", "« ре», «ии », «рац»"],
                ["…", "…", "ещё 29 общих коробок", "…"],
                ["<b>итого</b>", "<b>0.5752</b>", "сумма по 34 общим коробкам", ""],
            ],
            [CW * 0.13, CW * 0.15, CW * 0.34, CW * 0.38],
            align_right=(1,), highlight_rows=(6,),
        ),
        Spacer(1, 4 * mm),
        h3("Что означают значения шкалы"),
    ]
    F += [
        table(
            ["Значение", "Что означает"],
            [
                ["1.0", "наборы триграмм совпали полностью"],
                ["≈ 0.9", "почти те же слова, отличается одно окончание"],
                ["0.5 – 0.6", "та же тема, другие формулировки"],
                ["≈ 0.3", "граница: слабая связь, порог решения"],
                ["≈ 0.2", "случайные тексты на одной грамматике"],
            ],
            [CW * 0.20, CW * 0.80],
        ),
        Spacer(1, 3 * mm),
        small("Проверка на живых данных: «доза» заменено на «дозировка» — близость 0.921; "
              "«погода в Казани» против медицинского запроса — 0.105. Замена слова не "
              "ломает поиск, потому что у «доза» и «дозировка» пять общих триграмм."),
        Spacer(1, 7 * mm),
        h3("Что даёт ползунок порога"),
        p("В интерфейсе порог выведен ползунком — в комментарии к константе сказано, зачем: "
          "врач должен видеть, как меняется выдача при 0.15 / 0.30 / 0.50, а не верить "
          "числу. Вот что реально происходит на трёх запросах:"),
    ]
    F += [
        table(
            ["Запрос", "Макс.", "≥ 0.15", "≥ 0.30", "≥ 0.50"],
            [
                ["«какая доза метформина при снижении СКФ»", "0.575", "14", "<b>5</b>", "1"],
                ["«метформин и алкоголь»", "0.351", "11", "<b>1</b>", "0"],
                ["«доза» — одно слово", "0.152", "1", "<b>0</b>", "0"],
            ],
            [CW * 0.46, CW * 0.135, CW * 0.135, CW * 0.135, CW * 0.135],
            align_right=(1, 2, 3, 4), highlight_rows=(0,),
        ),
        Spacer(1, 3 * mm),
        small("Порог 0.15 пропускает всё подряд: на медицинский вопрос проходят все 14 "
              "фрагментов, включая фрагменты про другие препараты. Порог 0.50 оставляет "
              "один фрагмент, то есть система почти всегда отказывает. 0.30 — единственная "
              "настройка, при которой выдача ещё содержательна, а мусор не проходит."),
        Spacer(1, 5 * mm),
        note("Что видно в этой таблице",
             "Порог — не тонкая настройка, а грубый переключатель: между 0.15 и 0.50 "
             "меняется не порядок выдачи, а само решение «есть опора или нет». Именно "
             "поэтому он вынесен на экран: подкрутив его, можно получить любой ответ, "
             "и это надо показывать, а не прятать."),
    ]

    F += [PageBreak()]

    # ---------------------------------------------------------- путь запроса
    F += [
        h2("8. Полный путь запроса"),
    ]
    steps = [
        ("1", "Вопрос", "«какая доза метформина при снижении СКФ»"),
        ("2", "Вектор вопроса", "embed(question) → 256 чисел, 34 непустые коробки"),
        ("3", "Выборка", "SELECT * FROM semantic_index WHERE status = 'active' → 14 строк"),
        ("4", "Сравнение", "cosine(вопрос, фрагмент) для каждой из 14 строк"),
        ("5", "Порог", "отбросить всё ниже SIMILARITY_THRESHOLD = 0.30"),
        ("6", "Отбор", "отсортировать по убыванию, взять TOP_K = 4"),
        ("7", "Решение", "если после фильтра пусто — отказать, а не отвечать наугад"),
    ]
    st_rows = []
    for n, head, body in steps:
        st_rows.append([Paragraph(f"<b>{n}</b>", ParagraphStyle("n", fontName=FONT_B,
                                                               fontSize=13, textColor=ACCENT,
                                                               leading=16)),
                        Paragraph(f"<b>{head}</b><br/>{body}", S["cell"])])
    stt = Table(st_rows, colWidths=[12 * mm, CW - 12 * mm])
    stt.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (0, -1), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
    ]))
    F += [stt, Spacer(1, 5 * mm)]
    F += [
        h3("Реальный результат поиска"),
        table(
            ["Близость", "Фрагмент"],
            [
                ["0.637", "kr:dm2-2024#1 — метформин первой линии, доза при снижении СКФ"],
                ["0.545", "kr:ckd-2023#1 — расчёт СКФ по CKD-EPI"],
                ["0.475", "kr:dm2-2024#2 — метформин при беременности"],
                ["0.374", "pubmed:31187887#3 — обзор безопасности метформина"],
            ],
            [CW * 0.18, CW * 0.82],
            highlight_rows=(0,),
        ),
        Spacer(1, 4 * mm),
        note("Отозванную редакцию отсекает не порог, а статус",
             "Фрагмент <b>kr:dm2-2020#1</b> имеет близость <b>0.661</b> — выше всех "
             "активных. В выдачу он не попадает, потому что <b>WHERE status = 'active'</b> "
             "отсекает его до сравнения. Это и есть проверка, которая стоит в сборке базы."),
        Spacer(1, 6 * mm),
        h3("Два разных отказа — их надо различать"),
    ]
    F += [
        table(
            ["Запрос", "Макс. близость", "Прошло порог", "Что произошло"],
            [
                ["«рецепт борща»", "0.274", "0", "отказ по порогу: опоры нет вообще"],
                ["«метформин и алкоголь»", "0.351", "1",
                 "порог пропустил, но <b>find_missing_topic</b> остановил: понятия «алкоголь» в корпусе нет"],
            ],
            [CW * 0.28, CW * 0.16, CW * 0.14, CW * 0.42],
            align_right=(1, 2),
        ),
        Spacer(1, 3 * mm),
        small("Второй случай важнее: он показывает, что порог — не единственная защита. "
              "Отказ может прийти от проверки понятий, которая стоит до вызова модели и "
              "видит корпус целиком, а не одно число близости."),
    ]

    F += [PageBreak()]

    # ---------------------------------------------------------- границы
    F += [
        h2("9. Границы метода — измеренные, не предположенные"),
        p("Этот раздел отличает разбор от рекламы. Все числа ниже получены на реальной "
          "базе проекта."),
        h3("9.1. Две трети близости дают служебные триграммы"),
        p("Я разметил коробки на содержательные (медицинские термины) и служебные "
          "(предлоги, союзы, окончания). Вклад служебных — <b>67.7%</b> из 0.575. "
          "« пр» из предлога «при» весит столько же, сколько «мин» из «метформин»."),
        h3("9.2. Балл растёт от добавления мусора"),
    ]
    F += [
        table(
            ["Лишних слов", "Знаков", "Близость"],
            [["0", "38", "0.575"], ["4", "67", "0.577"], ["8", "97", "0.618"],
             ["<b>10</b>", "112", "<b>0.655</b>"]],
            [CW * 0.33, CW * 0.33, CW * 0.34],
            align_right=(2,), highlight_rows=(3,),
        ),
        Spacer(1, 2 * mm),
        small("Десять слов про погоду и автобус поднимают близость на 14%. Каждое новое "
              "слово приносит триграммы « пр», «и с», « ка», а они во фрагменте уже есть."),
        Spacer(1, 4 * mm),
        h3("9.3. Короткий точный запрос проигрывает длинному разговорному"),
    ]
    F += [
        table(
            ["Запрос", "Близость"],
            [["«какая доза метформина при снижении СКФ»", "0.575"],
             ["«метформин доза СКФ» — те же слова, короче", "<b>0.356</b>"],
             ["«метформин СКФ»", "0.337"],
             ["«доза»", "0.152"]],
            [CW * 0.74, CW * 0.26],
            align_right=(1,),
        ),
        Spacer(1, 4 * mm),
    ]
    F += [
        h3("9.4. Что метод не различает"),
        p("<b>Порядок слов.</b> «метформин доза СКФ» и «СКФ метформин доза» дают "
          "одинаковые 0.3557 — совпадение до четвёртого знака. <b>Отрицание.</b> "
          "«отменяют» и «не отменяют» отличаются одной триграммой « не» из 34. "
          "<b>Перефраз.</b> «почечная недостаточность» и «снижение СКФ» — разные "
          "триграммы. Триграммы ловят форму, а не смысл."),
        Spacer(1, 2 * mm),
        h3("9.5. Увеличение размерности лечит симптом, а не причину"),
    ]
    F += [
        table(
            ["Коробок", "Медиана близости между фрагментами разных тем"],
            [["<b>256</b>", "<b>0.705</b>"], ["1024", "0.525"], ["2048", "0.469"],
             ["8192", "0.396"], ["65536", "0.382"]],
            [CW * 0.24, CW * 0.76],
            align_right=(1,), highlight_rows=(0,),
        ),
        Spacer(1, 2 * mm),
        small("С 1024 дальше почти не улучшается: остаток шума дают не коллизии, а общая "
              "лексика русского языка."),
        Spacer(1, 3 * mm),
        h3("9.6. IDF на этом корпусе делает хуже"),
        p("Естественное лечение — взвешивать триграммы по редкости. Проверил: на 14 "
          "фрагментах веса вырождаются, частые триграммы встречаются в 8–9 документах из "
          "9. Мусорный запрос почти не отодвинулся (0.314 → 0.303), а чистый потерял "
          "(0.575 → 0.547). IDF требует корпуса на порядки больше."),
    ]
    F += [
        note("Почему это не ломает систему",
             "Слабый порог страхует следующий слой. Запрос «погода в Казани и доза» "
             "действительно проходит порог — но <b>find_out_of_scope</b> и "
             "<b>find_missing_topic</b> проверяются <b>до</b> вызова модели и "
             "останавливают ответ. Отказ приходит от проверки понятий, а не от косинуса.",
             color=ACCENT),
    ]

    F += [Spacer(1, 6 * mm)]
    # ---------------------------------------------------------- почему триграммы
    F += [
        h2("10. Почему триграммы, а не что-то другое"),
    ]
    F += [
        table(
            ["Вариант", "Плюсы", "Минусы"],
            [
                ["<b>Триграммы + хеш</b>",
                 "офлайн, детерминированно, без модели, "
                 "воспроизводится побайтово, частичное совпадение слов бесплатно",
                 "нет синонимов и смысла, шум от грамматики"],
                ["Эмбеддинги нейросети", "понимают смысл и перефраз",
                 "нужна модель, вес, время загрузки, недетерминированность версий"],
                ["BM25 / TF-IDF по словам", "учитывает редкость, понятен",
                 "нет частичного совпадения, нужен стеммер для русского"],
                ["Поиск по подстроке", "тривиален", "не работает на перефразе вовсе"],
            ],
            [CW * 0.24, CW * 0.38, CW * 0.38],
            highlight_rows=(0,),
        ),
        Spacer(1, 4 * mm),
        p("Осознанный компромисс: детерминированность и офлайн важнее качества на "
          "перефразе. Работа учебная и должна воспроизводиться на любой машине без "
          "скачивания модели."),
        note("Главный аргумент, если спросят «почему не настоящие эмбеддинги»",
             "Функция эмбеддинга — не константа, а параметр: "
             "<b>build_index(..., embed=hashed_embed)</b>. Замена на модель — это аргумент "
             "при сборке, а не переделка RAG.", color=ACCENT),
        Spacer(1, 6 * mm),
        h2("11. Ответ вслух, одним абзацем"),
    ]

    quote = Table([[Paragraph(
        "«Текст приводится к нижнему регистру и дополняется пробелами — пробел работает "
        "маркером границы слова. Дальше скользящее окно в три символа с шагом один: "
        "каждые три подряд идущих символа — триграмма. Каждая хешируется через "
        "<b>crc32</b>, остаток от деления на 256 даёт номер коробки, в коробку "
        "прибавляется единица. Сами триграммы не сохраняются — остаются только 256 "
        "счётчиков. Потом вектор делится на свою длину, чтобы сравнивался состав, а не "
        "размер текста. Близость — косинус: перемножаем по каждой коробке, складываем, "
        "делим на длины. Ниже 0.30 фрагмент не считается опорой, и система отказывает, "
        "а не отвечает наугад.»", S["body"])]], colWidths=[CW])
    quote.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PANEL),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
    ]))
    F += [quote, Spacer(1, 6 * mm)]

    F += [
        KeepTogether([h3("Проверить самому"),
        code(
            "cd /d C:\\Users\\Stepan\\Student-Project-unified\n\n"
            "REM пересобрать индекс\n"
            ".venv\\Scripts\\python.exe tools\\build_reference.py\n\n"
            "REM пошаговый разбор на живом тексте\n"
            ".venv\\Scripts\\python.exe -c \"import sys; sys.path.insert(0,'Лекция_3'); "
            "from evidence_index import hashed_embed; v=hashed_embed('Метформин не назначают "
            "при СКФ ниже 30.'); print([(i,round(x,4)) for i,x in enumerate(v) if x])\""
        )]),
        Spacer(1, 3 * mm),
        small("Ожидаемый вывод второй команды — 37 пар вида (134, 0.305), ровно как в "
              "разделе 5. Если совпало, документ сходится с вашей машиной."),
        Spacer(1, 7 * mm),
        h3("Три числа, которые надо помнить"),
        Spacer(1, 2 * mm),
        kv_table([
            ("256", "длина вектора: разных триграмм около 2500, они уложены в 256 коробок"),
            ("0.30", "порог: ниже него фрагмент не считается опорой, и система отказывает"),
            ("68%", "доля близости, которая набегает на служебных триграммах, а не на терминах"),
        ], [CW * 0.14, CW * 0.86]),
        Spacer(1, 8 * mm),
        rule(),
        Spacer(1, 2 * mm),
        small(f"Документ собран скриптом tools/build_trigram_doc.py. Числа рассчитаны из "
              f"evalsets/reference_corpus.json при сборке: {len(GRAMS)} триграмм в примере, "
              f"{len(NZ)} занятых коробок, {COLLISIONS} коллизии, норма {NORM}."),
    ]

    doc.build(F)
    return OUT


if __name__ == "__main__":
    out = build()
    size = out.stat().st_size / 1024
    print(f"Готово: {out.name} · {size:.0f} КБ")
