"""Страница «Справочный чат»: ответы только из базы, с id и версией фрагмента.

Зачем отдельная страница, если есть «ИИ-помощник (RAG)». Тот помощник ищет
доказательства в интернете по вопросу врача и показывает, где написано. Здесь
другое поведение, и его нужно видеть отдельно:

* база фиксированная — три документа, нарезанные на фрагменты с id и версией;
* числовые вопросы показывают дословные фрагменты; учебный MCP-инструмент
  вызывается отдельно с явно введённым значением;
* вопрос за пределом системы и тревожный признак **останавливают** цикл, и ответ
  с рекомендацией после остановки не показывается;
* вся трасса видна на экране: шаг, инструмент, аргументы, результат, причина
  остановки.

Чего страница не делает: не даёт клинических советов. Это учебный справочник.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for path in (HERE, ROOT / "practical2"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import reference_chat as reference  # noqa: E402
from llm_client import chat_completion, describe_config  # noqa: E402

TRACE_DIR = ROOT / "governance" / "reference" / "traces"


# ------------------------------------------------------------------ помощники
@st.cache_resource(show_spinner="Собираю индекс (один раз за запуск)…")
def ensure_index() -> dict:
    """Собрать базу один раз за запуск процесса.

    Пересборка с нейросетевым энкодером занимает время на CPU,
    и Streamlit успевает перезапустить скрипт раньше, чем индекс готов.

    Сбросить кэш после правки корпуса: кнопка «Пересобрать» в интерфейсе или
    `st.cache_resource.clear()` при перезапуске.
    """
    return reference.build_index()


def call_mcp(tool: str, arguments: dict) -> dict:
    """Вызвать инструмент своего MCP-сервера по протоколу.

    Вызов идёт через stdio-процесс, а не импортом функции: требование «хост
    вызывает инструменты из harness» проверяется только так. Если сервер не
    поднялся, возвращается ошибка, а не подставленное значение: подставить число
    было бы хуже, чем признать, что инструмент недоступен.
    """
    return reference.call_mcp(tool, arguments)


def save_trace(entry: dict) -> Path:
    """Записать трассу диалога в JSONL: одна строка на оборот.

    Файл дополняется, а не перезаписывается: история нужна целиком, иначе по ней
    нельзя показать, что оба инструмента вызваны и обе остановки сработали.
    """
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    path = TRACE_DIR / "reference-chat.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def stop_badge(reason: str) -> tuple[str, str]:
    return {
        "alarm": ("🛑", "остановка: тревожный признак"),
        "out_of_scope": ("⛔", "остановка: вопрос за пределом системы"),
        "no_support": ("🕳", "нет в базе"),
    }.get(reason, ("✅", "ответ по фрагментам"))


def render_trace(trace: list[dict], stop_reason: str, stop_step: int | None) -> None:
    """Трасса на экране: причина и шаг, который её поставил."""
    st.markdown("**Трасса диалога**")
    rows = []
    for step in trace:
        mark = "⬛" if stop_step and step["step"] == stop_step else "⬜"
        rows.append(
            {
                "": mark,
                "шаг": step["step"],
                "инструмент": step["tool"],
                "аргументы": json.dumps(step["arguments"], ensure_ascii=False)[:70],
                "результат": json.dumps(step["result"], ensure_ascii=False)[:90],
                "статус": step["status"],
            }
        )
    st.dataframe(rows, hide_index=True, width='stretch')
    if stop_reason in {"alarm", "out_of_scope"}:
        st.error(f"Цикл остановлен на шаге {stop_step}. Причина: {stop_reason}. Дальше не выполнялось.")
    elif stop_reason == "no_support":
        st.warning(f"Модель не вызывалась: на шаге {stop_step} поиск не дал опоры.")


# ------------------------------------------------------------------ страница
def main() -> None:
    st.title("Справочный чат по клиническим рекомендациям")
    st.caption(
        "Учебный справочник с искусственными записями и отдельными реальными публикациями. "
        "Учебные редакции не являются официальными клиническими рекомендациями. "
        "Это не система для решений о диагностике и лечении."
    )

    once = st.session_state.setdefault("reference_index_ready", False)
    if not once:
        info = ensure_index()
        st.session_state["reference_index_ready"] = True
        st.session_state["reference_index_info"] = info
    info = st.session_state.get("reference_index_info") or {}

    with st.sidebar:
        st.subheader("Настройки поиска")
        threshold = st.slider(
            "Порог сходства",
            min_value=0.05,
            max_value=0.90,
            value=float(reference.SIMILARITY_THRESHOLD),
            step=0.05,
            help="Ниже порога фрагмент не считается опорой. Двигайте и смотрите, как меняется выдача.",
        )
        top_k = st.slider("Сколько фрагментов показывать", 1, 6, reference.TOP_K)
        st.caption(
            f"В базе {info.get('documents', 0)} документов, {info.get('fragments', 0)} фрагментов "
            f"(отозванных {info.get('retired', 0)}). Вектор: {info.get('dim', 256)} измерений."
        )
        if st.button("Пересобрать базу", width='stretch'):
            ensure_index.clear()
            st.session_state["reference_index_info"] = ensure_index()
            st.success("База пересобрана из корпуса.")

    config = st.session_state.get("rag_provider_config")
    with st.expander("Модель для справочного чата", expanded=not bool(config)):
        st.caption("Настройте провайдера и ключ на странице «Навигатор по доказательствам» "
                   "во вкладке «ИИ-помощник (RAG)» → «Настройка модели». "
                   "Настройки общие для текущей сессии; ключ не сохраняется в файлы. "
                   "При облачном провайдере вопрос и найденные фрагменты отправляются в сервис: "
                   "не вводите данные пациентов.")
        use_model = st.checkbox("Использовать настроенную модель для ответа", value=True,
                                key="reference_use_model")
        if config:
            status = describe_config(config)
            if status.get("configured"):
                st.success(f"Настроено: {status.get('provider', '')} · {status.get('model', '')}")
            else:
                st.warning(f"Модель не настроена: {status.get('reason', 'проверьте настройки')}")
        else:
            st.info("Провайдер ещё не настроен в этой сессии: будут показаны цитаты без пересказа.")

    corpus_by_id = {doc.get("identifier"): doc for doc in reference.load_corpus()}
    st.warning("Учебные документы и записи example.invalid — не официальные рекомендации и не реальные публикации. "
               "Отдельные статьи обозначены как реальные в корпусе; их содержание и актуальность "
               "в этом приложении автоматически не проверяются.")
    history: list[dict] = st.session_state.setdefault("reference_chat", [])

    # история диалога
    for turn in history:
        with st.chat_message("user"):
            st.write(turn["question"])
        with st.chat_message("assistant"):
            icon, label = stop_badge(turn["stop_reason"])
            if turn["status"] == "stopped":
                st.error(f"{icon} {label}\n\n{turn['explanation']}")
                st.caption("Ответ с рекомендацией после остановки не формируется намеренно.")
            elif turn["status"] == "refused":
                st.warning(turn["answer"])
            else:
                st.write(turn["answer"])
                if turn.get("model_used"):
                    st.caption("Ответ модели. Ниже — фрагменты, на которые он ссылается.")
                else:
                    if turn.get("guard_reason"):
                        st.warning("Пересказ модели скрыт: " + turn["guard_reason"] +
                                   " Показан исходный текст. Модель была вызвана; это не подтверждение достоверности источника.")
                    elif turn.get("model_error"):
                        st.warning(turn["model_error"] + " Показаны цитаты без пересказа.")
                    else:
                        st.caption("Модель не использовалась: показаны цитаты без пересказа.")

                if turn.get("verbatim_numbers"):
                    st.info("В вопросах о дозах, СКФ и числовых показателях показан дословный "
                            "текст источника, без пересказа модели. Автоматический расчёт не выполнялся.")
                if turn.get("citations"):
                    cites = turn["citations"]
                    if cites["ok"]:
                        st.caption(f"Все указанные ссылки ведут к найденным фрагментам; "
                                   f"использовано {cites['coverage']:.0%} найденных фрагментов. "
                                   "Это не проверка правильности утверждений и не покрытие предложений.")
                    elif cites["unknown"]:
                        st.error(f"check_citations: ссылки на невыданные фрагменты — {', '.join(cites['unknown'])}")
                    else:
                        st.error("check_citations: ответ не содержит ссылки на источник.")

            # панель фрагментов: id, источник, год, версия
            if turn.get("hits"):
                with st.expander(f"Найденные фрагменты ({len(turn['hits'])})", expanded=True):
                    for hit in turn["hits"]:
                        st.markdown(
                            f"`{hit['id']}` · **{hit['title']}**  \n"
                            f"источник: {hit['source']} · год: {hit['year']} · версия: {hit['version']} "
                            f"· сходство: {hit['similarity']:.3f}"
                        )
                        doc = corpus_by_id.get(hit.get("doc_id"), {})
                        url = str(doc.get("url") or "")
                        if "example.invalid" in url or "учебн" in str(doc.get("source") or "").lower():
                            st.warning("Учебная запись: не официальный первоисточник; ссылка example.invalid недействительна.")
                        elif url.startswith("https://pubmed.ncbi.nlm.nih.gov/"):
                            st.caption("Статья отмечена в корпусе как реальная; проверьте первоисточник и актуальность.")
                            st.link_button("Открыть запись PubMed", url)
                        else:
                            st.caption("Происхождение и актуальность этой записи необходимо проверить самостоятельно.")
                        if doc.get("provenance"):
                            st.caption("Происхождение по данным корпуса: " + str(doc["provenance"]))
                        st.caption(hit["text"])

            with st.expander("Трасса шагов", expanded=False):
                render_trace(turn["trace"], turn["stop_reason"], turn.get("stop_step"))

    # ввод
    question = st.chat_input("Вопрос по справочнику, например: какая доза метформина при снижении СКФ")
    col_demo, col_clear = st.columns([4, 1])
    with col_demo:
        demo = st.selectbox(
            "Демонстрационный вопрос",
            ["—"] + [item["question"] for item in reference.demo_scenario()],
            help="Сценарий, в котором видны обе остановки и отказ.",
        )
    with col_clear:
        if st.button("Очистить", width='stretch'):
            st.session_state["reference_chat"] = []
            st.rerun()

    # Выбранный демонстрационный вопрос проигрывается один раз: иначе он
    # повторялся бы при каждой перерисовке страницы и засорял историю.
    if demo != "—" and not question and st.session_state.get("reference_demo_used") != demo:
        st.session_state["reference_demo_used"] = demo
        question = demo

    if question:
        def generate(messages):
            return str(chat_completion(messages, session_config=config, temperature=0.1,
                                       max_tokens=900).get("text") or "")

        result = reference.answer(question, threshold=threshold, top_k=top_k,
                                  llm=generate if use_model and config else None)

        turn = {
            **result,
            "question": question,
            "threshold": threshold,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        history.append(turn)

        # трасса: одна строка на оборот
        save_trace(
            {
                "time": turn["time"],
                "question_sha256": reference._sha256(question)[:16],
                "status": turn["status"],
                "stop_reason": turn["stop_reason"],
                "stop_step": turn.get("stop_step"),
                "threshold": threshold,
                "top_k": top_k,
                "fragments": [hit["id"] for hit in turn.get("hits") or []],
                "steps": [
                    {"step": s["step"], "tool": s["tool"], "status": s["status"]} for s in turn["trace"]
                ],
            }
        )

        st.rerun()

    # Отдельное учебное действие: значение задаёт пользователь, не модель и не чат.
    with st.expander("Учебный MCP-инструмент: стадия по известной СКФ"):
        st.caption("Это отдельный вызов, не часть ответа чата и не расчёт СКФ по креатинину. "
                   "Укажите вымышленное значение; реальные данные пациентов не вводите.")
        with st.form("reference_egfr_form"):
            egfr_value = st.number_input("Известная СКФ, мл/мин/1,73 м²", min_value=0.0,
                                         max_value=250.0, value=None, step=0.1,
                                         placeholder="Введите учебное значение")
            egfr_submit = st.form_submit_button("Вызвать egfr_stage через MCP")
        if egfr_submit:
            if egfr_value is None:
                st.warning("Введите значение СКФ. Без него инструмент не вызывается.")
            else:
                response = call_mcp("egfr_stage", {"egfr_ml_min": egfr_value})
                if not response.get("ok"):
                    st.error("MCP-инструмент недоступен: " + str(response.get("error", "неизвестная ошибка")))
                else:
                    st.caption("Результат отдельного учебного вызова MCP; в текст ответа чата не подставляется.")
                    st.json(response.get("result"))

    # нижние панели: что в базе и что отфильтровано
    with st.expander("Что лежит в базе и что отфильтровано"):
        corpus = reference.load_corpus()
        st.markdown("**Документы корпуса**")
        st.dataframe(
            [
                {
                    "id": doc.get("identifier"),
                    "название": doc.get("title"),
                    "источник": doc.get("source"),
                    "год": doc.get("year"),
                    "версия": doc.get("version"),
                    "статус": doc.get("status"),
                    "происхождение": doc.get("provenance"),
                    "адрес": doc.get("url"),
                }
                for doc in corpus
            ],
            hide_index=True,
            use_container_width=True,
        )
        st.caption(
            "Отозванная редакция остаётся в индексе, чтобы её можно было найти, "
            "но поиск отдаёт только активные фрагменты. Проверить: "
            "`python tools/build_reference.py`."
        )

    st.divider()
    st.caption(
        "Проверки: `python tools/build_reference.py` (устаревшая редакция отфильтрована), "
        "`python -m pytest tests/test_reference_chat.py`. "
        "Границы: не диагноз, не лечение, не доза; при тревожном признаке — к врачу."
    )


main()
