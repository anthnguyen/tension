let placements = [];
let selectedId = null;
let selectedPlacement = null;

const $ = (id) => document.getElementById(id);

function debounce(fn, delay = 180) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  };
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `${response.status} ${response.statusText}`);
  }
  return data;
}

function setStatus(text) {
  $("saveStatus").textContent = text;
}

function vectorTemplate(vector = {}) {
  return `
    <div class="vector-row">
      <label>Angle
        <input class="v-angle" type="number" step="1" min="0" max="359" value="${vector.angle ?? ""}" placeholder="270">
      </label>
      <label>Magnitude
        <input class="v-mag" type="number" step="0.05" min="0" max="1" value="${vector.magnitude ?? 1}">
      </label>
      <label>Cone Half Width
        <input class="v-cone" type="number" step="1" min="0" max="180" value="${vector.cone_half_width ?? 30}">
      </label>
      <label>Difficulty
        <input class="v-difficulty" type="number" step="0.1" min="1" max="4" value="${vector.difficulty ?? 2}">
      </label>
      <button class="remove-vector danger" type="button">x</button>
    </div>
  `;
}

function collectVectors() {
  const rows = Array.from(document.querySelectorAll(".vector-row"));
  return rows
    .map((row) => ({
      angle: Number(row.querySelector(".v-angle").value),
      magnitude: Number(row.querySelector(".v-mag").value),
      cone_half_width: Number(row.querySelector(".v-cone").value),
      difficulty: Number(row.querySelector(".v-difficulty").value),
    }))
    .filter((v) => !Number.isNaN(v.angle));
}

function syncVectorJson() {
  $("vectorJson").value = JSON.stringify(collectVectors(), null, 2);
}

function renderVectors(vectors) {
  const list = $("vectorList");
  list.innerHTML = (vectors || []).map((v) => vectorTemplate(v)).join("");
  list.querySelectorAll("input").forEach((input) => {
    input.addEventListener("input", syncVectorJson);
  });
  list.querySelectorAll(".remove-vector").forEach((button) => {
    button.addEventListener("click", () => {
      button.closest(".vector-row").remove();
      syncVectorJson();
    });
  });
  syncVectorJson();
}

function missingImage(event) {
  event.currentTarget.style.opacity = "0.25";
}

function renderPlacements() {
  const list = $("placementList");
  list.innerHTML = placements
    .map((p) => {
      const active = p.placement_id === selectedId ? " active" : "";
      const done = p.labeled ? '<span class="pill done">labeled</span>' : "";
      return `
        <button class="placement-card${active}" data-id="${p.placement_id}" type="button">
          <img src="${p.thumbnail}" alt="" onerror="missingImage(event)">
          <div>
            <div class="card-title">
              <span>#${p.placement_id}</span>
              <span>
                <span class="pill ${p.set.toLowerCase()}">${p.set}</span>
                ${done}
              </span>
            </div>
            <div class="card-meta">${p.layout} · (${p.x}, ${p.y}) · ${p.default_role || "role n/a"}</div>
            <div class="card-meta">${p.sku || "no SKU"} ${p.shape ? "· " + p.shape : ""}</div>
          </div>
        </button>
      `;
    })
    .join("");
  list.querySelectorAll(".placement-card").forEach((card) => {
    card.addEventListener("click", () => loadPlacement(Number(card.dataset.id)));
  });
}

async function loadMeta() {
  const meta = await api("/api/meta");
  const c = meta.counts;
  $("counts").textContent =
    `${c.labeled}/${c.placements} placements labeled · ${c.skus} SKUs · ${c.thumbnails} thumbnails · ${c.resolved} resolved rows`;
}

async function loadPlacements() {
  const params = new URLSearchParams({
    layout: $("layoutSelect").value,
    set: $("setSelect").value,
    status: $("statusSelect").value,
    side: $("sideSelect").value,
    q: $("searchInput").value,
    limit: "180",
  });
  placements = await api(`/api/placements?${params.toString()}`);
  renderPlacements();
}

function renderMeta(p) {
  $("holdMeta").innerHTML = [
    ["Placement", `#${p.placement_id}`],
    ["Layout", p.layout],
    ["Material", p.set],
    ["Coordinate", `(${p.x}, ${p.y})`],
    ["Hole", `${p.hole_id} · ${p.hole_name}`],
    ["Default Role", p.default_role || "n/a"],
    ["Mirror Twin Hole", p.mirrored_hole_id || "n/a"],
    ["DB Material", p.material_from_db],
  ]
    .map(
      ([label, value]) => `
        <div class="meta-item">
          <div class="meta-label">${label}</div>
          <div class="meta-value">${value}</div>
        </div>
      `
    )
    .join("");
}

async function loadPlacement(id) {
  selectedId = id;
  selectedPlacement = await api(`/api/placements/${id}`);
  $("emptyState").classList.add("hidden");
  $("labelForm").classList.remove("hidden");
  $("holdImage").src = selectedPlacement.thumbnail;
  renderMeta(selectedPlacement);

  const label = selectedPlacement.label || {};
  const sku = selectedPlacement.sku || {};
  $("skuInput").value = label.sku || "";
  $("shapeInput").value = sku.shape || "";
  $("materialInput").value = sku.material || selectedPlacement.material_from_db || "";
  $("difficultyBandInput").value = sku.difficulty_band || "";
  $("orientationInput").value = label.orientation_degrees ?? "";
  $("notesInput").value = label.notes || "";
  $("skuNotesInput").value = sku.notes || "";

  let vectors = [];
  try {
    vectors = JSON.parse(sku.pull_vectors_local || "[]");
  } catch {
    vectors = [];
  }
  renderVectors(vectors);
  renderPlacements();
  setStatus("");
}

async function saveCurrent(event) {
  event.preventDefault();
  if (!selectedId) return;
  let vectors;
  try {
    vectors = JSON.parse($("vectorJson").value || "[]");
  } catch (error) {
    setStatus(`Vector JSON error: ${error.message}`);
    return;
  }

  const payload = {
    sku: $("skuInput").value,
    shape: $("shapeInput").value,
    material: $("materialInput").value,
    difficulty_band: $("difficultyBandInput").value,
    orientation_degrees: $("orientationInput").value,
    notes: $("notesInput").value,
    sku_notes: $("skuNotesInput").value,
    pull_vectors_local: vectors,
  };
  try {
    await api(`/api/placements/${selectedId}/label`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setStatus("Saved");
    await loadMeta();
    await loadPlacements();
    await loadPlacement(selectedId);
  } catch (error) {
    setStatus(error.message);
  }
}

async function deleteCurrent() {
  if (!selectedId) return;
  if (!confirm(`Delete label for placement ${selectedId}?`)) return;
  await api(`/api/placements/${selectedId}/label`, { method: "DELETE" });
  setStatus("Deleted");
  await loadMeta();
  await loadPlacements();
  await loadPlacement(selectedId);
}

async function cropThumbnails() {
  $("cropBtn").disabled = true;
  try {
    const result = await api("/api/crop-thumbnails", {
      method: "POST",
      body: JSON.stringify({ force: true }),
    });
    alert(`Created ${result.created}, skipped ${result.skipped}`);
    await loadMeta();
    await loadPlacements();
  } finally {
    $("cropBtn").disabled = false;
  }
}

async function mirrorFill() {
  const result = await api("/api/mirror-fill", { method: "POST", body: "{}" });
  alert(`Mirror-filled ${result.filled} placements`);
  await loadMeta();
  await loadPlacements();
}

async function generateResolved() {
  const result = await api("/api/generate-resolved", { method: "POST", body: "{}" });
  alert(`Generated ${result.resolved} resolved rows`);
  await loadMeta();
}

function wireEvents() {
  ["layoutSelect", "setSelect", "statusSelect", "sideSelect"].forEach((id) => {
    $(id).addEventListener("change", loadPlacements);
  });
  $("searchInput").addEventListener("input", debounce(loadPlacements));
  $("labelForm").addEventListener("submit", saveCurrent);
  $("deleteBtn").addEventListener("click", deleteCurrent);
  $("addVectorBtn").addEventListener("click", () => {
    $("vectorList").insertAdjacentHTML("beforeend", vectorTemplate());
    renderVectors(collectVectors());
  });
  $("cropBtn").addEventListener("click", cropThumbnails);
  $("mirrorBtn").addEventListener("click", mirrorFill);
  $("resolvedBtn").addEventListener("click", generateResolved);
}

window.missingImage = missingImage;

window.addEventListener("DOMContentLoaded", async () => {
  wireEvents();
  await loadMeta();
  await loadPlacements();
});
