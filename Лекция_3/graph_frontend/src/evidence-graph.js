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

function readResize() {
  const root = document.getElementById("graph-wrap");
  return Math.max(320, root.clientWidth || 640);
}

const data = getData();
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
      new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.02, emissive: "#000000" })
    );
    node.__evidenceMesh = mesh;
    return mesh;
  })
  .linkColor((link) => SAFE_COLORS.has(link.color) ? link.color : COLORS.authorship)
  .linkWidth((link) => link.type === "cites" ? 0.8 : 0.55)
  .linkOpacity(0.72)
  .linkLabel((link) => escapeHtml(RELATION_LABELS[link.type] || "Связь"))
  .linkDirectionalArrowLength((link) => ["trial_publication", "cites"].includes(link.type) ? 2.6 : 0)
  .linkDirectionalArrowRelPos(1)
  .linkDirectionalArrowColor((link) => SAFE_COLORS.has(link.color) ? link.color : COLORS.authorship)
  .warmupTicks(35)
  .cooldownTicks(110);

let selectedNode = null;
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

graph.onNodeClick((node) => {
  if (selectedNode?.__evidenceMesh?.material?.emissive) {
    selectedNode.__evidenceMesh.material.emissive.set("#000000");
  }
  selectedNode = node;
  if (node.__evidenceMesh?.material?.emissive) {
    node.__evidenceMesh.material.emissive.set("#A8BDAF");
  }
  renderDetails(node);
  focusNode(node);
  window.dispatchEvent(new CustomEvent("evidence-graph-node-selected", { detail: { nodeId: node.id } }));
});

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

graph.onBackgroundClick(() => {
  renderDetails(null);
  window.dispatchEvent(new CustomEvent("evidence-graph-background-selected"));
});

window.addEventListener("evidence-graph-data-updated", () => {
  selectedNode = null;
  renderDetails(null);
  graph.graphData(getData());
  window.setTimeout(() => graph.zoomToFit(650, 70), 250);
});

document.getElementById("zoom-in").addEventListener("click", () => graph.zoom(graph.zoom() * 1.2, 450));
document.getElementById("zoom-out").addEventListener("click", () => graph.zoom(graph.zoom() / 1.2, 450));
document.getElementById("reset-view").addEventListener("click", () => graph.zoomToFit(650, 60));

const resizeObserver = new ResizeObserver(() => graph.width(readResize()));
resizeObserver.observe(document.getElementById("graph-wrap"));
window.setTimeout(() => graph.zoomToFit(700, 70), 450);
