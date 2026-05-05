let placements = [];
let selectedId = null;
let selectedPlacement = null;
let vectorDragging = false;
let dragIndex = 0;
let isDirty = false;
let isLoadingPlacement = false;
let previousLabelPayload = null;

const VECTOR_CENTER = { x: 50, y: 50 };
const VECTOR_RADIUS = 24;
const HOLD_TYPE_KEYS = {
  c: "crimp",
  s: "sloper",
  p: "pinch",
  j: "jug",
  o: "pocket",
  e: "edge",
  f: "foothold",
};
const DIFFICULTY_KEYS = {
  1: "easy",
  2: "intermediate",
  3: "advanced",
  4: "hard",
};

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

function setStatus(text, state = "") {
  $("saveStatus").textContent = text;
  $("saveStatus").className = state;
}

function isEditableTarget(target) {
  return ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) || target.isContentEditable;
}

function markDirty() {
  if (isLoadingPlacement) return;
  isDirty = true;
  setStatus("Unsaved", "unsaved");
}

function markClean(text = "") {
  isDirty = false;
  setStatus(text);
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
    }))
    .filter((v) => !Number.isNaN(v.angle));
}

function syncVectorJson() {
  $("vectorJson").value = JSON.stringify(collectVectors(), null, 2);
}

function angleFromPoint(x, y) {
  const dx = x - VECTOR_CENTER.x;
  const dy = VECTOR_CENTER.y - y;
  return (Math.atan2(dy, dx) * 180 / Math.PI + 360) % 360;
}

function pointFromAngle(angle, radius = VECTOR_RADIUS) {
  const radians = angle * Math.PI / 180;
  return {
    x: VECTOR_CENTER.x + Math.cos(radians) * radius,
    y: VECTOR_CENTER.y - Math.sin(radians) * radius,
  };
}

function overlayPoint(event) {
  const rect = $("vectorOverlay").getBoundingClientRect();
  return {
    x: ((event.clientX - rect.left) / rect.width) * 100,
    y: ((event.clientY - rect.top) / rect.height) * 100,
  };
}

function ensureFirstVectorRow() {
  if (!document.querySelector(".vector-row")) {
    renderVectors([{ angle: 270, magnitude: 1, cone_half_width: 30 }]);
  }
  return document.querySelector(".vector-row");
}

function makeSvgEl(tag, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
}

function setVectorAngle(index, angle) {
  if (index === 0) ensureFirstVectorRow();
  const rows = document.querySelectorAll(".vector-row");
  const row = rows[index];
  if (!row) return;
  const normalized = ((Math.round(angle) % 360) + 360) % 360;
  row.querySelector(".v-angle").value = normalized;
  syncVectorJson();
  renderVectorOverlay();
  markDirty();
}

function setFirstVectorAngle(angle) {
  setVectorAngle(0, angle);
}

function renderVectorOverlay() {
  const group = $("vectorArrows");
  if (!group) return;
  group.innerHTML = "";

  const vectors = collectVectors();

  if (!vectors.length) {
    const ghost = pointFromAngle(270);
    group.appendChild(makeSvgEl("line", {
      class: "v-line vector-empty",
      x1: VECTOR_CENTER.x, y1: VECTOR_CENTER.y,
      x2: ghost.x, y2: ghost.y,
      "marker-end": "url(#vectorArrow)",
    }));
    group.appendChild(makeSvgEl("circle", {
      class: "v-handle vector-empty", cx: ghost.x, cy: ghost.y, r: 3.4,
    }));
    $("vectorOverlayStatus").textContent = "Drag from the green dot to create the first pull vector.";
    return;
  }

  vectors.forEach((v, i) => {
    const pt = pointFromAngle(v.angle);
    group.appendChild(makeSvgEl("line", {
      class: "v-line", "data-index": i,
      x1: VECTOR_CENTER.x, y1: VECTOR_CENTER.y,
      x2: pt.x, y2: pt.y,
      "marker-end": "url(#vectorArrow)",
    }));
    group.appendChild(makeSvgEl("circle", {
      class: "v-handle", "data-index": i, cx: pt.x, cy: pt.y, r: 3.4,
    }));
  });

  const summary = vectors.map((v, i) => `v${i + 1}:${Math.round(v.angle)}°`).join("  ");
  $("vectorOverlayStatus").textContent = summary;
}

function updateVectorFromPointer(event) {
  event.preventDefault();
  const point = overlayPoint(event);
  setVectorAngle(dragIndex, angleFromPoint(point.x, point.y));
}

function startVectorDrag(event) {
  const handle = event.target.closest(".v-handle");
  dragIndex = handle ? Number(handle.dataset.index || 0) : 0;
  vectorDragging = true;
  $("vectorOverlay").setPointerCapture(event.pointerId);
  updateVectorFromPointer(event);
}

function moveVectorDrag(event) {
  if (!vectorDragging) return;
  updateVectorFromPointer(event);
}

function endVectorDrag(event) {
  vectorDragging = false;
  if ($("vectorOverlay").hasPointerCapture(event.pointerId)) {
    $("vectorOverlay").releasePointerCapture(event.pointerId);
  }
}

function renderVectors(vectors) {
  const list = $("vectorList");
  list.innerHTML = (vectors || []).map((v) => vectorTemplate(v)).join("");
  list.querySelectorAll("input").forEach((input) => {
    input.addEventListener("input", () => {
      syncVectorJson();
      renderVectorOverlay();
      markDirty();
    });
  });
  list.querySelectorAll(".remove-vector").forEach((button) => {
    button.addEventListener("click", () => {
      button.closest(".vector-row").remove();
      syncVectorJson();
      renderVectorOverlay();
      markDirty();
    });
  });
  syncVectorJson();
  renderVectorOverlay();
}

function addDefaultVector(vector = {}) {
  renderVectors([
    ...collectVectors(),
    {
      angle: vector.angle ?? 270,
      magnitude: vector.magnitude ?? 1,
      cone_half_width: vector.cone_half_width ?? 30,
    },
  ]);
  markDirty();
}

function addOppositeVector() {
  const vectors = collectVectors();
  const source = vectors[0] || { angle: 270, magnitude: 1, cone_half_width: 30, difficulty: 2 };
  addDefaultVector({ ...source, angle: (Number(source.angle) + 180) % 360 });
}

function nudgeFirstVector(delta) {
  const row = ensureFirstVectorRow();
  const input = row.querySelector(".v-angle");
  const current = Number(input.value || 270);
  setFirstVectorAngle(current + delta);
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
      const imageSource = p.thumbnail_source === "hq"
        ? '<span class="pill hq">HQ</span>'
        : '<span class="pill boardlib">BoardLib</span>';
      return `
        <button class="placement-card${active}" data-id="${p.placement_id}" type="button">
          <img src="${p.thumbnail}" alt="" data-source="${p.thumbnail_source}" onerror="missingImage(event)">
          <div>
            <div class="card-title">
              <span>#${p.placement_id}</span>
              <span>
                <span class="pill ${p.set.toLowerCase()}">${p.set}</span>
                ${imageSource}
                ${done}
              </span>
            </div>
            <div class="card-meta">${p.layout} · (${p.x}, ${p.y}) · ${p.default_role || "role n/a"}</div>
            <div class="card-meta">${p.hold_type || "unlabeled"} ${p.difficulty ? "· " + p.difficulty : ""}</div>
          </div>
        </button>
      `;
    })
    .join("");
  list.querySelectorAll(".placement-card").forEach((card) => {
    card.addEventListener("click", () => selectPlacement(Number(card.dataset.id)));
  });
}

async function loadMeta() {
  const meta = await api("/api/meta");
  const c = meta.counts;
  $("counts").textContent =
    `${c.labeled}/${c.placements} labeled · ${c.thumbnails} BoardLib thumbnails · ${c.hq_thumbnails} HQ thumbnails · ${c.resolved} resolved rows`;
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
    ["Thumbnail Source", p.thumbnail_source === "hq" ? "HQ calibrated crop" : "BoardLib crop"],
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
  isLoadingPlacement = true;
  selectedId = id;
  try {
    selectedPlacement = await api(`/api/placements/${id}`);
    $("emptyState").classList.add("hidden");
    $("labelForm").classList.remove("hidden");
    $("holdImage").src = selectedPlacement.thumbnail;
    $("holdImage").dataset.source = selectedPlacement.thumbnail_source;
    $("thumbnailStatus").textContent =
      selectedPlacement.thumbnail_source === "hq"
        ? `Using HQ calibrated thumbnail: ${selectedPlacement.thumbnail_path}`
        : `Using BoardLib thumbnail fallback: ${selectedPlacement.thumbnail_path}`;
    renderMeta(selectedPlacement);

    const label = selectedPlacement.label || {};
    $("holdTypeInput").value = label.hold_type || "";
    $("difficultyInput").value = label.difficulty || "";
    $("notesInput").value = label.notes || "";

    let vectors = [];
    try {
      vectors = JSON.parse(label.pull_vectors || "[]");
    } catch {
      vectors = [];
    }
    renderVectors(vectors);
    renderPlacements();
    markClean("");
  } finally {
    isLoadingPlacement = false;
  }
}

function buildPayload() {
  let vectors;
  try {
    vectors = JSON.parse($("vectorJson").value || "[]");
  } catch (error) {
    throw new Error(`Vector JSON error: ${error.message}`);
  }

  return {
    hold_type: $("holdTypeInput").value,
    difficulty: $("difficultyInput").value,
    notes: $("notesInput").value,
    pull_vectors: vectors,
  };
}

async function persistCurrent({ reload = false } = {}) {
  if (!selectedId) return false;
  try {
    const payload = buildPayload();
    await api(`/api/placements/${selectedId}/label`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    previousLabelPayload = payload;
    markClean("Saved");
    await loadMeta();
    await loadPlacements();
    if (reload) {
      await loadPlacement(selectedId);
    }
    return true;
  } catch (error) {
    setStatus(error.message, "error");
    return false;
  }
}

async function saveCurrent(event) {
  event?.preventDefault();
  if (!selectedId) return;
  await persistCurrent({ reload: true });
}

async function selectPlacement(id) {
  if (selectedId === id) return;
  if (selectedId) {
    try {
      previousLabelPayload = buildPayload();
    } catch (error) {
      setStatus(error.message, "error");
      return;
    }
    if (isDirty) {
      const saved = await persistCurrent({ reload: false });
      if (!saved) return;
    }
  }
  await loadPlacement(id);
}

function selectedIndex() {
  return placements.findIndex((p) => p.placement_id === selectedId);
}

async function selectRelative(delta) {
  if (!placements.length) return;
  const current = selectedIndex();
  const nextIndex = current < 0
    ? 0
    : Math.max(0, Math.min(placements.length - 1, current + delta));
  await selectPlacement(placements[nextIndex].placement_id);
}

async function selectNextUnlabeled() {
  if (!placements.length) return;
  const start = Math.max(0, selectedIndex());
  const next = placements
    .slice(start + 1)
    .find((p) => !p.labeled)
    || placements.slice(0, start + 1).find((p) => !p.labeled);
  if (next) {
    await selectPlacement(next.placement_id);
  } else {
    setStatus("No unlabeled placements in current list");
  }
}

function applyPayloadToForm(payload) {
  if (!payload) return;
  $("holdTypeInput").value = payload.hold_type || "";
  $("difficultyInput").value = payload.difficulty || "";
  $("notesInput").value = payload.notes || "";
  renderVectors(payload.pull_vectors || []);
  markDirty();
}

function copyPreviousLabel() {
  if (!previousLabelPayload) {
    setStatus("No previous label to copy");
    return;
  }
  applyPayloadToForm(previousLabelPayload);
  setStatus("Copied previous label", "unsaved");
}

function setHoldType(type) {
  if (!$("labelForm").classList.contains("hidden")) {
    $("holdTypeInput").value = type;
    markDirty();
  }
}

function setDifficultyFromKey(key) {
  if ($("labelForm").classList.contains("hidden")) return;
  $("difficultyInput").value = DIFFICULTY_KEYS[key];
  markDirty();
}

async function deleteCurrent() {
  if (!selectedId) return;
  if (!confirm(`Delete label for placement ${selectedId}?`)) return;
  await api(`/api/placements/${selectedId}/label`, { method: "DELETE" });
  previousLabelPayload = null;
  markClean("Deleted");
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

async function refreshImages() {
  if (selectedId && isDirty) {
    const saved = await persistCurrent({ reload: false });
    if (!saved) return;
  }
  await loadMeta();
  await loadPlacements();
  if (selectedId) {
    await loadPlacement(selectedId);
  }
  setStatus("Images refreshed");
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
  $("labelForm").addEventListener("input", markDirty);
  $("labelForm").addEventListener("change", markDirty);
  $("labelForm").addEventListener("submit", saveCurrent);
  $("deleteBtn").addEventListener("click", deleteCurrent);
  $("addVectorBtn").addEventListener("click", () => addDefaultVector());
  $("prevBtn").addEventListener("click", () => selectRelative(-1));
  $("nextBtn").addEventListener("click", () => selectRelative(1));
  $("nextUnlabeledBtn").addEventListener("click", selectNextUnlabeled);
  $("copyPreviousBtn").addEventListener("click", copyPreviousLabel);
  $("vectorOverlay").addEventListener("pointerdown", startVectorDrag);
  $("vectorOverlay").addEventListener("pointermove", moveVectorDrag);
  $("vectorOverlay").addEventListener("pointerup", endVectorDrag);
  $("vectorOverlay").addEventListener("pointercancel", endVectorDrag);
  $("cropBtn").addEventListener("click", cropThumbnails);
  $("refreshImagesBtn").addEventListener("click", refreshImages);
  $("mirrorBtn").addEventListener("click", mirrorFill);
  $("resolvedBtn").addEventListener("click", generateResolved);
  document.addEventListener("keydown", handleShortcut);
}

async function handleShortcut(event) {
  const key = event.key.toLowerCase();
  if ((event.metaKey || event.ctrlKey) && key === "s") {
    event.preventDefault();
    await saveCurrent(event);
    return;
  }

  if (isEditableTarget(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;

  if (event.key === "ArrowRight") {
    event.preventDefault();
    await selectRelative(1);
    return;
  }
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    await selectRelative(-1);
    return;
  }
  if (key === "u") {
    event.preventDefault();
    await selectNextUnlabeled();
    return;
  }
  if (key === "v") {
    event.preventDefault();
    addDefaultVector();
    return;
  }
  if (key === "x") {
    event.preventDefault();
    addOppositeVector();
    return;
  }
  if (key === "y") {
    event.preventDefault();
    copyPreviousLabel();
    return;
  }
  if (event.key === "[" || event.key === "]") {
    event.preventDefault();
    const step = event.shiftKey ? 15 : 5;
    nudgeFirstVector(event.key === "[" ? -step : step);
    return;
  }
  if (DIFFICULTY_KEYS[key]) {
    event.preventDefault();
    setDifficultyFromKey(key);
    return;
  }
  if (HOLD_TYPE_KEYS[key]) {
    event.preventDefault();
    setHoldType(HOLD_TYPE_KEYS[key]);
  }
}

window.missingImage = missingImage;

window.addEventListener("DOMContentLoaded", async () => {
  wireEvents();
  await loadMeta();
  await loadPlacements();
});
