import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
} from "d3-force-3d";

const NODE_COLORS = {
  trial: "#2F6D63",
  paper: "#BA7544",
  author: "#6674A8",
  intervention: "#9C6C9A",
  condition: "#72935C",
};
const LINK_COLORS = new Set(["#266A57", "#C28A2F", "#B85D52"]);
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
  return LINK_COLORS.has(link.color) ? link.color : "#65716C";
}

function strengthWidth(link) {
  const strength = Number(link.strength) || 0.5;
  return strength >= 0.9 ? 3.6 : strength >= 0.75 ? 2.5 : 1.2;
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

function nodeRadius(node) {
  return 4 + 1.8 * Math.sqrt(Math.max(1, Number(node.value) || 1));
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
  let nodeById = new Map();
  let simulation = null;
  let selectedNode = null;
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
    if (!nodes.length) return;
    let extent = 1;
    for (const node of nodes) {
      extent = Math.max(extent, Math.hypot(node.x || 0, node.y || 0, node.z || 0));
    }
    const { width, height } = size();
    zoom = Math.max(0.04, Math.min(8, Math.min(width, height) * 0.36 / Math.max(80, extent)));
    cameraDistance = Math.max(700, extent * 3.2);
    panX = 0;
    panY = 0;
    scheduleDraw();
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

    const projected = new Map(nodes.map((node) => [node.id, { node, ...project(node, width, height) }]));
    const orderedLinks = links.map((link) => ({
      link,
      source: projected.get(link.source.id),
      target: projected.get(link.target.id),
    })).filter((entry) => entry.source && entry.target);

    for (const { link, source, target } of orderedLinks) {
      const color = colorForLink(link);
      context.beginPath();
      context.moveTo(source.x, source.y);
      context.lineTo(target.x, target.y);
      context.strokeStyle = color;
      context.globalAlpha = Math.max(0.42, Math.min(0.92, 0.74 + (source.perspective + target.perspective - 2) * 0.16));
      context.lineWidth = strengthWidth(link) * Math.min(source.perspective, target.perspective);
      context.stroke();
      context.globalAlpha = 1;
      if (["trial_publication", "cites"].includes(link.type)) drawArrow(source, target, color);
    }

    const orderedNodes = [...projected.values()].sort((a, b) => a.depth - b.depth);
    screenNodes = [];
    const showAllLabels = nodes.length <= 80 || zoom >= 0.8;
    for (const entry of orderedNodes) {
      const { node, x, y, perspective } = entry;
      const radius = Math.max(3.8, Math.min(12, nodeRadius(node) * zoom * perspective));
      screenNodes.push({ node, x, y, hitRadius: Math.max(18, radius + 7) });
      drawNodeShape(context, node, x, y, radius);
      context.fillStyle = colorForNode(node);
      context.fill();
      context.lineJoin = "round";
      context.strokeStyle = "#FFFFFF";
      context.lineWidth = selectedNode?.id === node.id ? 5 : 3.6;
      context.stroke();
      context.strokeStyle = selectedNode?.id === node.id ? "#A4773D" : "#293A3D";
      context.lineWidth = selectedNode?.id === node.id ? 3.2 : 1.8;
      context.stroke();
      if (showAllLabels || (node.type === "trial" && zoom >= 0.45) || selectedNode?.id === node.id) {
        const label = String(node.label || "Элемент");
        const shortLabel = label.length > 30 ? `${label.slice(0, 28)}…` : label;
        context.font = selectedNode?.id === node.id ? "600 12px Arial, sans-serif" : "11px Arial, sans-serif";
        context.textBaseline = "middle";
        context.lineJoin = "round";
        context.strokeStyle = "#F7F8F6";
        context.lineWidth = 3.5;
        context.strokeText(shortLabel, x + radius + 4, y);
        context.fillStyle = "#35433E";
        context.fillText(shortLabel, x + radius + 4, y);
      }
      if (selectedNode?.id === node.id) positionNodeCard(x, y);
    }
  }

  function setData(raw) {
    if (simulation) simulation.stop();
    const rawNodes = Array.isArray(raw?.nodes) ? raw.nodes : [];
    nodes = rawNodes.map((node) => ({ ...node }));
    nodeById = new Map(nodes.map((node) => [node.id, node]));
    links = (Array.isArray(raw?.links) ? raw.links : []).map((link) => ({
      ...link,
      source: nodeById.get(typeof link.source === "object" ? link.source.id : link.source),
      target: nodeById.get(typeof link.target === "object" ? link.target.id : link.target),
    })).filter((link) => link.source && link.target);
    selectedNode = null;
    renderDetails(null);
    renderNodeCard(null);
    simulation = forceSimulation(nodes, 3)
      .force("link", forceLink(links).id((node) => node.id).distance((link) => link.type === "trial_publication" ? 95 : 72).strength(0.22))
      .force("charge", forceManyBody().strength(-95).theta(0.9).distanceMax(650))
      .force("center", forceCenter(0, 0, 0))
      .force("collision", forceCollide((node) => nodeRadius(node) + 6).iterations(1))
      .alphaDecay(nodes.length > 5000 ? 0.055 : 0.035)
      .velocityDecay(0.32)
      .on("tick", scheduleDraw);
    const warmupTicks = Math.max(12, Math.min(60, Math.floor(36000 / Math.max(1, nodes.length))));
    simulation.stop();
    for (let tick = 0; tick < warmupTicks; tick++) simulation.tick();
    simulation.alpha(0.7).restart();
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
      canvas.style.cursor = findNearest(event.clientX - bounds.left, event.clientY - bounds.top) ? "pointer" : "grab";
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
  canvas.addEventListener("contextmenu", (event) => event.preventDefault());

  bindControl("zoom-in", () => zoomBy(1.3));
  bindControl("zoom-out", () => zoomBy(1 / 1.3));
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
