"""Offline smoke check for this standalone MCP kit (no external API calls)."""

from pathlib import Path

import utils
from mcp_client import call_tool_sync, fetch_demo_state_sync

# Контракт сервера: без любого из этих tools набор неполный. Полный список
# намеренно не фиксируется — комплект может отставать от репозитория, но он не
# должен терять инструменты молча.
REQUIRED_TOOLS = {
    "list_sources",
    "search_publications",
    "search_europepmc",
    "search_minzdrav",
    "summarize_text",
    # Скиллы выставляются наружу как tools: каталог, инструкции и запуск.
    "list_skills",
    "read_skill",
    "run_skill",
}


def main() -> int:
    directory = Path(__file__).resolve().parent
    if utils.BASE_DIR != directory:
        raise RuntimeError(f"Imported another copy: {utils.BASE_DIR}")
    if not (directory / "tools" / "mcp_config.py").is_file():
        raise RuntimeError("tools/mcp_config.py is missing.")
    state = fetch_demo_state_sync()
    missing = REQUIRED_TOOLS - set(state["tool_names"])
    if missing:
        raise RuntimeError(f"Missing MCP tools: {sorted(missing)}")
    # Девять источников: шесть «литературных» плюс PubMed, ClinicalTrials и Crossref.
    # Раньше здесь стояло 6, и проверка падала на собственном наборе ещё до
    # первого запуска — число источников было скопировано из старого README.
    if len(state["sources"]) != 9:
        raise RuntimeError(f"Expected 9 sources, got {len(state['sources'])}")
    skills = call_tool_sync("list_skills", {})
    if len(skills.get("skills") or []) < 3:
        raise RuntimeError(f"Expected at least 3 skills, got {skills.get('skills')}")
    result = call_tool_sync(
        "summarize_text",
        {
            "text": ("Агенты собирают публикации. Другой агент проверяет релевантность. "
                     "Результат показан пользователю."),
            "max_sentences": 2,
        },
    )
    if not result.get("summary"):
        raise RuntimeError("summarize_text returned no summary.")
    if not str(result.get("method", "")).startswith(("sumy_lsa", "sumy_lsa_regex")):
        raise RuntimeError(f"Actual LSA unavailable: {result.get('method')}")
    print(f"OK: real MCP stdio handshake, {len(state['tool_names'])} tools, "
          f"{len(skills['skills'])} skills, "
          f"{len(state['sources'])} sources, actual Russian LSA.")
    print("No source API requests were made.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
