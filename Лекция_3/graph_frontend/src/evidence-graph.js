import ForceGraph3D from "3d-force-graph";
import * as THREE from "three";

const COLORS = {
  trial: "#2F6D63",
  paper: "#BA7544",
  author: "#6674A8",
  intervention: "#9C6C9A",
  condition: "#72935C",
  cites: "#B78950",
  registry: "#7DA39B",
  authorship: "#8D9AA1",
  author_name_unmatched: "#A8B1B5",
  mention: "#A18CA5",
  registered_condition: "#A1B38D",
};
const TYPE_LABELS = {
  trial: "Клиническое исследование",
  paper: "Публикация",
  author: "Автор",
  intervention: "Вмешательство / препарат",
  condition: "Изучаемое состояние",
};
const RELATION_LABELS = {
  trial_publication: "NCT-связь в PubMed",
  authored_by: "Авторство по OpenAlex",
  author_name_unmatched: "Имя автора из PubMed · личность не сопоставлена",
  registered_intervention: "Вмешательство указано в реестре",
  registered_condition: "Состояние указано в реестре",
  cites: "Цитирование по OpenAlex",
};
const SAFE_COLORS = new Set(Object.values(COLORS));
const SAFE_LINK_COLORS = new Set(["#266A57", "#C28A2F", "#B85D52", "#8D9AA1", "#A8B1B5", "#B78950"]);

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
    empty.textContent = "Выберите вершину, чтобы открыть сводку и первоисточник.";
    panel.appendChild(empty);
    return;
  }

  const badge = document.createElement("div");
  badge.className = "node-badge";
  badge.style.setProperty("--node-color", SAFE_COLORS.has(node.color) ? node.color : COLORS.paper);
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

function renderNodeCard(node) {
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
  badge.style.setProperty("--node-color", SAFE_COLORS.has(node.color) ? node.color : COLORS.paper);
  badge.textContent = TYPE_LABELS[node.type] || "Элемент графа";
  const close = document.createElement("button");
  close.className = "node-card-close";
  close.type = "button";
  close.setAttribute("aria-label", "Закрыть карточку");
  close.textContent = "×";
  close.addEventListener("click", () => {
    window.dispatchEvent(new CustomEvent("evidence-graph-card-dismiss"));
    window.dispatchEvent(new CustomEvent("evidence-graph-background-selected"));
  });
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

function readResize() {
  const root = document.getElementById("graph-wrap");
  return Math.max(320, root.clientWidth || 640);
}

function bindControl(id, action) {
  const button = document.getElementById(id);
  if (!button) return;
  button.type = "button";
  button.addEventListener("pointerdown", (event) => event.stopPropagation(), true);
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    action();
  }, true);
}

function drawFallbackGraph(initialData) {
  const container = document.getElementById("graph");
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-label", "Интерактивная схема связей (двумерный режим)");
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none";
  container.replaceChildren(canvas);
  const context = canvas.getContext("2d");
  const wrapper = document.getElementById("graph-wrap");
  const notice = document.createElement("div");
  notice.className = "webgl-note";
  notice.textContent = "В этом браузере недоступен WebGL. Показана интерактивная плоская схема.";
  wrapper.appendChild(notice);

  let data = initialData || { nodes: [], links: [] };
  let scale = 1;
  let panX = 0;
  let panY = 0;
  let selected = null;
  let pointerStart = null;
  let nodePositions = [];

  function layout(width, height) {
    const count = data.nodes.length;
    const radius = Math.max(35, Math.min(width, height) * 0.34);
    const centerX = width / 2;
    const centerY = height / 2;
    nodePositions = data.nodes.map((node, index) => {
      const angle = index * 2.399963229728653;
      const distance = count <= 1 ? 0 : radius * Math.sqrt((index + 1) / count);
      return { node, x: centerX + Math.cos(angle) * distance, y: centerY + Math.sin(angle) * distance };
    });
  }

  function draw() {
    const width = Math.max(320, wrapper.clientWidth || 640);
    const height = Math.max(360, wrapper.clientHeight || 570);
    const ratio = Math.max(1, window.devicePixelRatio || 1);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    context.fillStyle = "#F7F8F6";
    context.fillRect(0, 0, width, height);
    layout(width, height);

    const positions = new Map(nodePositions.map((entry) => [entry.node.id, entry]));
    const point = (endpoint) => positions.get(typeof endpoint === "object" ? endpoint.id : endpoint);
    for (const link of data.links || []) {
      const source = point(link.source);
      const target = point(link.target);
      if (!source || !target) continue;
      context.beginPath();
      context.moveTo(source.x * scale + panX, source.y * scale + panY);
      context.lineTo(target.x * scale + panX, target.y * scale + panY);
      context.strokeStyle = SAFE_LINK_COLORS.has(link.color) ? link.color : COLORS.authorship;
      context.globalAlpha = 0.78;
      const strength = Number(link.strength) || 0.5;
      context.lineWidth = strength >= 0.9 ? 3.6 : strength >= 0.75 ? 2.5 : 1.2;
      context.stroke();
      context.globalAlpha = 1;
    }

    for (const entry of nodePositions) {
      const { node } = entry;
      const x = entry.x * scale + panX;
      const y = entry.y * scale + panY;
      const radius = Math.max(5, Math.min(10, 6 * Math.sqrt(Number(node.value) || 1)));
      context.beginPath();
      if (node.type === "trial") {
        context.moveTo(x, y - radius);
        context.lineTo(x + radius, y);
        context.lineTo(x, y + radius);
        context.lineTo(x - radius, y);
        context.closePath();
      } else if (node.type === "author") {
        context.rect(x - radius, y - radius, radius * 2, radius * 2);
      } else if (node.type === "intervention") {
        context.moveTo(x, y - radius - 1);
        context.lineTo(x + radius, y + radius);
        context.lineTo(x - radius, y + radius);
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
        context.arc(x, y, radius, 0, 2 * Math.PI);
      }
      context.fillStyle = SAFE_COLORS.has(node.color) ? node.color : COLORS.paper;
      context.fill();
      context.strokeStyle = selected?.id === node.id ? "#9A713B" : "#293A3D";
      context.lineWidth = selected?.id === node.id ? 2.5 : 1.35;
      context.stroke();
      context.fillStyle = "#35433E";
      context.font = "11px Arial, sans-serif";
      const label = String(node.label || "Элемент");
      const shortLabel = label.length > 24 ? `${label.slice(0, 22)}…` : label;
      context.lineJoin = "round";
      context.strokeStyle = "#F7F8F6";
      context.lineWidth = 3;
      context.strokeText(shortLabel, x + radius + 4, y + 4);
      context.fillStyle = "#35433E";
      context.fillText(shortLabel, x + radius + 4, y + 4);
      if (selected?.id === node.id) positionNodeCard(x, y);
    }
  }

  function updateData() {
    data = getData();
    selected = null;
    renderNodeCard(null);
    panX = 0;
    panY = 0;
    scale = 1;
    renderDetails(null);
    draw();
  }

  function zoom(factor) {
    scale = Math.max(0.35, Math.min(3.5, scale * factor));
    draw();
  }

  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    zoom(event.deltaY < 0 ? 1.12 : 0.89);
  }, { passive: false });
  canvas.addEventListener("pointerdown", (event) => {
    pointerStart = { x: event.clientX, y: event.clientY, panX, panY, moved: false };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!pointerStart) return;
    const dx = event.clientX - pointerStart.x;
    const dy = event.clientY - pointerStart.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) pointerStart.moved = true;
    if (pointerStart.moved) {
      panX = pointerStart.panX + dx;
      panY = pointerStart.panY + dy;
      draw();
    }
  });
  canvas.addEventListener("pointerup", (event) => {
    if (!pointerStart) return;
    if (!pointerStart.moved) {
      const bounds = canvas.getBoundingClientRect();
      const x = event.clientX - bounds.left;
      const y = event.clientY - bounds.top;
      const hit = [...nodePositions].reverse().find((entry) => {
        const nodeX = entry.x * scale + panX;
        const nodeY = entry.y * scale + panY;
        return Math.hypot(x - nodeX, y - nodeY) < 18;
      });
      if (hit) {
        selected = hit.node;
        renderDetails(hit.node);
        renderNodeCard(hit.node);
        const width = wrapper.clientWidth || 640;
        const height = wrapper.clientHeight || 570;
        panX = width / 2 - hit.x * scale;
        panY = height / 2 - hit.y * scale;
        draw();
        window.dispatchEvent(new CustomEvent("evidence-graph-node-selected", { detail: { nodeId: hit.node.id } }));
      } else {
        selected = null;
        renderDetails(null);
        renderNodeCard(null);
        window.dispatchEvent(new CustomEvent("evidence-graph-background-selected"));
      }
    }
    pointerStart = null;
  });

  bindControl("zoom-in", () => zoom(1.2));
  bindControl("zoom-out", () => zoom(1 / 1.2));
  bindControl("reset-view", () => {
    scale = 1;
    panX = 0;
    panY = 0;
    draw();
  });
  window.addEventListener("evidence-graph-data-updated", updateData);
  window.addEventListener("evidence-graph-card-dismiss", () => {
    selected = null;
    renderDetails(null);
    renderNodeCard(null);
    draw();
  });
  new ResizeObserver(draw).observe(wrapper);
  draw();
}

const probe = document.createElement("canvas");
const webglAvailable = Boolean(probe.getContext("webgl2") || probe.getContext("webgl"));
if (!webglAvailable) {
  drawFallbackGraph(getData());
} else {
let data = getData();
const container = document.getElementById("graph");
const graph = ForceGraph3D()(container)
  .graphData(data)
  .backgroundColor("#F7F8F6")
  .showNavInfo(false)
  .controlType("orbit")
  .nodeLabel((node) => `<strong>${escapeHtml(node.label)}</strong><br>${escapeHtml(TYPE_LABELS[node.type] || "Элемент")}`)
  .nodeVal((node) => Math.max(1.5, Math.min(15, Number(node.value) || 2)))
  .nodeColor((node) => SAFE_COLORS.has(node.color) ? node.color : COLORS.paper)
  .nodeThreeObject((node) => {
    const geometry = {
      trial: new THREE.OctahedronGeometry(5, 0),
      paper: new THREE.SphereGeometry(4.5, 16, 12),
      author: new THREE.BoxGeometry(6, 6, 6),
      intervention: new THREE.ConeGeometry(4.4, 9, 6),
      condition: new THREE.DodecahedronGeometry(4.6, 0),
    }[node.type] || new THREE.SphereGeometry(4.2, 12, 10);
    const color = SAFE_COLORS.has(node.color) ? node.color : COLORS.paper;
    const mesh = new THREE.Mesh(
      geometry,
      new THREE.MeshStandardMaterial({ color, roughness: 0.72, metalness: 0, emissive: "#000000" })
    );
    const outline = new THREE.Mesh(
      geometry,
      new THREE.MeshBasicMaterial({ color: "#293A3D", side: THREE.BackSide })
    );
    outline.scale.setScalar(1.28);
    mesh.add(outline);
    node.__evidenceMesh = mesh;
    node.__evidenceOutline = outline;
    return mesh;
  })
  .linkColor((link) => SAFE_LINK_COLORS.has(link.color) ? link.color : COLORS.authorship)
  .linkWidth((link) => {
    const strength = Number(link.strength) || 0.5;
    return strength >= 0.9 ? 3.8 : strength >= 0.75 ? 2.5 : 1.2;
  })
  .linkOpacity(0.78)
  .linkLabel((link) => `${escapeHtml(RELATION_LABELS[link.type] || "Связь")} · сила: ${Math.round((Number(link.strength) || 0.5) * 100)}%<br>${escapeHtml(link.strength_label || "")}`)
  .linkDirectionalArrowLength((link) => ["trial_publication", "cites"].includes(link.type) ? 2.6 : 0)
  .linkDirectionalArrowRelPos(1)
  .linkDirectionalArrowColor((link) => SAFE_LINK_COLORS.has(link.color) ? link.color : COLORS.authorship)
  .warmupTicks(35)
  .cooldownTicks(110);

let selectedNode = null;
const graphWrap = document.getElementById("graph-wrap");
function setNodeAppearance(node, selected) {
  if (node?.__evidenceMesh?.material?.emissive) {
    node.__evidenceMesh.material.emissive.set(selected ? "#80998C" : "#000000");
  }
  if (node?.__evidenceOutline) {
    node.__evidenceOutline.material.color.set(selected ? "#A4773D" : "#293A3D");
    node.__evidenceOutline.scale.setScalar(selected ? 1.42 : 1.28);
  }
}
function updateNodeCardPosition() {
  if (!selectedNode || document.getElementById("node-card").hidden) return;
  const point = new THREE.Vector3(Number(selectedNode.x) || 0, Number(selectedNode.y) || 0, Number(selectedNode.z) || 0);
  point.project(graph.camera());
  const x = (point.x + 1) * graphWrap.clientWidth / 2;
  const y = (1 - point.y) * graphWrap.clientHeight / 2;
  positionNodeCard(x, y);
}
window.setInterval(updateNodeCardPosition, 60);

function focusNode(node) {
  const point = new THREE.Vector3(Number(node.x) || 0, Number(node.y) || 0, Number(node.z) || 0);
  const camera = graph.camera();
  const direction = camera.position.clone().sub(point);
  if (direction.lengthSq() < 0.01) direction.set(1, 0.5, 1);
  direction.normalize();
  const currentDistance = camera.position.distanceTo(point);
  const nextDistance = Math.max(42, currentDistance * 0.68);
  const destination = point.clone().add(direction.multiplyScalar(nextDistance));
  graph.cameraPosition(
    { x: destination.x, y: destination.y, z: destination.z },
    { x: point.x, y: point.y, z: point.z },
    720
  );
}

function selectGraphNode(node) {
  setNodeAppearance(selectedNode, false);
  selectedNode = node;
  setNodeAppearance(node, true);
  renderDetails(node);
  renderNodeCard(node);
  focusNode(node);
  updateNodeCardPosition();
  window.dispatchEvent(new CustomEvent("evidence-graph-node-selected", { detail: { nodeId: node.id } }));
}

// Pick against projected node positions ourselves instead of relying on
// renderer-specific raycasting of custom meshes (which varies between browsers).
const graphCanvas = container.querySelector("canvas");
let nodePointerStart = null;
graphCanvas.addEventListener("pointerdown", (event) => {
  nodePointerStart = { x: event.clientX, y: event.clientY };
}, true);
graphCanvas.addEventListener("pointerup", (event) => {
  if (!nodePointerStart) return;
  const moved = Math.hypot(event.clientX - nodePointerStart.x, event.clientY - nodePointerStart.y);
  nodePointerStart = null;
  if (moved > 6) return;

  const bounds = graphCanvas.getBoundingClientRect();
  const camera = graph.camera();
  let nearest = null;
  let nearestDistance = 22;
  for (const node of data.nodes) {
    if (![node.x, node.y, node.z].every(Number.isFinite)) continue;
    const projected = new THREE.Vector3(node.x, node.y, node.z).project(camera);
    if (projected.z < -1 || projected.z > 1) continue;
    const x = (projected.x + 1) * bounds.width / 2;
    const y = (1 - projected.y) * bounds.height / 2;
    const distance = Math.hypot(event.clientX - bounds.left - x, event.clientY - bounds.top - y);
    if (distance < nearestDistance) {
      nearest = node;
      nearestDistance = distance;
    }
  }
  if (nearest) selectGraphNode(nearest);
}, true);
graphCanvas.addEventListener("pointercancel", () => { nodePointerStart = null; }, true);

graph.onLinkClick((link) => {
  const panel = document.getElementById("details");
  panel.replaceChildren();
  const title = document.createElement("div");
  title.className = "node-badge";
  title.style.setProperty("--node-color", SAFE_COLORS.has(link.color) ? link.color : COLORS.authorship);
  title.textContent = RELATION_LABELS[link.type] || "Связь";
  panel.appendChild(title);
  const note = document.createElement("p");
  note.className = "summary-text";
  note.textContent = `Связь между «${link.source.label || "элементом"}» и «${link.target.label || "элементом"}».`;
  panel.appendChild(note);
  const source = link.source;
  if (source?.x !== undefined) focusNode(source);
});

window.addEventListener("evidence-graph-card-dismiss", () => {
  setNodeAppearance(selectedNode, false);
  selectedNode = null;
  renderDetails(null);
  renderNodeCard(null);
});

graph.onBackgroundClick(() => {
  setNodeAppearance(selectedNode, false);
  selectedNode = null;
  renderDetails(null);
  renderNodeCard(null);
  window.dispatchEvent(new CustomEvent("evidence-graph-background-selected"));
});

window.addEventListener("evidence-graph-data-updated", () => {
  setNodeAppearance(selectedNode, false);
  selectedNode = null;
  renderNodeCard(null);
  renderDetails(null);
  data = getData();
  graph.graphData(data);
  window.setTimeout(() => graph.zoomToFit(650, 70), 250);
});

bindControl("zoom-in", () => graph.zoom(graph.zoom() * 1.25, 350));
bindControl("zoom-out", () => graph.zoom(graph.zoom() / 1.25, 350));
bindControl("reset-view", () => graph.zoomToFit(650, 60));

const resizeObserver = new ResizeObserver(() => {
  graph.width(readResize()).height(Math.max(360, graphWrap.clientHeight || 570));
});
resizeObserver.observe(graphWrap);
window.setTimeout(() => graph.zoomToFit(700, 70), 450);
}
