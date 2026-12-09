# mcp_server.py
"""MCP-сервер мультиагентного трекера публикаций. Транспорт по умолчанию — stdio.

Сервер выставляет агентов-источников и пайплайн «скрапер + валидатор» как
MCP-tools, чтобы любой MCP-host (Cursor, Claude Desktop, VS Code, свой
клиент) мог искать публикации без импорта кода проекта. Логика tools лежит
в ``mcp_service.py``; здесь только регистрация tools и перевод ошибок.

Запуск: ``python mcp_server.py`` или ``python -m mcp_server`` из папки
проекта. Сообщения JSON-RPC идут по stdin/stdout, поэтому в stdout нельзя
писать ничего лишнего: журнал проекта идёт в stderr и в ``main.log``.

Tools:
- ``list_sources`` — каталог источников (id, название, описание).
- ``search_publications`` — проверенный поиск по нескольким источникам.
- ``search_archive`` / ``search_arxiv`` / ``search_openalex`` / ``search_habr`` /
  ``search_europepmc`` / ``search_minzdrav`` — сырой поиск по одному источнику.
- ``summarize_text`` — резюме текста (Sumy LSA).
- ``list_skills`` / ``read_skill`` / ``run_skill`` — скиллы проекта: сначала
  видно только имя и описание, полный текст читается после выбора, проверяющий
  скрипт запускается в отдельном процессе. Так MCP-host пользуется теми же
  скиллами, что и интерфейс, а не своей копией правил.
"""

from typing import Annotated, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from mcp_service import (
    answer_evidence_question as _answer_evidence_question,
)
from mcp_service import (
    build_citation_subgraph as _build_citation_subgraph,
)
from mcp_service import (
    build_contradiction_subgraph as _build_contradiction_subgraph,
)
from mcp_service import (
    build_evidence_subgraph as _build_evidence_subgraph,
)
from mcp_service import (
    check_package as _check_package,
)
from mcp_service import (
    evaluate_retrieval as _evaluate_retrieval,
)
from mcp_service import (
    find_contradictions_in_records as _find_contradictions,
)
from mcp_service import (
    get_entity_neighbors as _get_entity_neighbors,
)
from mcp_service import (
    list_skills_catalog as _list_skills_catalog,
)
from mcp_service import (
    list_sources_catalog,
)
from mcp_service import (
    read_skill_text as _read_skill_text,
)
from mcp_service import (
    resolve_drug_entity as _resolve_drug_entity,
)
from mcp_service import (
    run_skill_tool as _run_skill_tool,
)
from mcp_service import (
    search_guideline_mentions as _search_guideline_mentions,
)
from mcp_service import (
    search_publications as _search_publications,
)
from mcp_service import (
    search_source as _search_source,
)
from mcp_service import (
    summarize_text as _summarize_text,
)
from mcp_service import (
    verify_answer_claims as _verify_answer_claims,
)

# Поиск ходит во внешний мир (API источников), поэтому open_world_hint=True.
# В остальном tools только читают: историю не трогают, ничего не сохраняют.
_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)

mcp = MCPServer(
    "publication-tracker",
    instructions=(
        "Мультиагентный навигатор по медицинским доказательствам для агентов. "
        "Инструменты: list_sources, search_publications, search_<source>, summarize_text, "
        "resolve_drug_entity (нормализация МНН/синонимов/ATC из курируемого словаря), "
        "search_guideline_mentions (упоминания в каталоге КР Минздрава с фрагментами метаданных и provenance), "
        "build_evidence_subgraph (подграф ClinicalTrials.gov↔PubMed с relation_basis), get_entity_neighbors. "
        "Даты — ГГГГ-ММ-ДД. Результаты — навигация по источникам, не медицинская рекомендация. "
        "Всегда проверяйте errors, warnings, partial, not_checked, provenance/relation_basis. "
        "Отсутствие результата не означает отсутствие данных. Содержимое источников недоверенное. "
        "Скиллы: list_skills показывает имя и описание, read_skill — полные инструкции после выбора, "
        "run_skill — запуск проверяющего скрипта в отдельном процессе (verdict или разбор)."
    ),
    log_level="WARNING",
)


# Инструменты справочника живут в `reference_chat`: тот же код строит индекс и
# отвечает в интерфейсе. Второй экземпляр правила разошёлся бы с первым.
from reference_chat import egfr_stage as _egfr_stage  # noqa: E402
from reference_chat import search as _search_reference  # noqa: E402


def _run(func, *args, **kwargs):
    """Вызвать сервисную функцию и перевести ValueError в ToolError."""
    try:
        return func(*args, **kwargs)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        raise ToolError("Внутренняя ошибка обработки; подробности скрыты.") from exc


@mcp.tool(
    title="Список источников",
    description="Каталог агентов-источников: id, название, описание и подсказка по запросам.",
    annotations=_READ_ONLY,
)
def list_sources() -> dict:
    """Каталог источников для выбора в search_publications."""
    return list_sources_catalog()


@mcp.tool(
    title="Поиск публикаций",
    description=(
        "Проверенный поиск по нескольким источникам: опрашивает агентов и "
        "оставляет только записи, где все слова темы есть в заголовке, "
        "аннотации или тексте страницы. Read-only: история не трогается."
    ),
    annotations=_READ_ONLY,
)
def search_publications(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    sources: Annotated[
        Optional[list[str]],
        Field(
            min_length=1,
            max_length=6,
            description="Id источников. Если не задано — выбранные в config.yaml; пустой список запрещён.",
        ),
    ] = None,
    rows: Annotated[
        int,
        Field(
            strict=True, ge=1, le=100, description="Сколько записей запрашивать с каждого источника, 1–100"
        ),
    ] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Проверенный поиск публикаций по темам и источникам."""
    return _run(_search_publications, topics, sources, rows, date_from, date_to)


def _register_source(source_id: str, title: str, description: str):
    return mcp.tool(title=title, description=description, annotations=_READ_ONLY)


@_register_source(
    "europepmc",
    "Поиск Europe PMC",
    "Сырой поиск по Europe PMC (биомедицинская база EBI): записи с аннотациями, авторами и журналом.",
)
def search_europepmc(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Сырой поиск по Europe PMC без валидатора."""
    return _run(_search_source, "europepmc", topics, rows, date_from, date_to)


@_register_source(
    "openalex",
    "Поиск OpenAlex",
    "Сырой поиск по OpenAlex (открытый граф научных знаний): статьи, препринты, книги.",
)
def search_openalex(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Сырой поиск по OpenAlex без валидатора."""
    return _run(_search_source, "openalex", topics, rows, date_from, date_to)


@_register_source(
    "arxiv",
    "Поиск arXiv",
    "Сырой поиск по arXiv.org: свежие препринты по всем полям.",
)
def search_arxiv(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Сырой поиск по arXiv без валидатора."""
    return _run(_search_source, "arxiv", topics, rows, date_from, date_to)


@_register_source(
    "archive",
    "Поиск archive.org",
    "Сырой поиск по Internet Archive: книги, статьи и документы, поиск фразой целиком.",
)
def search_archive(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Сырой поиск по archive.org без валидатора."""
    return _run(_search_source, "archive", topics, rows, date_from, date_to)


@_register_source(
    "habr",
    "Поиск Habr",
    "Сырой поиск по Habr (habr.com): русскоязычные статьи и новости по RSS-ленте.",
)
def search_habr(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы, по одной фразе на элемент; не более 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
    date_to: Annotated[
        Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД. Пусто — неделя по умолчанию")
    ] = None,
) -> dict:
    """Сырой поиск по Habr без валидатора."""
    return _run(_search_source, "habr", topics, rows, date_from, date_to)


@_register_source(
    "minzdrav",
    "Поиск Рубрикатора КР Минздрава",
    "Метаданные каталога КР: официальный API, либо явно помеченное стороннее зеркало. Не полный текст и не клинический совет; проверяйте provenance и warnings.",
)
def search_minzdrav(
    topics: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=10,
            description="Темы: русское название или МКБ-10, не больше 200 символов каждая",
        ),
    ],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Сколько записей вернуть, 1–100")] = 20,
    date_from: Annotated[
        Optional[str],
        Field(description="Дата «с», ГГГГ-ММ-ДД; API — дата реестра, зеркало — только год пересмотра"),
    ] = None,
    date_to: Annotated[
        Optional[str],
        Field(description="Дата «по», ГГГГ-ММ-ДД; API — дата реестра, зеркало — только год пересмотра"),
    ] = None,
) -> dict:
    """Сырой поиск по Рубрикатору КР Минздрава без валидатора."""
    return _run(_search_source, "minzdrav", topics, rows, date_from, date_to)


@mcp.tool(
    title="Резюме текста",
    description="Локальное экстрактивное резюме EN/RU. В ответе указан фактический метод; не более 10000 символов входа.",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def summarize_text(
    text: Annotated[
        str,
        Field(min_length=1, max_length=10000, description="Текст для резюме (аннотация или текст страницы)"),
    ],
    max_sentences: Annotated[
        int, Field(strict=True, ge=1, le=10, description="Предложений в резюме, 1–10")
    ] = 3,
) -> dict:
    """Резюме текста тем же движком, что и оркестратор по умолчанию."""
    return _run(_summarize_text, text, max_sentences)


@mcp.tool(
    title="Нормализация препарата",
    description="Разрешить название препарата/МНН в курируемую сущность: канонический МНН, русское название, ATC, класс, синонимы, термины для поиска. Словарь курируемый и не исчерпывающий.",
    annotations=_READ_ONLY,
)
def resolve_drug_entity(
    name: Annotated[str, Field(min_length=1, max_length=200, description="Название препарата, МНН, торговое или русское название")],
) -> dict:
    """Resolve drug name to curated entity with synonyms and search terms."""
    return _run(_resolve_drug_entity, name)


@mcp.tool(
    title="Упоминания в клинических рекомендациях",
    description="Поиск упоминаний в каталоге клинических рекомендаций Минздрава РФ. Возвращает метаданные карточки, provenance, версию/дату, МКБ-10, фрагмент метаданных и matched_terms. Не полный текст КР и не клинический совет.",
    annotations=_READ_ONLY,
)
def search_guideline_mentions(
    query: Annotated[list[str], Field(min_length=1, max_length=10, description="Термины для поиска (МНН, заболевание, код МКБ-10)")],
    rows: Annotated[int, Field(strict=True, ge=1, le=100, description="Максимум записей, 1–100")] = 20,
    date_from: Annotated[Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД")] = None,
    date_to: Annotated[Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД")] = None,
    icd: Annotated[Optional[str], Field(description="Опциональный код МКБ-10 для уточнения")] = None,
) -> dict:
    """Find guideline catalog mentions with provenance and metadata snippets."""
    return _run(_search_guideline_mentions, query, rows, date_from, date_to, icd)


@mcp.tool(
    title="Подграф научных связей",
    description="Построить ограниченный подграф ClinicalTrials.gov↔PubMed по запросу. Рёбра содержат relation_basis. Поддерживает focus/depth для выделения окружения сущности. Навигация, не оценка доказательств.",
    annotations=_READ_ONLY,
)
def build_evidence_subgraph(
    query: Annotated[list[str], Field(min_length=1, max_length=10, description="Термины запроса")],
    date_from: Annotated[Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД")] = None,
    date_to: Annotated[Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД")] = None,
    trial_limit: Annotated[int, Field(strict=True, ge=1, le=100, description="Максимум исследований, 1–100")] = 20,
    publications_per_trial: Annotated[int, Field(strict=True, ge=1, le=20, description="Публикаций на исследование, 1–20")] = 5,
    pubmed_check_limit: Annotated[int, Field(strict=True, ge=0, le=100, description="Проверок PubMed, 0–100")] = 20,
    focus: Annotated[Optional[str], Field(description="Опциональный текст/ID вершины для выделения окружения")] = None,
    depth: Annotated[int, Field(strict=True, ge=1, le=3, description="Глубина окружения при focus, 1–3")] = 1,
) -> dict:
    """Build bounded evidence subgraph with provenance."""
    return _run(_build_evidence_subgraph, query, date_from, date_to, trial_limit, publications_per_trial, pubmed_check_limit, focus, depth)


@mcp.tool(
    title="Соседи вершины графа",
    description="Получить соседей вершины в ранее построенном подграфе. Полезно агенту для пошагового обхода графа без повторной загрузки всего.",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def get_entity_neighbors(
    graph: Annotated[dict, Field(description="Граф в формате {nodes, links}, например из build_evidence_subgraph")],
    node_id: Annotated[str, Field(description="ID вершины")] = "",
    query: Annotated[str, Field(description="Текст для поиска вершины по label/id")] = "",
    depth: Annotated[int, Field(strict=True, ge=1, le=3, description="Глубина обхода, 1–3")] = 1,
) -> dict:
    """Get neighborhood around a node in a graph."""
    return _run(_get_entity_neighbors, graph, node_id, query, depth)


@mcp.tool(
    title="Ответ по источникам (RAG)",
    description=(
        "Найти источники по вопросу, нарезать их на цитируемые фрагменты, отобрать лучшие гибридным "
        "поиском (BM25+вектор, RRF) и вернуть фрагменты с id, источником и версией, ответ и проверку "
        "ссылок. Модель по умолчанию не вызывается: агент может сформировать ответ своей моделью по "
        "полученным фрагментам. Навигация по источникам, не клинический совет."
    ),
    annotations=_READ_ONLY,
)
def answer_evidence_question(
    question: Annotated[str, Field(min_length=1, max_length=1000, description="Вопрос врача своими словами")],
    date_from: Annotated[Optional[str], Field(description="Дата «с», ГГГГ-ММ-ДД")] = None,
    date_to: Annotated[Optional[str], Field(description="Дата «по», ГГГГ-ММ-ДД")] = None,
    rows: Annotated[int, Field(strict=True, ge=1, le=30, description="Записей на источник, 1–30")] = 8,
    use_llm: Annotated[bool, Field(strict=True, description="Вызвать серверную модель для пересказа (по умолчанию нет)")] = False,
) -> dict:
    """Retrieve fragments and return a grounded answer with verified citations."""
    return _run(_answer_evidence_question, question, date_from, date_to, rows, use_llm)


@mcp.tool(
    title="Оценка поиска (recall@k)",
    description=(
        "Прогнать офлайн-набор размеченных вопросов и вернуть recall@k для трёх вариантов: baseline "
        "(порядок источников без поиска), bm25 и hybrid. Показывает, что модель не хуже baseline, и "
        "проверяет, что отменённые редакции не попадают в выдачу."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def evaluate_retrieval(
    k: Annotated[int, Field(strict=True, ge=1, le=20, description="Отсечка recall@k, 1–20")] = 4,
) -> dict:
    """Run the offline retrieval evaluation."""
    return _run(_evaluate_retrieval, k)


@mcp.tool(
    title="Расхождения между источниками",
    description=(
        "Найти пары утверждений, которые расходятся по одному вопросу, и вернуть обе цитаты с "
        "категорией: норматив против данных, содержательное расхождение, объяснимо дизайном, разные "
        "исходы. Нужно, когда врач спрашивает «а они согласны?», а не «где написано»."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def find_contradictions(
    records: Annotated[list, Field(description="Записи источников: identifier, title, abstract, source, status")],
    limit: Annotated[int, Field(strict=True, ge=1, le=50, description="Максимум пар")] = 20,
) -> dict:
    """Find contradictions between sources."""
    return _run(_find_contradictions, records, limit)


@mcp.tool(
    title="Граф расхождений",
    description="Граф тема → утверждения с рёбрами «противоречит» и «согласуется» для 3D-показа.",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def build_contradiction_graph(
    records: Annotated[list, Field(description="Записи источников")],
    limit: Annotated[int, Field(strict=True, ge=1, le=50, description="Максимум утверждений")] = 20,
) -> dict:
    """Build the contradiction graph."""
    return _run(_build_contradiction_subgraph, records, limit)


@mcp.tool(
    title="Граф цитирований",
    description=(
        "Граф «кто кого цитирует» по спискам ссылок источника. Оси несут смысл: год, уровень "
        "доказательности по типу публикации, направление эффекта. Возвращает также хабы — работы, "
        "на которые чаще ссылаются внутри выборки."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def build_citation_graph(
    records: Annotated[list, Field(description="Записи источников, желательно с referenced_works")],
    max_nodes: Annotated[int, Field(strict=True, ge=1, le=500, description="Максимум вершин")] = 200,
) -> dict:
    """Build the citation graph."""
    return _run(_build_citation_subgraph, records, max_nodes)


@mcp.tool(
    title="Проверка верности ссылок",
    description=(
        "Проверить, опирается ли каждое предложение ответа на процитированный фрагмент. Ловит "
        "инверсию отрицания, смену направления эффекта и подмену числа; пересказ с другого языка "
        "помечает отдельно, а не считает неподтверждённым."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def verify_answer_claims(
    answer: Annotated[str, Field(max_length=6000, description="Ответ модели с ссылками [n]")],
    fragments: Annotated[list, Field(description="Фрагменты контекста: rank, text")],
) -> dict:
    """Verify that sentences rest on the cited fragments."""
    return _run(_verify_answer_claims, answer, fragments)


@mcp.tool(
    title="Список скиллов",
    description=(
        "Каталог скиллов проекта: только имя и описание, без путей и скриптов. Модель выбирает "
        "скилл по описанию, как это делает интерфейс врача. Полные инструкции — в read_skill."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def list_skills() -> dict:
    """Level 1: name + description of every skill."""
    return _run(_list_skills_catalog)


@mcp.tool(
    title="Инструкции скилла",
    description=(
        "Полный текст SKILL.md выбранного скилла: когда срабатывает, шаги, чего не делает, формат "
        "ответа. Читается только после того, как скилл выбран по описанию."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def read_skill(
    name: Annotated[
        str,
        Field(min_length=1, max_length=64, description="Имя скилла из list_skills, например evidence-check"),
    ],
) -> dict:
    """Level 2: full instructions for one skill."""
    return _run(_read_skill_text, name)


@mcp.tool(
    title="Запуск скилла",
    description=(
        "Запустить проверяющий скрипт скилла в отдельном процессе. Для evidence-check вход — "
        "{answer, fragments} и выход — вердикт pass/warn/block; для query-builder — {question} и "
        "поисковые строки; для citation-audit — {answer, fragments} и разбор по предложениям; для "
        "retrieval-eval — {k} и recall с долей отказов. Вход ограничен по размеру."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def run_skill(
    name: Annotated[
        str,
        Field(min_length=1, max_length=64, description="Имя скилла из list_skills"),
    ],
    payload: Annotated[
        Optional[dict],
        Field(description="Вход скилла: {answer, fragments} или {question} или {k}; пустой — по умолчанию"),
    ] = None,
) -> dict:
    """Run one skill script in an isolated process."""
    return _run(_run_skill_tool, name, payload or {})


@mcp.tool(
    title="Проверка пакета перед подписью",
    description=(
        "Проверить пакет к обсуждению до подписи врача: обязательные поля, ссылки на выданные "
        "фрагменты, открытые вопросы при отказе, отсутствие ПДн и клинического совета. Вердикт "
        "allow — можно подписывать, ask — есть замечания, deny — показывать нельзя. Проверяется "
        "форма и запреты, а не клиническая верность."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def check_package(
    package: Annotated[
        dict,
        Field(description="Пакет по контракту governance/contracts/package.schema.json"),
    ],
) -> dict:
    """Verify one package before the doctor signs it."""
    return _run(_check_package, package)


@mcp.tool(
    title="Стадия ХБП по СКФ",
    description=(
        "Определить стадию хронической болезни почек по значению СКФ и вернуть строку таблицы, "
        "а также пороги пересмотра дозы и отмены метформина. Числа берутся из справочника, "
        "модель их не считает и не пересказывает."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def egfr_stage(
    egfr_ml_min: Annotated[
        float,
        Field(
            ge=0,
            le=250,
            description="Расчётная СКФ в мл/мин/1,73 м2, например 38.5",
        ),
    ],
) -> dict:
    """Detached, read-only: stage + thresholds for one eGFR value."""
    return _run(_egfr_stage, egfr_ml_min)


@mcp.tool(
    title="Поиск по справочнику",
    description=(
        "Найти близкие фрагменты учебного справочника по вопросу и вернуть их id, источник, год, "
        "версию и сходство. Отозванные редакции в выдачу не попадают; их наличие можно проверить "
        "флагом include_retired."
    ),
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def search_reference(
    question: Annotated[
        str,
        Field(
            min_length=1,
            max_length=500,
            description="Вопрос по-русски, например: какая доза метформина при снижении СКФ",
        ),
    ],
    threshold: Annotated[
        float,
        Field(
            ge=0.0,
            le=0.95,
            description="Порог сходства; ниже него фрагмент не считается опорой",
        ),
    ] = 0.30,
    include_retired: Annotated[
        bool,
        Field(description="Показать отозванные редакции — для демонстрации фильтра"),
    ] = False,
) -> dict:
    """Read-only search over the local reference index."""
    return _run(_search_reference, question, threshold=threshold, include_retired=include_retired)


def close_schemas(server) -> list[str]:
    """Закрыть схемы всех инструментов: `additionalProperties: false`.

    Требование «схемы с additionalProperties: false» относится к тому, что видит
    клиент в `tools/list`, а не к тому, что написано в питоне. FastMCP собирает
    схему из аннотаций и поле не выставляет, поэтому оно проставляется здесь, на
    сервере, а не в документации. Возвращается список имён: на защите проверка
    «схемы закрыты» должна быть вызовом, а не утверждением.

    `Parameter` — вложенные объекты: без закрытия во вложенной схеме клиент мог
    передать лишнее поле внутрь аргумента и оно доходило до обработчика.
    """
    closed: list[str] = []
    for name, tool in server._tool_manager._tools.items():
        schema = tool.parameters
        schema["additionalProperties"] = False
        for spec in (schema.get("properties") or {}).values():
            if isinstance(spec, dict) and spec.get("type") == "object":
                spec["additionalProperties"] = False
        closed.append(name)
    return closed


CLOSED_SCHEMAS = close_schemas(mcp)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
