# ClinicTools MCP — практическая работа 2

Учебное Streamlit-приложение для нескольких клинических шкал. Оно показывает формулу, компоненты и источники, но не ставит диагнозы и не назначает лечение. Все демо-значения синтетические.

Логика калькуляторов и MCP находится в `practical2/` и включена как раздел единого приложения в корне репозитория (`app.py`). Модуль можно запускать и отдельно по инструкциям ниже.

## Что реализовано

Внутри раздела источники показаны явным горизонтальным переключателем прямо под заголовком страницы: «Локальный процесс (stdio)», «Локальный сервер (SSE)» и «PubMed (внешний MCP)». Для поиска PubMed выберите последний вариант — он не спрятан в выпадающем меню.

Интерфейс подключается к MCP тремя способами:

1. **stdio:** запускает `python -m clinictools_mcp.server`, получает список инструментов, вызывает нужный и закрывает процесс.
2. **SSE:** подключается к локальному серверу на порту 8000 (`/sse`, сообщения — `/messages/`). Повторяет ошибки подключения, но не повторяет вызов инструмента.
3. **PubMed:** использует внешний Streamable HTTP сервер, найденный через Glama. Доступны поиск статей, поиск MeSH и проверка запроса; результаты поиска кэшируются на 5 минут.

Формы строятся по списку инструментов и их JSON Schema. Схема задаёт подписи, единицы, типы и допустимые диапазоны; логические поля отображаются флажками. Для проверки есть синтетический пример и сброс полей, а результат можно скачать в JSON. Шкалы NEWS2, qSOFA, GCS и CHA₂DS₂-VA показывают разбор баллов таблицей. В карточках PubMed показывается локальная краткая выдержка из аннотации на основе Sumy LSA; это выбор исходных предложений, а не генерация новых медицинских утверждений. Если поиск вернул только метаданные, приложение отдельным MCP-вызовом получает аннотации для видимых карточек. JSON-RPC инспектор показывает оба обмена, при этом исходный ответ поиска остаётся неизменным. В боковой панели есть раздел «Прочее» с автономной игрой Тетрис.

## Локальные инструменты

| Инструмент | Область | Вход / результат | Основные ограничения |
| --- | --- | --- | --- |
| `calculate_bmi` | Общая практика | Масса, рост, возраст; BMI и взрослая категория | Не детские пороги; BMI не определяет состав тела |
| `calculate_egfr_ckd_epi_2021` | Нефрология | Креатинин с единицей, возраст, коэффициент уравнения; eGFR и категория G | Взрослые со стабильным креатинином; одна eGFR не устанавливает ХБП |
| `calculate_gcs` | Неврология / неотложная помощь | E, V, M; сумма и компоненты | Отдельные компоненты могут быть непроверяемы при седации/интубации/травме |
| `calculate_qsofa` | Инфекция / неотложная помощь | RR, SBP, новое изменение сознания; 0–3 | Не диагноз сепсиса и не способ исключить его |
| `calculate_news2` | Общая медицина / неотложная помощь | Семь компонентов; сумма и разбор | SpO₂ Scale 2 требует отдельного подтверждения клинициста |
| `calculate_cha2ds2_vasc_va` | Кардиология | Факторы риска; CHA₂DS₂-VA и CHA₂DS₂-VASc | Возвращает баллы, не терапевтическое решение; пороги зависят от руководства |
| `list_calculators` | Мета-инструмент | Каталог, единицы, популяции, ссылки и ограничения | Read-only |

Все клинические числа валидируются по типу и допустимому диапазону. Недостающие обязательные клинические поля не заполняются вымышленными значениями; преобразование типов и defaults ограничены схемой инструмента.

## Источники методик

- [WHO Europe — BMI и взрослые категории](https://www.who.int/europe/news-room/fact-sheets/item/nutrition---maintaining-a-healthy-lifestyle)
- [National Kidney Foundation — уравнение CKD-EPI 2021](https://www.kidney.org/ckd-epi-creatinine-equation-2021)
- [Glasgow Coma Scale — официальный ресурс](https://www.glasgowcomascale.org/)
- [Sepsis-3, JAMA 2016 — qSOFA](https://jamanetwork.com/journals/jama/fullarticle/2492881)
- [Royal College of Physicians — NEWS2 observation chart](https://www.rcp.ac.uk/media/eczf5mvm/news2-chart-3_news-observation-chart_2022_0_0.pdf)
- [ESC 2024 — рекомендации по фибрилляции предсердий](https://doi.org/10.1093/eurheartj/ehae176)

## Внешний MCP из Glama

Для поиска источников выбран [PubMed MCP Server из Glama](https://glama.ai/mcp/servers/debra8888/pubmed-mcp-server). По умолчанию используется `https://pubmed.caseyjhand.com/mcp`; запросы идут через MCP SDK, не напрямую в PubMed API. UI разрешает 12 инструментов, если endpoint объявляет их через `tools/list`: `pubmed_search_articles`, `pubmed_fetch_articles`, `pubmed_fetch_fulltext`, `pubmed_europepmc_search`, `pubmed_europepmc_fetch`, `pubmed_fetch_citation_metrics`, `pubmed_format_citations`, `pubmed_find_related`, `pubmed_spell_check`, `pubmed_lookup_mesh`, `pubmed_lookup_citation` и `pubmed_convert_ids`. Список и JSON Schema загружаются с сервера при подключении; у инструментов есть русские подписи и подсказки. Карточки поиска показывают журнал, авторов, дату, PMID, ссылки и короткое описание. Если в кратких результатах нет аннотации, приложение запрашивает `pubmed_fetch_articles` для максимум 20 отображаемых PMID. На основе полученного текста Sumy LSA выбирает до двух предложений; исходную аннотацию можно раскрыть отдельно. Операция экстрактивная, выполняется локально, не обращается к LLM и помечает резервный режим, если LSA недоступен. Дополнительные аннотации не подмешиваются в сохранённый JSON первого ответа; оба MCP-вызова доступны в инспекторе. Таймаут каждого запроса — 12 секунд, кэш — 5 минут для разрешённых операций, кроме полного текста; ответы больше 250 КБ не кэшируются, а ответы больше 2 МБ не показываются. Адрес сервера задаётся переменной `PUBMED_MCP_URL`. Описание инструментария и схем опубликовано в [исходном репозитории сервера](https://github.com/cyanheads/pubmed-mcp-server).

Данные из локальных калькуляторов не отправляются наружу: внешний MCP получает только значения отдельной PubMed-формы. Перед вызовом интерфейс просит подтвердить, что запрос не содержит данных пациента. Это напоминание, а не автоматическая проверка текста: не вводите имена, даты рождения, номера карт и истории болезни. В тестах внешний сервис заменён локальным стендом; доступность публичного сервера не проверялась.

## Установка и запуск

Для запуска используйте Python 3.12 или новее.

```sh
cd practical2
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip setuptools
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python start_demo.py
```

Windows `cmd.exe` (используйте отдельную новую папку; существующую `C:\Users\Stepan\Student-Project` не удаляйте и не перезаписывайте). Если копии проекта в этой папке ещё нет, создайте её командой:

```bat
git clone --branch arena/29054553-student-project https://github.com/suvorovstepan3215-dev/Student-Project.git C:\Users\Stepan\Student-Project-arena
cd /d C:\Users\Stepan\Student-Project-arena\practical2
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip setuptools
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe start_demo.py
```

Откройте `http://localhost:8501`. `start_demo.py` сначала проверяет доступность локального SSE MCP на `127.0.0.1:8000`, затем поднимает Streamlit host на `0.0.0.0:8501`; остановите оба через `Ctrl+C`. SSE-сервер по умолчанию привязан к loopback, а не открыт в локальную сеть.

Чтобы использовать альтернативный endpoint, задайте `PUBMED_MCP_URL` до старта приложения — переменная считывается серверной частью, браузер не может выбрать произвольный URL. Например, в Linux/macOS: `export PUBMED_MCP_URL=https://pubmed.caseyjhand.com/mcp`; в Windows `cmd.exe`: `set PUBMED_MCP_URL=https://pubmed.caseyjhand.com/mcp`. `.env.example` — только шпаргалка: проект намеренно не загружает файлы `.env` автоматически.

Запуск отдельных путей:

```sh
# Один синтетический вызов по stdio; отдельный SSE/веб-сервер не нужен.
.venv/bin/python -c "from mcp_client import call_tool_sync; print(call_tool_sync('stdio', 'calculate_bmi', {'weight_kg': 70, 'height_cm': 175, 'age_years': 32})['result'])"

# Сетевой сервер для MCP-клиентов на этой машине.
.venv/bin/python -m clinictools_mcp.server --transport sse --host 127.0.0.1 --port 8000

# Только веб host в другом терминале.
.venv/bin/python -m streamlit run streamlit_app.py --server.address 0.0.0.0 --server.port 8501
```

Для Cursor есть шаблон `.cursor/mcp.json.example`. Замените в нём пути или создайте готовый конфиг для текущего компьютера:

```sh
.venv/bin/python tools/mcp_config.py --output .cursor/mcp.json
```

Генератор использует текущее виртуальное окружение. Без `--output` он печатает JSON в терминал. `.cursor/mcp.json` не добавляется в Git: в нём записаны локальные пути.

### Демо-вызов каждого источника

Оставьте запущенным `start_demo.py` или в отдельном терминале поднимите SSE-сервер командой выше, затем выполните:

```sh
.venv/bin/python tools/demo_calls.py
```

Сценарий делает синтетический BMI-вызов по stdio, демонстрационный qSOFA-вызов по SSE и общий запрос `NEWS2 validation` к PubMed MCP. Если SSE или внешний endpoint недоступен, ошибка выводится для этого маршрута, а остальные демонстрации продолжаются. Либо выберите источник и инструмент в Streamlit и проверьте пакет `tools/call` в раскрывающемся JSON-RPC инспекторе.

Чтобы отдельно проверить отклонение некорректного возраста на стороне MCP без UI-поля, выполните:

```sh
.venv/bin/python - <<'PY'
from mcp_client import MCPCallError, call_tool_sync
try:
    call_tool_sync("stdio", "calculate_bmi", {"weight_kg": 70, "height_cm": 175, "age_years": 17})
except MCPCallError as error:
    print("Ввод корректно отклонён MCP:", error)
    print("Пакетов JSON-RPC в трассе:", len(error.trace))
else:
    raise SystemExit("Ошибка: возраст вне диапазона был принят")
PY
```

Трассы stdio/SSE доступны в JSON-RPC инспекторе текущего сеанса и не записываются на диск.

## Проверки

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip check
.venv/bin/pip-audit --local --vulnerability-service pypi --progress-spinner off
.venv/bin/ruff check .
.venv/bin/python -m pytest -q
```

Тесты покрывают формулы и пороги, JSON Schema, реальные вызовы по stdio/SSE, UI, JSON-RPC трассы, кэш, локальные выдержки Sumy LSA, навигацию к Тетрису и запуск процессов. NEWS2 дополнительно проверен на 1,8 млн комбинаций. Внешний MCP заменён локальным тестовым сервером: это проверяет протокол, но не доступность публичного PubMed.
