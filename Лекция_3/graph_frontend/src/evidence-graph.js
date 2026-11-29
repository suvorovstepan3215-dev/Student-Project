import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  forceZ,
} from "d3-force-3d";

const NODE_COLORS = {
  trial: "#007F8B",
  paper: "#E56B12",
  author: "#5B4BB7",
  intervention: "#C33472",
  condition: "#4E8700",
  outcome: "#0072CE",
  // Карта противоречий
  topic: "#7B1FA2",
  claim: "#00695C",
  // Граф цитирований: тип публикации, а не роль в графе
  review: "#6A1B9A",
  meta: "#4527A0",
  rct: "#0072CE",
  cohort: "#00838F",
  case: "#8D6E63",
  guideline: "#00695C",
};
const TYPE_LABELS = {
  trial: "Клиническое исследование",
  paper: "Публикация",
  author: "Автор",
  intervention: "Вмешательство / препарат",
  condition: "Изучаемое состояние",
  outcome: "Исход / результат",
  topic: "Тема расхождения",
  claim: "Утверждение источника",
  review: "Обзор",
  meta: "Мета-анализ",
  rct: "Рандомизированное исследование",
  cohort: "Когортное исследование",
  case: "Описание случая",
  guideline: "Клиническая рекомендация",
};
const RELATION_LABELS = {
  trial_publication: "Точное совпадение NCT в PubMed",
  authored_by: "Авторство по идентификатору OpenAlex",
  author_name_unmatched: "Имя автора без проверки личности",
  registered_intervention: "Вмешательство указано в реестре",
  registered_condition: "Состояние указано в реестре",
  reported_outcome: "Исход из раздела результатов реестра",
  cites: "Цитирование по OpenAlex",
  topic_claim: "Утверждение относится к теме",
  agrees: "Расхождение объяснимо",
  contradicts: "Противоречит",
  shared_reference: "Ссылка на работу вне выборки",
};
const RELATION_COLORS = {
  trial_publication: "#0072CE",
  authored_by: "#6A1B9A",
  author_name_unmatched: "#D81B60",
  registered_intervention: "#009688",
  registered_condition: "#F57C00",
  reported_outcome: "#00A3A3",
  cites: "#303F9F",
  topic_claim: "#9575CD",
  agrees: "#2E7D32",
  contradicts: "#C62828",
  shared_reference: "#90A4AE",
};

function colorForNode(node) {
  return Object.values(NODE_COLORS).includes(node.color) ? node.color : NODE_COLORS.paper;
}

function colorForLink(link) {
  return RELATION_COLORS[link.type] || "#747D79";
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}

function getData() {
  const encoded = document.getElementById("evidence-graph-data")?.textContent?.trim() || "";
  if (!encoded) return { nodes: [], links: [] };
  const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

function renderDetails(node, relatedLinks = []) {
  const panel = document.getElementById("details");
  panel.replaceChildren();
  if (!node) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "Нажмите на вершину, чтобы открыть сведения.";
    panel.appendChild(empty);
    return;
  }

  const badge = document.createElement("div");
  badge.className = "node-badge";
  badge.style.setProperty("--node-color", colorForNode(node));
  badge.textContent = TYPE_LABELS[node.type] || "Элемент графа";
  panel.appendChild(badge);

  const title = document.createElement("h3");
  title.textContent = node.label || "Без названия";
  panel.appendChild(title);

  for (const entry of node.details || []) {
    if (!entry || !entry.value) continue;
    const row = document.createElement("div");
    row.className = "detail-row";
    const key = document.createElement("span");
    key.className = "detail-key";
    key.textContent = entry.label || "Сведения";
    const value = document.createElement("span");
    value.className = "detail-value";
    value.textContent = String(entry.value);
    row.append(key, value);
    panel.appendChild(row);
  }
  const connected = relatedLinks.filter((link) => link.source?.id === node.id || link.target?.id === node.id);
  if (connected.length) {
    const heading = document.createElement("h4");
    heading.textContent = `Связи (${connected.length})`;
    panel.appendChild(heading);
    for (const link of connected.slice(0, 40)) {
      const item = document.createElement("div");
      item.className = "detail-row relation-detail";
      const title = document.createElement("span");
      title.className = "detail-value";
      const other = link.source?.id === node.id ? link.target : link.source;
      title.textContent = `${RELATION_LABELS[link.type] || link.type}: ${other?.label || other?.id || "вершина"}`;
      const basis = document.createElement("span");
      basis.className = "detail-key";
      basis.textContent = link.relation_basis || "Основание связи не задано";
      item.append(title, basis);
      panel.appendChild(item);
    }
    if (connected.length > 40) {
      const note = document.createElement("p");
      note.className = "identity-note";
      note.textContent = `Показаны первые 40 из ${connected.length} связей.`;
      panel.appendChild(note);
    }
  }
  if (node.summary) {
    const heading = document.createElement("h4");
    heading.textContent = "Краткое описание";
    panel.appendChild(heading);
    const summary = document.createElement("p");
    summary.className = "summary-text";
    summary.textContent = node.summary;
    panel.appendChild(summary);
  }
  if (node.identity_note) {
    const note = document.createElement("p");
    note.className = "identity-note";
    note.textContent = node.identity_note;
    panel.appendChild(note);
  }
  if (node.url && /^https:\/\//i.test(node.url)) {
    const link = document.createElement("a");
    link.className = "primary-link";
    link.href = node.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Открыть первоисточник ↗";
    panel.appendChild(link);
  }
}

function positionNodeCard(x, y) {
  const card = document.getElementById("node-card");
  const wrapper = document.getElementById("graph-wrap");
  if (!card || card.hidden) return;
  const margin = 12;
  const width = card.offsetWidth || 264;
  const height = card.offsetHeight || 180;
  const left = Math.max(margin, Math.min(wrapper.clientWidth - width - margin, x + 16));
  let top = y - 22;
  if (top + height > wrapper.clientHeight - margin) top = y - height - 16;
  top = Math.max(margin, Math.min(wrapper.clientHeight - height - margin, top));
  card.style.left = `${left}px`;
  card.style.top = `${top}px`;
}

function renderNodeCard(node, onDismiss, onFocus) {
  const card = document.getElementById("node-card");
  card.replaceChildren();
  if (!node) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  const head = document.createElement("div");
  head.className = "node-card-head";
  const badge = document.createElement("div");
  badge.className = "node-badge";
  badge.style.setProperty("--node-color", colorForNode(node));
  badge.textContent = TYPE_LABELS[node.type] || "Элемент графа";
  const close = document.createElement("button");
  close.className = "node-card-close";
  close.type = "button";
  close.setAttribute("aria-label", "Закрыть карточку");
  close.textContent = "×";
  close.addEventListener("click", onDismiss);
  head.append(badge, close);
  card.appendChild(head);

  const title = document.createElement("h3");
  title.textContent = node.label || "Без названия";
  card.appendChild(title);
  const focusButton = document.createElement("button");
  focusButton.className = "card-action";
  focusButton.id = "focus-neighborhood";
  focusButton.type = "button";
  focusButton.textContent = "Показать окружение вершины";
  focusButton.addEventListener("click", onFocus);
  card.appendChild(focusButton);
  if (node.summary) {
    const summary = document.createElement("p");
    const text = String(node.summary);
    summary.textContent = text.length > 180 ? `${text.slice(0, 177)}…` : text;
    card.appendChild(summary);
  }
  const facts = document.createElement("div");
  facts.className = "card-facts";
  for (const entry of (node.details || []).filter((item) => item?.value).slice(0, 3)) {
    const fact = document.createElement("div");
    fact.className = "card-fact";
    const key = document.createElement("strong");
    key.textContent = `${entry.label || "Сведения"}: `;
    fact.append(key, document.createTextNode(String(entry.value)));
    facts.appendChild(fact);
  }
  if (facts.childElementCount) card.appendChild(facts);
  if (node.url && /^https:\/\//i.test(node.url)) {
    const link = document.createElement("a");
    link.className = "card-link";
    link.href = node.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Первоисточник ↗";
    card.appendChild(link);
  }
}

function bindControl(id, action) {
  const button = document.getElementById(id);
  if (!button) return;
  button.type = "button";
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    action();
  });
}

function renderRelationLegend() {
  const legend = document.getElementById("relation-legend");
  legend.replaceChildren();
  const title = document.createElement("span");
  title.className = "edge-legend-title";
  title.textContent = "Тип связи и происхождение";
  legend.appendChild(title);
  for (const [type, label] of Object.entries(RELATION_LABELS)) {
    const item = document.createElement("span");
    item.className = "edge-item";
    const line = document.createElement("span");
    line.className = "edge-line";
    line.style.setProperty("--c", RELATION_COLORS[type]);
    if (type === "author_name_unmatched") line.classList.add("dashed");
    const text = document.createElement("span");
    text.textContent = label;
    item.append(line, text);
    legend.appendChild(item);
  }
}

function nodeRadius(node) {
  if (node.type === "paper") return 18 + Math.min(7, Math.log1p(Number(node.citation_count) || 0) * 1.35);
  if (node.type === "trial") return 13;
  if (node.type === "author") return 8;
  if (node.type === "outcome") return 11;
  return 10;
}

function typeLabelColor(type) {
  return {
    trial: "#00484F",
    paper: "#703100",
    author: "#2F2670",
    intervention: "#6A1B40",
    condition: "#315300",
    outcome: "#004B87",
  }[type] || "#111827";
}

function drawNodeShape(context, node, x, y, radius) {
  context.beginPath();
  if (node.type === "trial") {
    context.moveTo(x, y - radius);
    context.lineTo(x + radius, y);
    context.lineTo(x, y + radius);
    context.lineTo(x - radius, y);
    context.closePath();
  } else if (node.type === "author") {
    context.rect(x - radius * 0.82, y - radius * 0.82, radius * 1.64, radius * 1.64);
  } else if (node.type === "intervention") {
    context.moveTo(x, y - radius);
    context.lineTo(x + radius * 0.92, y + radius * 0.78);
    context.lineTo(x - radius * 0.92, y + radius * 0.78);
    context.closePath();
  } else if (node.type === "outcome") {
    for (let side = 0; side < 6; side++) {
      const angle = -Math.PI / 2 + (side * 2 * Math.PI) / 6;
      const px = x + Math.cos(angle) * radius;
      const py = y + Math.sin(angle) * radius;
      if (side === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    }
    context.closePath();
  } else if (node.type === "condition") {
    for (let side = 0; side < 5; side++) {
      const angle = -Math.PI / 2 + (side * 2 * Math.PI) / 5;
      const px = x + Math.cos(angle) * radius;
      const py = y + Math.sin(angle) * radius;
      if (side === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    }
    context.closePath();
  } else {
    context.arc(x, y, radius, 0, Math.PI * 2);
  }
}

function createGraph(initialData) {
  const wrapper = document.getElementById("graph-wrap");
  const container = document.getElementById("graph");
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-label", "Интерактивный граф. WASD или стрелки перемещают вид; перетаскивание вращает; нажмите на вершину для сведений.");
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-keyshortcuts", "W A S D ArrowUp ArrowDown ArrowLeft ArrowRight");
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab";
  container.replaceChildren(canvas);
  const context = canvas.getContext("2d");
  if (!context) {
    const error = document.createElement("p");
    error.className = "webgl-note";
    error.textContent = "Не удалось создать Canvas-граф в этом браузере.";
    wrapper.appendChild(error);
    return;
  }

  let nodes = [];
  let links = [];
  let visibleNodes = [];
  let visibleLinks = [];
  let nodeById = new Map();
  let adjacencyById = new Map();
  let allTypes = [];
  let allTerms = [];
  let termColorMap = {};
  let activeTypes = new Set();
  let activeTerms = new Set();
  let showUnmatchedTrials = false;
  let focusNodeId = null;
  let searchQuery = "";
  let simulation = null;
  let linkForce = null;
  let refitTimer = null;
  let selectedNode = null;
  let hoverNode = null;
  let screenNodes = [];
  let pointerStart = null;
  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let yaw = 0.28;
  let pitch = -0.18;
  let cameraDistance = 900;
  let rafPending = false;

  const size = () => ({
    width: Math.max(320, wrapper.clientWidth || 640),
    height: Math.max(360, wrapper.clientHeight || 570),
  });

  function project(node, width, height) {
    const cosYaw = Math.cos(yaw);
    const sinYaw = Math.sin(yaw);
    const cosPitch = Math.cos(pitch);
    const sinPitch = Math.sin(pitch);
    const rx = node.x * cosYaw - node.z * sinYaw;
    const rz = node.x * sinYaw + node.z * cosYaw;
    const ry = node.y * cosPitch - rz * sinPitch;
    const depth = node.y * sinPitch + rz * cosPitch;
    const perspective = Math.max(0.48, Math.min(2.2, cameraDistance / (cameraDistance + depth)));
    return {
      x: width / 2 + panX + rx * zoom * perspective,
      y: height / 2 + panY + ry * zoom * perspective,
      depth,
      perspective,
    };
  }

  function scheduleDraw() {
    if (rafPending) return;
    rafPending = true;
    window.requestAnimationFrame(() => {
      rafPending = false;
      draw();
    });
  }

  function fitGraph() {
    if (!visibleNodes.length) return;
    let extent = 1;
    for (const node of visibleNodes) {
      extent = Math.max(extent, Math.hypot(node.x || 0, node.y || 0, node.z || 0));
    }
    const { width, height } = size();
    zoom = Math.max(0.04, Math.min(8, Math.min(width, height) * 0.39 / Math.max(80, extent)));
    cameraDistance = Math.max(700, extent * 3.2);
    panX = 0;
    panY = 0;
    scheduleDraw();
  }

  function updateVisibleCount() {
    const counter = document.getElementById("visible-count");
    const hiddenUnmatched = allTerms.length && !showUnmatchedTrials
      ? nodes.filter((node) => node.type === "trial" && !(node.query_terms || []).length).length
      : 0;
    const relevanceNote = hiddenUnmatched ? ` · скрыто без явного совпадения: ${hiddenUnmatched}` : "";
    const focusNote = focusNodeId ? " · показано окружение выбранной вершины" : "";
    const searchNote = searchQuery.trim() ? ` · поиск: “${searchQuery.trim()}”` : "";
    counter.textContent = `Показано ${visibleNodes.length} из ${nodes.length} вершин · ${visibleLinks.length} из ${links.length} связей${relevanceNote}${focusNote}${searchNote}`;
    const stats = document.getElementById("graph-stats");
    if (stats) {
      const counts = visibleNodes.reduce((acc, node) => {
        acc[node.type] = (acc[node.type] || 0) + 1;
        return acc;
      }, {});
      const parts = ["trial", "paper", "author", "intervention", "condition", "outcome"]
        .filter((type) => counts[type])
        .map((type) => `${TYPE_LABELS[type]}: ${counts[type]}`);
      stats.textContent = parts.length ? `Видимые вершины по типам: ${parts.join(" · ")}` : "Нет вершин под текущими фильтрами.";
    }
    const exitButton = document.getElementById("exit-focus");
    const allGraphButton = document.getElementById("show-all-graph");
    const cardFocusButton = document.getElementById("focus-neighborhood");
    if (exitButton) exitButton.hidden = !focusNodeId;
    if (allGraphButton) allGraphButton.disabled = !focusNodeId;
    if (cardFocusButton && selectedNode) {
      cardFocusButton.textContent = focusNodeId === selectedNode.id
        ? "Вернуться к графу с фильтрами"
        : "Показать окружение вершины";
    }
  }

  function renderFilterControls(termColors) {
    const termGroup = document.getElementById("term-filter-group");
    const termContainer = document.getElementById("term-filters");
    const typeContainer = document.getElementById("type-filters");
    const unmatchedControl = document.getElementById("include-unmatched");
    termContainer.replaceChildren();
    typeContainer.replaceChildren();
    termGroup.hidden = !allTerms.length;
    unmatchedControl.checked = showUnmatchedTrials;
    unmatchedControl.disabled = !allTerms.length;
    unmatchedControl.onchange = () => {
      showUnmatchedTrials = unmatchedControl.checked;
      refreshVisibleGraph({ fit: true });
    };

    function appendOption(container, label, color, checked, onChange, count = null) {
      const option = document.createElement("label");
      option.className = "filter-option";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = checked;
      checkbox.addEventListener("change", () => onChange(checkbox.checked));
      const swatch = document.createElement("span");
      swatch.className = "filter-swatch";
      swatch.style.setProperty("--filter-color", color);
      const text = document.createElement("span");
      text.textContent = count === null ? label : `${label} (${count})`;
      option.append(checkbox, swatch, text);
      container.appendChild(option);
    }

    for (const term of allTerms) {
      const matches = nodes.filter((node) => (node.query_terms || []).includes(term)).length;
      appendOption(termContainer, term, termColors[term] || "#69736E", activeTerms.has(term), (checked) => {
        if (checked) activeTerms.add(term);
        else activeTerms.delete(term);
        refreshVisibleGraph({ fit: true });
      }, matches);
    }
    for (const type of allTypes) {
      const count = nodes.filter((node) => node.type === type).length;
      appendOption(typeContainer, TYPE_LABELS[type] || type, colorForNode({ type, color: NODE_COLORS[type] }), activeTypes.has(type), (checked) => {
        if (checked) activeTypes.add(type);
        else activeTypes.delete(type);
        refreshVisibleGraph({ fit: true });
      }, count);
    }
  }

  function walkGraph(seedIds, maxDepth = Infinity, canVisit = () => true) {
    const reached = new Set(seedIds);
    const queue = [...seedIds].map((id) => [id, 0]);
    for (let index = 0; index < queue.length; index++) {
      const [current, depth] = queue[index];
      if (depth >= maxDepth) continue;
      for (const nextId of adjacencyById.get(current) || []) {
        if (reached.has(nextId) || !canVisit(nodeById.get(nextId))) continue;
        reached.add(nextId);
        queue.push([nextId, depth + 1]);
      }
    }
    return reached;
  }

  function refreshVisibleGraph({ fit = false } = {}) {
    const filteringTerms = allTerms.length > 0 && activeTerms.size < allTerms.length;
    const termMatches = (node) => !filteringTerms || (node.query_terms || []).some((term) => activeTerms.has(term));
    let unmatchedRelated = new Set();
    if (allTerms.length && showUnmatchedTrials) {
      const unmatchedSeeds = nodes.filter((node) => node.type === "trial" && !(node.query_terms || []).length).map((node) => node.id);
      unmatchedRelated = walkGraph(
        unmatchedSeeds,
        Infinity,
        (node) => node && (node.type !== "trial" || !(node.query_terms || []).length),
      );
    }
    let candidates = nodes.filter((node) =>
      activeTypes.has(node.type)
      && (termMatches(node) || unmatchedRelated.has(node.id))
    );
    if (allTerms.length && !showUnmatchedTrials) {
      const matchedSeeds = nodes.filter((node) => node.type === "trial" && (node.query_terms || []).length && termMatches(node)).map((node) => node.id);
      const relevantIds = walkGraph(
        matchedSeeds,
        Infinity,
        (node) => node && termMatches(node) && (node.type !== "trial" || (node.query_terms || []).length > 0),
      );
      candidates = candidates.filter((node) => relevantIds.has(node.id));
    }

    const query = searchQuery.trim().toLowerCase();
    if (query) {
      const tokens = query.split(/\s+/).filter(Boolean);
      candidates = candidates.filter((node) => {
        const haystack = [
          node.id,
          node.label,
          node.summary,
          node.url,
          ...(node.query_terms || []),
          ...((node.details || []).flatMap((entry) => [entry?.label, entry?.value])),
        ].filter(Boolean).join(" ").toLowerCase();
        return tokens.every((token) => haystack.includes(token));
      });
    }

    let candidateIds = new Set(candidates.map((node) => node.id));
    if (focusNodeId && !candidateIds.has(focusNodeId)) focusNodeId = null;
    if (focusNodeId) {
      candidateIds = walkGraph([focusNodeId], 2, (node) => node && candidateIds.has(node.id));
      candidates = candidates.filter((node) => candidateIds.has(node.id));
    }
    visibleNodes = candidates;
    const visibleIds = new Set(visibleNodes.map((node) => node.id));
    if (selectedNode && !visibleIds.has(selectedNode.id)) {
      selectedNode = null;
      renderDetails(null);
      renderNodeCard(null);
    }
    if (hoverNode && !visibleIds.has(hoverNode.id)) hoverNode = null;
    visibleLinks = links.filter((link) =>
      visibleIds.has(link.source.id)
      && visibleIds.has(link.target.id)
      && (!filteringTerms
        || (link.query_terms || []).some((term) => activeTerms.has(term))
        || (showUnmatchedTrials && unmatchedRelated.has(link.source.id) && unmatchedRelated.has(link.target.id)))
    );
    if (selectedNode) renderDetails(selectedNode, visibleLinks);
    if (simulation && linkForce) {
      simulation.stop();
      linkForce.links(visibleLinks);
      simulation.nodes(visibleNodes);
      if (visibleNodes.length) {
        const alpha = visibleNodes.length > 3000 ? 0.35 : visibleNodes.length > 1000 ? 0.55 : 0.85;
        simulation.alpha(alpha).restart();
      }
      if (fit) {
        if (refitTimer) window.clearTimeout(refitTimer);
        refitTimer = window.setTimeout(fitGraph, 300);
      }
    }
    updateVisibleCount();
    scheduleDraw();
  }

  function exportFilteredGraph() {
    const typeNames = [...activeTypes].map((type) => TYPE_LABELS[type] || type).join(", ") || "нет";
    const terms = [...activeTerms].join(", ") || "нет";
    const countsByType = visibleNodes.reduce((acc, node) => {
      const label = TYPE_LABELS[node.type] || node.type;
      acc[label] = (acc[label] || 0) + 1;
      return acc;
    }, {});
    const relationCounts = visibleLinks.reduce((acc, link) => {
      const label = RELATION_LABELS[link.type] || link.type;
      acc[label] = (acc[label] || 0) + 1;
      return acc;
    }, {});
    const lines = [
      "ГРАФ НАУЧНЫХ СВЯЗЕЙ — ВЫГРУЗКА ДЛЯ АНАЛИЗА",
      `Создано: ${new Date().toISOString()}`,
      `Вершины: ${visibleNodes.length} из ${nodes.length}`,
      `Связи: ${visibleLinks.length} из ${links.length}`,
      `Активные поисковые термины: ${terms}`,
      `Активные типы вершин: ${typeNames}`,
      `Поисковый фильтр: ${searchQuery.trim() || "нет"}`,
      `Записи без явного совпадения включены: ${showUnmatchedTrials ? "да" : "нет"}`,
      `Фокус графа: ${focusNodeId ? (nodeById.get(focusNodeId)?.label || focusNodeId) : "весь граф"}`,
      "",
      "СВОДКА ПО ВИДИМЫМ ВЕРШИНАМ",
      ...Object.entries(countsByType).sort((a, b) => b[1] - a[1]).map(([label, count]) => `- ${label}: ${count}`),
      "",
      "СВОДКА ПО СВЯЗЯМ",
      ...Object.entries(relationCounts).sort((a, b) => b[1] - a[1]).map(([label, count]) => `- ${label}: ${count}`),
      "",
      "ПРИМЕЧАНИЕ: явное совпадение термина — лексический сигнал с указанными полями, не экспертная релевантность. Связи описывают происхождение/поля источника; числовой вероятности или оценки качества нет. Запись в реестре и зарегистрированный исход не доказывают пользу или вред. Перед клинической интерпретацией откройте первоисточник.",
      "",
      "ВЕРШИНЫ",
    ];
    for (const node of visibleNodes) {
      lines.push(`\n[${TYPE_LABELS[node.type] || node.type}] ${node.label || "Без названия"}`);
      lines.push(`ID: ${node.id}`);
      if (node.query_terms?.length) lines.push(`Термины: ${node.query_terms.join("; ")}`);
      if (node.query_match_fields && Object.keys(node.query_match_fields).length) {
        lines.push(`Поля совпадения: ${Object.entries(node.query_match_fields).map(([term, fields]) => `${term}: ${fields.join(", ")}`).join("; ")}`);
      }
      for (const detail of node.details || []) {
        if (detail?.value) lines.push(`${detail.label}: ${detail.value}`);
      }
      if (node.url) lines.push(`Источник: ${node.url}`);
      if (node.summary) lines.push(`Описание: ${node.summary}`);
    }
    lines.push("\nСВЯЗИ");
    for (const link of visibleLinks) {
      lines.push(
        `${link.source.label || link.source.id} -> ${link.target.label || link.target.id} | тип: ${RELATION_LABELS[link.type] || link.type} | основание: ${link.relation_basis || "не указано"} | термин: ${(link.query_terms || []).join(", ") || "не определён"}`
      );
    }
    const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `evidence-graph-${new Date().toISOString().replace(/[:.]/g, "-")}.txt`;
    anchor.style.display = "none";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  function findNearest(x, y) {
    let found = null;
    let distanceLimit = 22;
    for (let index = screenNodes.length - 1; index >= 0; index--) {
      const entry = screenNodes[index];
      const distance = Math.hypot(x - entry.x, y - entry.y);
      const limit = Math.max(distanceLimit, entry.hitRadius);
      if (distance <= limit) {
        found = entry.node;
        distanceLimit = distance;
      }
    }
    return found;
  }

  function setSelected(node) {
    selectedNode = node;
    if (!node) {
      renderDetails(null);
      renderNodeCard(null);
      window.dispatchEvent(new CustomEvent("evidence-graph-background-selected"));
      scheduleDraw();
      return;
    }
    renderDetails(node, visibleLinks);
    renderNodeCard(node, () => setSelected(null), () => {
      focusNodeId = focusNodeId === node.id ? null : node.id;
      refreshVisibleGraph({ fit: true });
    });
    window.dispatchEvent(new CustomEvent("evidence-graph-node-selected", { detail: { nodeId: node.id } }));
    scheduleDraw();
  }

  function drawArrow(source, target, color) {
    const angle = Math.atan2(target.y - source.y, target.x - source.x);
    const x = source.x * 0.72 + target.x * 0.28;
    const y = source.y * 0.72 + target.y * 0.28;
    const size = 4.5;
    context.beginPath();
    context.moveTo(x, y);
    context.lineTo(x - size * Math.cos(angle - 0.45), y - size * Math.sin(angle - 0.45));
    context.lineTo(x - size * Math.cos(angle + 0.45), y - size * Math.sin(angle + 0.45));
    context.closePath();
    context.fillStyle = color;
    context.fill();
  }

  function draw() {
    const { width, height } = size();
    const ratio = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    context.fillStyle = "#F7F8F6";
    context.fillRect(0, 0, width, height);

    const projected = new Map(visibleNodes.map((node) => [node.id, { node, ...project(node, width, height) }]));
    const visible = [...projected.values()].filter((entry) =>
      entry.x >= -48 && entry.x <= width + 48 && entry.y >= -48 && entry.y <= height + 48
    );
    const visibleIds = new Set(visible.map((entry) => entry.node.id));
    const activeFocusNode = selectedNode || hoverNode;
    const highlightIds = new Set();
    if (activeFocusNode) {
      highlightIds.add(activeFocusNode.id);
      for (const nextId of adjacencyById.get(activeFocusNode.id) || []) highlightIds.add(nextId);
    }
    const dimmed = highlightIds.size > 0;

    for (const link of visibleLinks) {
      const source = projected.get(link.source.id);
      const target = projected.get(link.target.id);
      if (!source || !target || (!visibleIds.has(source.node.id) && !visibleIds.has(target.node.id))) continue;
      const color = colorForLink(link);
      const linkHighlighted = !dimmed || (highlightIds.has(source.node.id) && highlightIds.has(target.node.id));
      context.beginPath();
      context.moveTo(source.x, source.y);
      context.lineTo(target.x, target.y);
      context.strokeStyle = color;
      context.globalAlpha = linkHighlighted
        ? Math.max(0.58, Math.min(0.95, 0.76 + (source.perspective + target.perspective - 2) * 0.16))
        : 0.08;
      context.lineWidth = Math.max(1.2, (linkHighlighted ? 2.6 : 1.4) * Math.min(source.perspective, target.perspective));
      context.setLineDash(link.type === "author_name_unmatched" ? [6, 4] : []);
      context.stroke();
      context.setLineDash([]);
      context.globalAlpha = 1;
      if (linkHighlighted && ["trial_publication", "cites"].includes(link.type)) drawArrow(source, target, color);
    }

    const orderedNodes = visible.sort((a, b) => a.depth - b.depth);
    screenNodes = [];
    const candidates = [];
    for (const entry of orderedNodes) {
      const { node, x, y, perspective } = entry;
      const radius = Math.max(7, Math.min(28, nodeRadius(node) * zoom * perspective));
      screenNodes.push({ node, x, y, hitRadius: Math.max(18, radius + 7) });
      const isSelected = selectedNode?.id === node.id;
      const isHovered = hoverNode?.id === node.id;
      const isHighlighted = !dimmed || highlightIds.has(node.id);
      context.globalAlpha = isHighlighted ? 1 : 0.18;
      drawNodeShape(context, node, x, y, radius);
      context.fillStyle = colorForNode(node);
      context.fill();
      context.strokeStyle = isSelected ? "#A4773D" : (isHovered ? "#245C54" : "#26383A");
      context.lineWidth = isSelected ? 4.2 : (isHovered ? 3.4 : 2.6);
      context.stroke();
      context.globalAlpha = 1;
      if (isSelected) positionNodeCard(x, y);

      if (visibleNodes.length <= 45 || zoom >= 0.42 || isSelected || isHovered || isHighlighted) {
        const centerDistance = Math.hypot(x - (width / 2 + panX), y - (height / 2 + panY));
        const typePriority = node.type === "paper" ? 80 : node.type === "trial" ? 65 : 35;
        const priority = (isSelected ? 100000 : 0) + (isHovered ? 50000 : 0) + (isHighlighted ? 5000 : 0) + typePriority - centerDistance * 0.08;
        candidates.push({ node, x, y, radius, priority, isSelected, isHovered });
      }
    }

    const labelBudget = visibleNodes.length <= 45
      ? visibleNodes.length
      : Math.max(18, Math.min(180, Math.floor((width * height / 12000) * Math.min(zoom, 2.5))));
    candidates.sort((a, b) => b.priority - a.priority);
    const occupied = [];
    let labelsDrawn = 0;
    for (const entry of candidates) {
      if (labelsDrawn >= labelBudget && !entry.isSelected && !entry.isHovered) break;
      const label = String(entry.node.label || "Элемент");
      const shortLabel = label.length > 34 ? `${label.slice(0, 32)}…` : label;
      context.font = entry.isSelected ? "600 12px Arial, sans-serif" : "11px Arial, sans-serif";
      const textWidth = context.measureText(shortLabel).width;
      const box = {
        left: entry.x + entry.radius + 5,
        right: entry.x + entry.radius + 9 + textWidth,
        top: entry.y - 8,
        bottom: entry.y + 8,
      };
      const overlaps = occupied.some((other) =>
        box.left < other.right + 5 && box.right + 5 > other.left && box.top < other.bottom + 3 && box.bottom + 3 > other.top
      );
      if (overlaps && !entry.isSelected && !entry.isHovered) continue;
      context.textBaseline = "middle";
      context.fillStyle = typeLabelColor(entry.node.type);
      context.fillText(shortLabel, box.left, entry.y);
      occupied.push(box);
      labelsDrawn++;
    }
  }

  function setData(raw) {
    if (simulation) simulation.stop();
    termColorMap = raw?.meta?.query_term_colors || {};
    renderRelationLegend();
    const rawNodes = Array.isArray(raw?.nodes) ? raw.nodes : [];
    const graphKind = raw?.meta?.kind || "evidence";
    const layoutTargets = {
      trial: { x: -540, y: 0, z: 0, level: 0 },
      paper: { x: 0, y: 0, z: 0, level: 1 },
      author: { x: 540, y: 0, z: 0, level: 2 },
      intervention: { x: -160, y: -430, z: 0, level: 1 },
      condition: { x: -160, y: 430, z: 0, level: 1 },
      outcome: { x: 0, y: 0, z: 380, level: 2 },
      topic: { x: 0, y: 0, z: 0, level: 0 },
      claim: { x: 0, y: 0, z: 0, level: 1 },
    };
    // Оси не должны быть декоративными. Для каждого графа они означают своё,
    // и это же подписано в интерфейсе над графом.
    const yearRange = (() => {
      const years = rawNodes.map((node) => Number(node.year)).filter((year) => Number.isFinite(year) && year > 1900);
      if (!years.length) return null;
      return { min: Math.min(...years), max: Math.max(...years) };
    })();
    function layoutFor(node) {
      if (graphKind === "contradictions") {
        // X — направление: сторонники расходятся влево и вправо от темы.
        const side = node.type === "claim"
          ? (node.direction === "positive" ? 1 : node.direction === "negative" ? -1 : 0)
          : 0;
        return { x: side * 430, y: node.type === "topic" ? 0 : 120, z: node.type === "topic" ? 0 : side * 160 };
      }
      if (graphKind === "citations") {
        const side = node.direction === "positive" ? 1 : node.direction === "negative" ? -1 : 0;
        const year = Number(node.year);
        const y = yearRange && Number.isFinite(year)
          ? ((year - yearRange.min) / Math.max(1, yearRange.max - yearRange.min) - 0.5) * 900
          : 0;
        const level = Number.isFinite(Number(node.level)) ? Number(node.level) : 1;
        return { x: side * 380, y, z: (level - 1.5) * 300 };
      }
      return layoutTargets[node.type] || layoutTargets.paper;
    }
    nodes = rawNodes.map((node) => {
      const target = layoutFor(node);
      return { ...node, ...target, layoutX: target.x, layoutY: target.y, layoutZ: target.z };
    });
    nodeById = new Map(nodes.map((node) => [node.id, node]));
    links = (Array.isArray(raw?.links) ? raw.links : []).map((link) => ({
      ...link,
      source: nodeById.get(typeof link.source === "object" ? link.source.id : link.source),
      target: nodeById.get(typeof link.target === "object" ? link.target.id : link.target),
    })).filter((link) => link.source && link.target);
    adjacencyById = new Map(nodes.map((node) => [node.id, []]));
    for (const link of links) {
      adjacencyById.get(link.source.id)?.push(link.target.id);
      adjacencyById.get(link.target.id)?.push(link.source.id);
    }
    allTypes = [...new Set(nodes.map((node) => node.type))];
    allTerms = Object.keys(raw?.meta?.query_term_colors || {});
    activeTypes = new Set(allTypes);
    activeTerms = new Set(allTerms);
    showUnmatchedTrials = Boolean(raw?.meta?.show_unmatched_default);
    focusNodeId = null;
    searchQuery = "";
    const searchInput = document.getElementById("node-search");
    if (searchInput) searchInput.value = "";
    renderFilterControls(raw?.meta?.query_term_colors || {});
    visibleNodes = nodes;
    visibleLinks = links;
    selectedNode = null;
    hoverNode = null;
    renderDetails(null);
    renderNodeCard(null);
    linkForce = forceLink(links).id((node) => node.id).distance((link) => {
      if (link.type === "trial_publication") return 320;
      if (["authored_by", "author_name_unmatched"].includes(link.type)) return 285;
      if (["registered_intervention", "registered_condition", "reported_outcome"].includes(link.type)) return 315;
      if (link.type === "contradicts") return 300;
      if (link.type === "topic_claim") return 260;
      if (link.type === "agrees") return 340;
      if (link.type === "shared_reference") return 220;
      return 245;
    }).strength(0.24);
    const chargeForce = forceManyBody()
      .strength(() => visibleNodes.length > 5000 ? -300 : visibleNodes.length > 1000 ? -430 : visibleNodes.length > 250 ? -620 : -760)
      .theta(0.82)
      .distanceMax(2200);
    simulation = forceSimulation(nodes, 3)
      .force("link", linkForce)
      .force("charge", chargeForce)
      .force("center", forceCenter(0, 0, 0))
      .force("type-level-x", forceX((node) => node.layoutX).strength(graphKind === "evidence" ? 0.075 : 0.16))
      .force("branch-y", forceY((node) => node.layoutY).strength(graphKind === "evidence" ? 0.065 : 0.16))
      .force("depth-z", forceZ((node) => node.layoutZ).strength(graphKind === "evidence" ? 0.045 : 0.12))
      .force("collision", forceCollide((node) => nodeRadius(node) + 34).iterations(nodes.length > 1500 ? 1 : 3))
      .alphaDecay(nodes.length > 5000 ? 0.06 : nodes.length > 1500 ? 0.045 : 0.035)
      .alphaMin(nodes.length > 3000 ? 0.02 : nodes.length > 800 ? 0.008 : 0.001)
      .velocityDecay(0.34)
      .on("tick", scheduleDraw);
    const warmupTicks = Math.max(12, Math.min(60, Math.floor(36000 / Math.max(1, nodes.length))));
    simulation.stop();
    for (let tick = 0; tick < warmupTicks; tick++) simulation.tick();
    simulation.alpha(nodes.length > 3000 ? 0.25 : nodes.length > 1000 ? 0.45 : 0.7).restart();
    refreshVisibleGraph();
    fitGraph();
  }

  function zoomBy(factor) {
    zoom = Math.max(0.035, Math.min(12, zoom * factor));
    scheduleDraw();
  }

  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    zoomBy(event.deltaY < 0 ? 1.16 : 1 / 1.16);
  }, { passive: false });
  canvas.addEventListener("keydown", (event) => {
    const directions = {
      w: [0, 1], s: [0, -1], a: [1, 0], d: [-1, 0],
      arrowup: [0, 1], arrowdown: [0, -1], arrowleft: [1, 0], arrowright: [-1, 0],
    };
    const direction = directions[event.key.toLowerCase()];
    if (!direction) return;
    event.preventDefault();
    const distance = event.shiftKey ? 100 : 52;
    panX += direction[0] * distance;
    panY += direction[1] * distance;
    scheduleDraw();
  });
  canvas.addEventListener("pointerdown", (event) => {
    canvas.focus({ preventScroll: true });
    pointerStart = {
      x: event.clientX,
      y: event.clientY,
      moved: false,
      mode: event.button === 2 || event.shiftKey ? "pan" : "rotate",
      yaw,
      pitch,
      panX,
      panY,
    };
    canvas.style.cursor = "grabbing";
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!pointerStart) {
      const bounds = canvas.getBoundingClientRect();
      const nextHover = findNearest(event.clientX - bounds.left, event.clientY - bounds.top);
      canvas.style.cursor = nextHover ? "pointer" : "grab";
      if (nextHover?.id !== hoverNode?.id) {
        hoverNode = nextHover;
        scheduleDraw();
      }
      return;
    }
    const dx = event.clientX - pointerStart.x;
    const dy = event.clientY - pointerStart.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) pointerStart.moved = true;
    if (!pointerStart.moved) return;
    if (pointerStart.mode === "rotate") {
      yaw = pointerStart.yaw + dx * 0.008;
      pitch = Math.max(-1.45, Math.min(1.45, pointerStart.pitch + dy * 0.008));
    } else {
      panX = pointerStart.panX + dx;
      panY = pointerStart.panY + dy;
    }
    scheduleDraw();
  });
  canvas.addEventListener("pointerup", (event) => {
    if (!pointerStart) return;
    const moved = pointerStart.moved || Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 5;
    const mode = pointerStart.mode;
    pointerStart = null;
    canvas.style.cursor = "grab";
    if (!moved && mode === "rotate" && event.button === 0) {
      const bounds = canvas.getBoundingClientRect();
      const hit = findNearest(event.clientX - bounds.left, event.clientY - bounds.top);
      setSelected(hit);
    }
  });
  canvas.addEventListener("pointercancel", () => {
    pointerStart = null;
    canvas.style.cursor = "grab";
  });
  canvas.addEventListener("pointerleave", () => {
    if (!pointerStart && hoverNode) {
      hoverNode = null;
      scheduleDraw();
    }
  });
  canvas.addEventListener("contextmenu", (event) => event.preventDefault());

  bindControl("zoom-in", () => zoomBy(1.3));
  bindControl("zoom-out", () => zoomBy(1 / 1.3));
  bindControl("filter-reset", () => {
    activeTerms = new Set(allTerms);
    activeTypes = new Set(allTypes);
    showUnmatchedTrials = false;
    focusNodeId = null;
    searchQuery = "";
    const searchInput = document.getElementById("node-search");
    if (searchInput) searchInput.value = "";
    renderFilterControls(termColorMap);
    refreshVisibleGraph({ fit: true });
  });
  const searchInput = document.getElementById("node-search");
  if (searchInput) {
    let searchTimer = null;
    searchInput.addEventListener("input", () => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => {
        searchQuery = searchInput.value || "";
        refreshVisibleGraph({ fit: true });
      }, 180);
    });
  }
  bindControl("node-search-clear", () => {
    searchQuery = "";
    const input = document.getElementById("node-search");
    if (input) input.value = "";
    refreshVisibleGraph({ fit: true });
  });
  bindControl("show-all-graph", () => {
    focusNodeId = null;
    refreshVisibleGraph({ fit: true });
  });
  bindControl("exit-focus", () => {
    focusNodeId = null;
    refreshVisibleGraph({ fit: true });
  });
  bindControl("export-graph", exportFilteredGraph);
  bindControl("reset-view", () => {
    yaw = 0.28;
    pitch = -0.18;
    panX = 0;
    panY = 0;
    fitGraph();
    simulation.alpha(0.35).restart();
  });
  window.addEventListener("evidence-graph-data-updated", () => setData(getData()));
  window.addEventListener("evidence-graph-card-dismiss", () => setSelected(null));
  new ResizeObserver(scheduleDraw).observe(wrapper);
  setData(initialData);
}

createGraph(getData());
