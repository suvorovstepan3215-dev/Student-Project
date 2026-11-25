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
};
const HEX_COLOR = /^#[0-9a-f]{6}$/i;
const TYPE_LABELS = {
  trial: "Клиническое исследование",
  paper: "Публикация",
  author: "Автор",
  intervention: "Вмешательство / препарат",
  condition: "Изучаемое состояние",
};
const RELATION_LABELS = {
  trial_publication: "Связь по номеру NCT",
  authored_by: "Авторство по OpenAlex",
  author_name_unmatched: "Имя автора, личность не подтверждена",
  registered_intervention: "Вмешательство из ClinicalTrials.gov",
  registered_condition: "Состояние из ClinicalTrials.gov",
  cites: "Цитирование по OpenAlex",
};

function colorForNode(node) {
  return Object.values(NODE_COLORS).includes(node.color) ? node.color : NODE_COLORS.paper;
}

function colorForLink(link) {
  return HEX_COLOR.test(String(link.color || "")) ? link.color : "#747D79";
}

function strengthWidth(link) {
  const strength = Number(link.strength) || 0.5;
  return strength >= 0.9 ? 5 : strength >= 0.75 ? 3.2 : 1.8;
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

function renderDetails(node) {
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

function renderNodeCard(node, onDismiss) {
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

function renderTermLegend(termColors) {
  const legend = document.getElementById("term-legend");
  legend.replaceChildren();
  const entries = Object.entries(termColors || {});
  if (!entries.length) {
    legend.hidden = true;
    return;
  }
  const title = document.createElement("span");
  title.className = "edge-legend-title";
  title.textContent = "Цвет ребра · поисковый термин";
  legend.appendChild(title);
  for (const [term, color] of entries) {
    if (!HEX_COLOR.test(String(color))) continue;
    const item = document.createElement("span");
    item.className = "edge-item";
    const line = document.createElement("span");
    line.className = "edge-line";
    line.style.setProperty("--c", color);
    const label = document.createElement("span");
    label.textContent = term;
    item.append(line, label);
    legend.appendChild(item);
  }
  const neutral = document.createElement("span");
  neutral.className = "edge-item";
  const neutralLine = document.createElement("span");
  neutralLine.className = "edge-line";
  neutralLine.style.setProperty("--c", "#747D79");
  const neutralLabel = document.createElement("span");
  neutralLabel.textContent = "Совпадение темы не определено";
  neutral.append(neutralLine, neutralLabel);
  legend.appendChild(neutral);
  legend.hidden = legend.childElementCount <= 1;
}

function nodeRadius(node) {
  if (node.type === "paper") return 13 + Math.min(6, Math.log1p(Number(node.citation_count) || 0) * 1.25);
  if (node.type === "trial") return 8.5;
  if (node.type === "author") return 5.5;
  return 7;
}

function typeLabelColor(type) {
  return {
    trial: "#00484F",
    paper: "#703100",
    author: "#2F2670",
    intervention: "#6A1B40",
    condition: "#315300",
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
  canvas.setAttribute("aria-label", "Интерактивный 3D-граф. Перетаскивайте для вращения, нажмите на вершину для сведений.");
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
  let allTypes = [];
  let allTerms = [];
  let termColorMap = {};
  let activeTypes = new Set();
  let activeTerms = new Set();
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
    zoom = Math.max(0.04, Math.min(8, Math.min(width, height) * 0.36 / Math.max(80, extent)));
    cameraDistance = Math.max(700, extent * 3.2);
    panX = 0;
    panY = 0;
    scheduleDraw();
  }

  function updateVisibleCount() {
    const counter = document.getElementById("visible-count");
    counter.textContent = `Показано ${visibleNodes.length} из ${nodes.length} вершин · ${visibleLinks.length} из ${links.length} связей`;
  }

  function renderFilterControls(termColors) {
    const termGroup = document.getElementById("term-filter-group");
    const termContainer = document.getElementById("term-filters");
    const typeContainer = document.getElementById("type-filters");
    termContainer.replaceChildren();
    typeContainer.replaceChildren();
    termGroup.hidden = !allTerms.length;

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

  function refreshVisibleGraph({ fit = false } = {}) {
    const filteringTerms = allTerms.length > 0 && activeTerms.size < allTerms.length;
    const allowedByTerm = new Set();
    if (filteringTerms) {
      for (const node of nodes) {
        if ((node.query_terms || []).some((term) => activeTerms.has(term))) allowedByTerm.add(node.id);
      }
      for (const link of links) {
        if ((link.query_terms || []).some((term) => activeTerms.has(term))) {
          allowedByTerm.add(link.source.id);
          allowedByTerm.add(link.target.id);
        }
      }
    }
    visibleNodes = nodes.filter((node) =>
      activeTypes.has(node.type) && (!filteringTerms || allowedByTerm.has(node.id))
    );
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
      && (!filteringTerms || (link.query_terms || []).some((term) => activeTerms.has(term)))
    );
    if (simulation && linkForce) {
      simulation.stop();
      linkForce.links(visibleLinks);
      simulation.nodes(visibleNodes);
      if (visibleNodes.length) simulation.alpha(0.85).restart();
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
    const lines = [
      "ГРАФ НАУЧНЫХ СВЯЗЕЙ — ВЫГРУЗКА ДЛЯ АНАЛИЗА",
      `Создано: ${new Date().toISOString()}`,
      `Вершины: ${visibleNodes.length} из ${nodes.length}`,
      `Связи: ${visibleLinks.length} из ${links.length}`,
      `Активные поисковые термины: ${terms}`,
      `Активные типы вершин: ${typeNames}`,
      "",
      "ПРИМЕЧАНИЕ: совпадение поискового термина определялось по тексту записи; цвет ребра — метка происхождения поисковой выборки, а не оценка качества или эффективности.",
      "",
      "ВЕРШИНЫ",
    ];
    for (const node of visibleNodes) {
      lines.push(`\n[${TYPE_LABELS[node.type] || node.type}] ${node.label || "Без названия"}`);
      lines.push(`ID: ${node.id}`);
      if (node.query_terms?.length) lines.push(`Термины: ${node.query_terms.join("; ")}`);
      for (const detail of node.details || []) {
        if (detail?.value) lines.push(`${detail.label}: ${detail.value}`);
      }
      if (node.url) lines.push(`Источник: ${node.url}`);
      if (node.summary) lines.push(`Описание: ${node.summary}`);
    }
    lines.push("\nСВЯЗИ");
    for (const link of visibleLinks) {
      lines.push(
        `${link.source.label || link.source.id} -> ${link.target.label || link.target.id} | ${RELATION_LABELS[link.type] || link.type} | сила ${Math.round((Number(link.strength) || 0) * 100)}% | термин: ${(link.query_terms || []).join(", ") || "не определён"}`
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
    renderDetails(node);
    renderNodeCard(node, () => setSelected(null));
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
    for (const link of visibleLinks) {
      const source = projected.get(link.source.id);
      const target = projected.get(link.target.id);
      if (!source || !target || (!visibleIds.has(source.node.id) && !visibleIds.has(target.node.id))) continue;
      const color = colorForLink(link);
      context.beginPath();
      context.moveTo(source.x, source.y);
      context.lineTo(target.x, target.y);
      context.strokeStyle = color;
      context.globalAlpha = Math.max(0.35, Math.min(0.9, 0.72 + (source.perspective + target.perspective - 2) * 0.16));
      context.lineWidth = strengthWidth(link) * Math.min(source.perspective, target.perspective);
      context.stroke();
      context.globalAlpha = 1;
      if (["trial_publication", "cites"].includes(link.type)) drawArrow(source, target, color);
    }

    const orderedNodes = visible.sort((a, b) => a.depth - b.depth);
    screenNodes = [];
    const candidates = [];
    for (const entry of orderedNodes) {
      const { node, x, y, perspective } = entry;
      const radius = Math.max(4.5, Math.min(22, nodeRadius(node) * zoom * perspective));
      screenNodes.push({ node, x, y, hitRadius: Math.max(18, radius + 7) });
      drawNodeShape(context, node, x, y, radius);
      context.fillStyle = colorForNode(node);
      context.fill();
      context.strokeStyle = selectedNode?.id === node.id ? "#A4773D" : "#26383A";
      context.lineWidth = selectedNode?.id === node.id ? 3.2 : 2;
      context.stroke();
      if (selectedNode?.id === node.id) positionNodeCard(x, y);

      const isSelected = selectedNode?.id === node.id;
      const isHovered = hoverNode?.id === node.id;
      if (visibleNodes.length <= 45 || zoom >= 0.42 || isSelected || isHovered) {
        const centerDistance = Math.hypot(x - (width / 2 + panX), y - (height / 2 + panY));
        const typePriority = node.type === "paper" ? 80 : node.type === "trial" ? 65 : 35;
        const priority = (isSelected ? 100000 : 0) + (isHovered ? 50000 : 0) + typePriority - centerDistance * 0.08;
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
    renderTermLegend(termColorMap);
    const rawNodes = Array.isArray(raw?.nodes) ? raw.nodes : [];
    const layoutTargets = {
      trial: { x: -420, y: 0, z: 0, level: 0 },
      paper: { x: 0, y: 0, z: 0, level: 1 },
      author: { x: 420, y: 0, z: 0, level: 2 },
      intervention: { x: -130, y: -340, z: 0, level: 1 },
      condition: { x: -130, y: 340, z: 0, level: 1 },
    };
    nodes = rawNodes.map((node) => {
      const target = layoutTargets[node.type] || layoutTargets.paper;
      return { ...node, ...target, layoutX: target.x, layoutY: target.y, layoutZ: target.z };
    });
    nodeById = new Map(nodes.map((node) => [node.id, node]));
    links = (Array.isArray(raw?.links) ? raw.links : []).map((link) => ({
      ...link,
      source: nodeById.get(typeof link.source === "object" ? link.source.id : link.source),
      target: nodeById.get(typeof link.target === "object" ? link.target.id : link.target),
    })).filter((link) => link.source && link.target);
    allTypes = [...new Set(nodes.map((node) => node.type))];
    allTerms = Object.keys(raw?.meta?.query_term_colors || {});
    activeTypes = new Set(allTypes);
    activeTerms = new Set(allTerms);
    renderFilterControls(raw?.meta?.query_term_colors || {});
    visibleNodes = nodes;
    visibleLinks = links;
    selectedNode = null;
    hoverNode = null;
    renderDetails(null);
    renderNodeCard(null);
    linkForce = forceLink(links).id((node) => node.id).distance((link) => {
      if (link.type === "trial_publication") return 250;
      if (["authored_by", "author_name_unmatched"].includes(link.type)) return 220;
      if (["registered_intervention", "registered_condition"].includes(link.type)) return 245;
      return 190;
    }).strength(0.24);
    const chargeForce = forceManyBody()
      .strength(() => visibleNodes.length > 5000 ? -180 : visibleNodes.length > 1000 ? -260 : visibleNodes.length > 250 ? -360 : -500)
      .theta(0.85)
      .distanceMax(1600);
    simulation = forceSimulation(nodes, 3)
      .force("link", linkForce)
      .force("charge", chargeForce)
      .force("center", forceCenter(0, 0, 0))
      .force("type-level-x", forceX((node) => node.layoutX).strength(0.075))
      .force("branch-y", forceY((node) => node.layoutY).strength(0.065))
      .force("depth-z", forceZ((node) => node.layoutZ).strength(0.045))
      .force("collision", forceCollide((node) => nodeRadius(node) + 22).iterations(2))
      .alphaDecay(nodes.length > 5000 ? 0.055 : 0.035)
      .velocityDecay(0.32)
      .on("tick", scheduleDraw);
    const warmupTicks = Math.max(12, Math.min(60, Math.floor(36000 / Math.max(1, nodes.length))));
    simulation.stop();
    for (let tick = 0; tick < warmupTicks; tick++) simulation.tick();
    simulation.alpha(0.7).restart();
    updateVisibleCount();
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
  canvas.addEventListener("pointerdown", (event) => {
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
    renderFilterControls(termColorMap);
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
