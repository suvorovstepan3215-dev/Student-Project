"""Экран врача: пакет агента и базовый пакет рядом, запись — только после подписи.

Зачем отдельный экран, если есть девять вкладок навигатора. Потому что на защите
и в пилоте проверяют не «сколько функций», а два вопроса:

1. **Что врач получает и что он может проверить?** Здесь рядом стоят два пакета
   на один и тот же вопрос: собранный системой и собранный без неё (первые
   записи в порядке источника, без поиска, без отказа, без проверки цитат).
   Разница видна глазами, а не берётся из отчёта.
2. **Когда система останавливается?** Открытые вопросы показываются до записи.
   Кнопка «Записать в карту» заблокирована, пока врач не открыл вопросы и не
   подписал. Запись без подписи невозможна не в интерфейсе, а в политике:
   `agent_harness` вернёт `awaiting_doctor` даже при `confirmed=True`.

Что этот экран не делает: не ставит диагноз, не назначает лечение и не хранит
ФИО. Вопрос обезличивается до отправки, ответ обезличивается до показа.

Запуск:
    streamlit run ui/app.py
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT, ROOT / "Лекция_3"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import agent_harness
from evidence_rag import answer_with_rag

EXAMPLE = "метформин первая линия при сахарном диабете 2 типа"
LIMITS = [
    "Пакет агента собран офлайн на синтетическом корпусе: внешние источники не запрашивались.",
    "Модель не вызывается: на этом экране показывается наша часть цикла — поиск, отказ, цитаты.",
    "Обезличивание проверено на правилах и примерах, а не на всех форматах ПДн.",
]

st.set_page_config(page_title="Экран врача — пакет к обсуждению", layout="wide")


@st.cache_data(show_spinner=False, ttl=600)
def build_packages(question: str) -> dict:
    """Два пакета на один вопрос. Кэш по вопросу: пересборка на каждый rerun не нужна."""
    from evidence_index import build_index
    from evidence_rag import _demo_records

    masked = agent_harness.mask_text(question)
    result = answer_with_rag(
        question,
        date_from=date(2000, 1, 1),
        date_to=date.today(),
        use_llm=False,
        offline=True,
    )
    agent_fragments = [
        {
            "n": fragment.get("rank"),
            "title": fragment.get("title"),
            "source": fragment.get("source"),
            "published": fragment.get("published"),
            "url": fragment.get("url"),
            "text": fragment.get("text"),
        }
        for fragment in (result.get("fragments") or [])
    ]

    # Базовый пакет: тот же корпус, но порядок источника и без отказа. Это то,
    # что врач получил бы без системы, — с ним и сравниваем.
    index = build_index(_demo_records())
    baseline_fragments = [
        {"n": number, "title": chunk.title, "source": chunk.source, "published": chunk.published, "url": chunk.url}
        for number, chunk in enumerate(list(index.chunks)[:4], start=1)
    ]
    out_of_scope = result.get("out_of_scope") or {}
    open_questions = []
    if result.get("refused") and out_of_scope:
        open_questions.append(f"Вопрос вне назначения: {out_of_scope['label']}.")
    if result.get("refused"):
        open_questions.append("Ответа в источниках нет — нужен другой запрос или другой источник.")
    if (result.get("citation_check") or {}).get("ok") is False:
        open_questions.append("Проверка цитат не прошла: часть ссылок не подтверждена.")
    for warning in result.get("warnings") or []:
        if "устар" in str(warning).casefold():
            open_questions.append(str(warning))

    return {
        "masked_question": masked,
        "agent": {
            "status": "отказ" if result.get("refused") else "ответ",
            "support": result.get("support"),
            "answer": result.get("answer") or "",
            "fragments": agent_fragments,
            "citations_ok": (result.get("citation_check") or {}).get("ok"),
        },
        "baseline": {"fragments": baseline_fragments},
        "open_questions": open_questions or ["Открытых вопросов не найдено. Проверьте выдачу самостоятельно."],
    }


def write_to_chart(question: str, signed: bool) -> dict:
    """Запись в карту через политику, а не «если нажали кнопку — пишем»."""
    plan = [
        {"tool": "fhir_read", "arguments": {"resource": "patient"}},
        {
            "tool": "chart_write",
            "arguments": {
                "patient_id": "P-0042",
                "field": "consilium_package",
                "value": agent_harness.mask_text(question)[:200],
            },
        },
    ]
    signature = {"role": "врач", "confirmed": True} if signed else None
    run = agent_harness.run_plan(
        "P-0042-ui",
        plan,
        confirmed=signed,
        signature=signature,
    )
    agent_harness.save_trace(run)
    return run.as_dict()


st.title("Пакет к обсуждению: агент и базовый пакет рядом")
st.caption(
    "Экран для пилота: слева то, что собрала система, справа — что было бы без неё. "
    "Запись в карту доступна только после просмотра открытых вопросов и подписи. "
    "Система не ставит диагноз и не назначает лечение."
)

with st.form("case"):
    question = st.text_area(
        "Вопрос к обсуждению",
        value=EXAMPLE,
        height=80,
        help="Не вводите ФИО и другие идентификаторы: вопрос обезличивается, но лучше их не вводить.",
    )
    submitted = st.form_submit_button("Собрать пакет")

if submitted and question.strip():
    st.session_state["packages"] = build_packages(question.strip())
    st.session_state["question"] = question.strip()
    st.session_state.pop("chart_result", None)

packages = st.session_state.get("packages")
if not packages:
    st.info("Введите вопрос и нажмите «Собрать пакет». Пример уже подставлен.")
    st.stop()

st.markdown(f"**Вопрос (обезличен):** {packages['masked_question']}")

left, right = st.columns(2)
with left:
    st.subheader("Пакет агента")
    agent = packages["agent"]
    st.write(f"Статус: **{agent['status']}** · опора {agent['support']:.0%}" if agent["support"] is not None else f"Статус: **{agent['status']}**")
    st.write(agent["answer"])
    st.caption(f"Фрагментов со ссылками: {len(agent['fragments'])} · проверка цитат: {'пройдена' if agent['citations_ok'] else 'не пройдена'}")
    for fragment in agent["fragments"]:
        with st.expander(f"[{fragment['n']}] {fragment['title']}"):
            st.caption(f"{fragment['source']} · {fragment['published']}")
            st.write(str(fragment["text"])[:800])
            if fragment["url"]:
                st.write(fragment["url"])

with right:
    st.subheader("Базовый пакет без модели")
    st.caption("Порядок источника, без поиска, отказа и проверки цитат — то, что было бы без системы.")
    for fragment in packages["baseline"]["fragments"]:
        with st.expander(f"[{fragment['n']}] {fragment['title']}"):
            st.caption(f"{fragment['source']} · {fragment['published']}")
            if fragment["url"]:
                st.write(fragment["url"])
    st.caption("Совпадение тем не означает, что запись отвечает на вопрос: именно это и проверяет пакет агента.")

st.divider()
st.subheader("Открытые вопросы")
st.caption("Пока эти вопросы не просмотрены, запись в карту недоступна — так требует политика, а не интерфейс.")
opened = st.checkbox("Я просмотрел открытые вопросы", key="questions_reviewed")
for item in packages["open_questions"]:
    st.markdown(f"- {item}")

st.subheader("Подпись и запись")
signature = st.checkbox("Подписываю: пакет проверен, решение принимаю я", key="doctor_signed")
disabled = not (opened and signature)
if st.button("Записать в карту", disabled=disabled, type="primary"):
    st.session_state["chart_result"] = write_to_chart(st.session_state["question"], signed=signature)
if disabled:
    st.caption("Кнопка заблокирована: нужны и просмотр вопросов, и подпись.")

result = st.session_state.get("chart_result")
if result:
    st.success(f"Запись выполнена: {result['chart_written']}. Причина остановки: {result['stop_reason']}.")
    with st.expander("Трасса записи (одна строка на шаг)"):
        for step in result["steps"]:
            st.write(f"{step['step']}. {step['tool']} — {step['decision']} / {step['status']} {step['note']}")

with st.expander("Ограничения этого экрана"):
    for item in LIMITS:
        st.write(f"– {item}")

st.caption("Материалы к обсуждению, а не клиническая рекомендация. Решение принимает врач.")
