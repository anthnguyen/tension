"use strict";

// Stage base dimensions in px (144 board units wide, 152 tall, at 5px/unit)
const STAGE_W = 720;
const STAGE_H = 760;
const UNIT = 5; // px per board unit

// Board coordinate extents (from viewBox "-72 -4 144 152")
const X_MIN = -72;
const Y_MAX = 148; // board y increases upward; pixel y is inverted

const DIFFICULTY_CYCLE = ["easy", "intermediate", "advanced", "hard"];
const DIFFICULTY_COLOR = {
  easy: "#22c55e",
  intermediate: "#3b82f6",
  advanced: "#eab308",
  hard: "#ec4899",
};

const $ = (id) => document.getElementById(id);

// placement_id → {placement_id, x, y, set_id, difficulty}
const state = new Map();

let overlayNaturalW = 0;
let overlayNaturalH = 0;

// ── coordinate helpers ─────────────────────────────────────────────────────

function boardToPx(bx, by) {
  return {
    px: (bx - X_MIN) * UNIT,
    py: (Y_MAX - by) * UNIT,
  };
}

// ── difficulty cycling ─────────────────────────────────────────────────────

function cycleNext(d) {
  const idx = DIFFICULTY_CYCLE.indexOf(d);
  return DIFFICULTY_CYCLE[(idx + 1) % DIFFICULTY_CYCLE.length];
}

// ── dot rendering ──────────────────────────────────────────────────────────

function renderDots() {
  const dotLayer = $("dotLayer");
  dotLayer.innerHTML = "";
  for (const [pid, p] of state) {
    const { px, py } = boardToPx(p.x, p.y);
    const dot = document.createElement("div");
    dot.className = "board-dot";
    dot.dataset.pid = pid;
    dot.dataset.difficulty = p.difficulty;
    dot.style.left = `${px}px`;
    dot.style.top = `${py}px`;
    dot.style.outlineColor = p.set_id === 12
      ? "rgba(255,200,80,0.55)"
      : "rgba(120,180,255,0.55)";
    dot.title = `#${pid} (${p.x},${p.y}) — ${p.difficulty}`;
    dot.addEventListener("click", () => onDotClick(pid));
    dotLayer.appendChild(dot);
  }
  updateStatus();
}

function updateDot(pid) {
  const p = state.get(pid);
  const dot = $("dotLayer").querySelector(`[data-pid="${pid}"]`);
  if (!dot || !p) return;
  dot.dataset.difficulty = p.difficulty;
  dot.title = `#${pid} (${p.x},${p.y}) — ${p.difficulty}`;
}

function onDotClick(pid) {
  const p = state.get(pid);
  if (!p) return;
  p.difficulty = cycleNext(p.difficulty);
  updateDot(pid);
  updateStatus();
  $("saveStatus").textContent = "Unsaved changes";
  $("saveStatus").className = "";
}

function updateStatus() {
  const labeled = [...state.values()].filter(p => p.difficulty !== "easy").length;
  $("boardStatus").textContent = `${state.size} holds — ${labeled} non-easy`;
}

// ── overlay transform ──────────────────────────────────────────────────────

function applyTransform() {
  const tx = Number($("txInput").value || 0);
  const ty = Number($("tyInput").value || 0);
  const scale = Number($("scaleInput").value || 1);
  const opacity = Number($("opacityInput").value || 0.5);
  const zoom = Number($("zoomInput").value || 0.75);
  const showDots = $("showDotsInput").checked;
  const showOverlay = $("showOverlayInput").checked;

  const overlay = $("overlayImage");
  overlay.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
  overlay.style.opacity = String(opacity);
  overlay.style.display = showOverlay && overlay.getAttribute("src") ? "block" : "none";
  $("dotLayer").style.display = showDots ? "block" : "none";

  $("stageSizer").style.width = `${STAGE_W * zoom}px`;
  $("stageSizer").style.height = `${STAGE_H * zoom}px`;
  $("stage").style.setProperty("--stage-zoom", String(zoom));
}

function setOffset(axis, value) {
  const numeric = Number(value || 0);
  if (axis === "x") {
    const slider = $("txSlider");
    keepSliderRange(slider, numeric);
    slider.value = String(numeric);
    $("txInput").value = String(numeric);
  } else {
    const slider = $("tySlider");
    keepSliderRange(slider, numeric);
    slider.value = String(numeric);
    $("tyInput").value = String(numeric);
  }
  applyTransform();
}

function keepSliderRange(slider, value) {
  if (value < Number(slider.min)) slider.min = String(Math.floor(value / 100) * 100);
  if (value > Number(slider.max)) slider.max = String(Math.ceil(value / 100) * 100);
}

function autoFit() {
  if (!overlayNaturalW || !overlayNaturalH) return;
  const scale = Math.min(STAGE_W / overlayNaturalW, STAGE_H / overlayNaturalH);
  $("scaleInput").value = scale.toFixed(4);
  setOffset("x", 0);
  setOffset("y", 0);
  applyTransform();
}

// ── data loading ───────────────────────────────────────────────────────────

async function loadPlacements() {
  const layout = $("layoutSelect").value;
  $("boardStatus").textContent = "Loading…";
  $("dotLayer").innerHTML = "";
  state.clear();

  try {
    const [wood, plastic] = await Promise.all([
      fetch(`/api/placements?layout=${layout}&set=12&limit=500`).then(r => r.json()),
      fetch(`/api/placements?layout=${layout}&set=13&limit=500`).then(r => r.json()),
    ]);
    for (const p of [...wood, ...plastic]) {
      state.set(p.placement_id, {
        placement_id: p.placement_id,
        x: p.x,
        y: p.y,
        set_id: p.set_id,
        difficulty: p.difficulty || "easy",
      });
    }
    renderDots();
    $("saveStatus").textContent = "";
    $("saveStatus").className = "";
  } catch (err) {
    $("boardStatus").textContent = "Failed to load placements.";
    console.error(err);
  }
}

// ── image upload ───────────────────────────────────────────────────────────

function loadImageFile(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = (e) => {
    const overlay = $("overlayImage");
    overlay.src = e.target.result;
    $("uploadStatus").textContent = file.name;
  };
  reader.readAsDataURL(file);
}

// ── save ───────────────────────────────────────────────────────────────────

async function saveAll() {
  $("saveAllBtn").disabled = true;
  $("saveStatus").textContent = "Saving…";
  $("saveStatus").className = "";

  const changes = [...state.values()].map(p => ({
    placement_id: p.placement_id,
    difficulty: p.difficulty,
  }));

  try {
    const resp = await fetch("/api/batch-difficulties", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ changes }),
    });
    const result = await resp.json();
    $("saveStatus").textContent = `Saved ${result.saved} holds`;
    $("saveStatus").className = "saved";
  } catch (err) {
    $("saveStatus").textContent = "Save failed";
    $("saveStatus").className = "error";
    console.error(err);
  } finally {
    $("saveAllBtn").disabled = false;
  }
}

// ── keyboard nudge ─────────────────────────────────────────────────────────

function handleArrowNudge(e) {
  const target = e.target?.tagName?.toLowerCase();
  if (target === "input" || target === "select" || target === "textarea") return;
  const step = e.shiftKey ? 10 : e.altKey ? 0.1 : 1;
  if (e.key === "ArrowLeft")  { e.preventDefault(); setOffset("x", Number($("txInput").value || 0) - step); }
  if (e.key === "ArrowRight") { e.preventDefault(); setOffset("x", Number($("txInput").value || 0) + step); }
  if (e.key === "ArrowUp")    { e.preventDefault(); setOffset("y", Number($("tyInput").value || 0) - step); }
  if (e.key === "ArrowDown")  { e.preventDefault(); setOffset("y", Number($("tyInput").value || 0) + step); }
}

// ── wiring ─────────────────────────────────────────────────────────────────

function wire() {
  $("layoutSelect").addEventListener("change", loadPlacements);
  $("fileInput").addEventListener("change", () => loadImageFile($("fileInput").files[0]));
  $("saveAllBtn").addEventListener("click", saveAll);
  $("autoFitBtn").addEventListener("click", autoFit);

  ["opacityInput", "scaleInput", "zoomInput"].forEach(id => {
    $(id).addEventListener("input", applyTransform);
  });
  ["showDotsInput", "showOverlayInput"].forEach(id => {
    $(id).addEventListener("change", applyTransform);
  });

  $("txSlider").addEventListener("input", () => setOffset("x", $("txSlider").value));
  $("txInput").addEventListener("input",  () => setOffset("x", $("txInput").value));
  $("tySlider").addEventListener("input", () => setOffset("y", $("tySlider").value));
  $("tyInput").addEventListener("input",  () => setOffset("y", $("tyInput").value));

  document.querySelectorAll(".scale-grid button").forEach(btn => {
    btn.addEventListener("click", () => {
      const scale = Number($("scaleInput").value || 1) * Number(btn.dataset.scale);
      $("scaleInput").value = scale.toFixed(4);
      applyTransform();
    });
  });

  document.querySelectorAll(".nudge-grid button").forEach(btn => {
    btn.addEventListener("click", () => {
      setOffset("x", Number($("txInput").value || 0) + Number(btn.dataset.dx));
      setOffset("y", Number($("tyInput").value || 0) + Number(btn.dataset.dy));
    });
  });

  $("overlayImage").addEventListener("load", () => {
    const img = $("overlayImage");
    overlayNaturalW = img.naturalWidth;
    overlayNaturalH = img.naturalHeight;
    autoFit();
    applyTransform();
  });

  document.addEventListener("keydown", handleArrowNudge);

  // drag-and-drop onto stage
  $("stage").addEventListener("dragover", e => e.preventDefault());
  $("stage").addEventListener("drop", e => {
    e.preventDefault();
    const file = e.dataTransfer?.files[0];
    if (file?.type.startsWith("image/")) loadImageFile(file);
  });

  // initialise stage dimensions
  $("stage").style.width = `${STAGE_W}px`;
  $("stage").style.height = `${STAGE_H}px`;
  applyTransform();
}

window.addEventListener("DOMContentLoaded", () => {
  wire();
  loadPlacements();
});
