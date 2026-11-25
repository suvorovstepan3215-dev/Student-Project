import { Streamlit } from "streamlit-component-lib";
import "./evidence-graph.js";

function encodeGraphData(data) {
  const bytes = new TextEncoder().encode(JSON.stringify(data));
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
  }
  return btoa(binary);
}

Streamlit.events.addEventListener(Streamlit.RENDER_EVENT, (event) => {
  const args = event.detail.args || {};
  const host = document.getElementById("graph-host");
  const dataElement = document.getElementById("evidence-graph-data");
  const renderKey = String(args.render_key || "");
  if (host.dataset.renderKey !== renderKey) {
    dataElement.textContent = encodeGraphData(args.graph_data || { nodes: [], links: [] });
    host.dataset.renderKey = renderKey;
    window.dispatchEvent(new CustomEvent("evidence-graph-data-updated"));
  }
  Streamlit.setFrameHeight(Math.max(690, Math.min(920, Number(args.height) || 760)));
});

window.addEventListener("evidence-graph-node-selected", (event) => {
  Streamlit.setComponentValue({ node_id: event.detail.nodeId, kind: "node" });
});
window.addEventListener("evidence-graph-background-selected", () => {
  Streamlit.setComponentValue({ node_id: null, kind: "background" });
});

Streamlit.setComponentReady();
Streamlit.setFrameHeight(760);
