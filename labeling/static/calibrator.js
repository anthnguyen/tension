let layer = null;
let customImage = null;
let pendingAutoFit = false;
let customImageSize = null;

const $ = (id) => document.getElementById(id);

function transformState() {
  return {
    tx: Number($("txInput").value || 0),
    ty: Number($("tyInput").value || 0),
    scale_x: Number($("scaleXInput").value || 1),
    scale_y: Number($("scaleYInput").value || 1),
    opacity: Number($("opacityInput").value || 0.45),
    crop_size: Number($("cropSizeInput").value || 180),
  };
}

function setTransform(values) {
  $("txInput").value = values.tx ?? 0;
  $("tyInput").value = values.ty ?? 0;
  $("scaleXInput").value = values.scale_x ?? 1;
  $("scaleYInput").value = values.scale_y ?? 1;
  $("opacityInput").value = values.opacity ?? 0.45;
  $("cropSizeInput").value = values.crop_size ?? 180;
  applyTransform();
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `${response.status} ${response.statusText}`);
  }
  return data;
}

function applyTransform() {
  const t = transformState();
  const overlay = $("overlayImage");
  const reference = $("referenceImage");
  const zoom = Number($("zoomInput").value || 0.75);
  overlay.style.transform = `translate(${t.tx}px, ${t.ty}px) scale(${t.scale_x}, ${t.scale_y})`;
  overlay.style.opacity = String(t.opacity);
  reference.style.display = $("showRefInput").checked ? "block" : "none";
  reference.style.opacity = String(Number($("refOpacityInput").value || 0.75));
  reference.classList.toggle("ref-top", $("refTopInput").checked);
  overlay.style.display = $("showOverlayInput").checked && overlay.getAttribute("src") ? "block" : "none";
  $("dotLayer").style.display = $("showDotsInput").checked ? "block" : "none";
  $("stage").classList.toggle("checker", $("checkerInput").checked);
  $("stage").style.zoom = String(zoom);
}

function renderDots() {
  const dots = $("dotLayer");
  dots.innerHTML = "";
  for (const point of layer.points) {
    const dot = document.createElement("div");
    dot.className = "dot";
    dot.dataset.id = point.placement_id;
    dot.title = `#${point.placement_id} (${point.x}, ${point.y})`;
    dot.style.left = `${point.px}px`;
    dot.style.top = `${point.py}px`;
    dots.appendChild(dot);
  }
}

async function loadLayer() {
  const layoutId = $("layoutSelect").value;
  const setId = $("setSelect").value;
  layer = await api(`/api/layer?layout=${layoutId}&set=${setId}`);
  $("referenceImage").src = layer.reference_url;
  $("referenceLink").href = layer.reference_url;
  $("referenceStatus").textContent = `Reference loading: ${layer.reference_url}`;
  $("referenceStatus").classList.remove("image-error");
  $("referenceImage").width = layer.reference_size.width;
  $("referenceImage").height = layer.reference_size.height;
  $("stage").style.width = `${layer.reference_size.width}px`;
  $("stage").style.height = `${layer.reference_size.height}px`;
  renderDots();
  if (layer.calibration) {
    customImage = layer.calibration.custom_image;
    pendingAutoFit = false;
    $("overlayImage").src = `/custom/${customImage}`;
    $("overlayLink").href = `/custom/${customImage}`;
    $("overlayLink").classList.remove("hidden");
    $("overlayStatus").textContent = `Overlay loading: /custom/${customImage}`;
    $("overlayStatus").classList.remove("image-error");
    setTransform(layer.calibration);
    $("statusText").textContent = `Loaded saved calibration for ${layer.layout} ${layer.set}.`;
  } else {
    customImage = null;
    pendingAutoFit = false;
    $("overlayImage").removeAttribute("src");
    $("overlayLink").classList.add("hidden");
    $("overlayStatus").textContent = "Overlay: no image uploaded yet";
    $("overlayStatus").classList.remove("image-error");
    setTransform({ tx: 0, ty: 0, scale_x: 1, scale_y: 1, opacity: 0.45, crop_size: 180 });
    $("statusText").textContent = `Loaded ${layer.points.length} bright green coordinate dots for ${layer.layout} ${layer.set}. Upload a matching high-quality image next.`;
  }
  applyTransform();
}

function autoFitOverlayImage() {
  const overlay = $("overlayImage");
  const width = customImageSize?.width || overlay.naturalWidth;
  const height = customImageSize?.height || overlay.naturalHeight;
  if (!layer || !width || !height) {
    $("statusText").textContent = "Auto fit is waiting for image dimensions...";
    return;
  }
  const sx = layer.reference_size.width / width;
  const sy = layer.reference_size.height / height;
  setTransform({
    tx: 0,
    ty: 0,
    scale_x: sx,
    scale_y: sy,
    opacity: 0.45,
    crop_size: Math.max(180, Math.round(180 / Math.max(sx, sy))),
  });
  pendingAutoFit = false;
  $("statusText").textContent =
    `Auto-fit applied from ${width}x${height} to ${layer.reference_size.width}x${layer.reference_size.height}. Fine tune X/Y offset and scale until the green dots sit on hold centers.`;
}

async function uploadImage() {
  const file = $("fileInput").files[0];
  if (!file) return;
  const form = new FormData();
  form.append("image", file);
  $("uploadStatus").textContent = "Uploading...";
  const result = await fetch("/api/upload", { method: "POST", body: form }).then((r) => {
    if (!r.ok) throw new Error("upload failed");
    return r.json();
  });
  customImage = result.filename;
  customImageSize = { width: result.width, height: result.height };
  pendingAutoFit = true;
  $("overlayImage").src = result.url;
  $("overlayLink").href = result.url;
  $("overlayLink").classList.remove("hidden");
  $("overlayStatus").textContent = `Overlay loading: ${result.url}`;
  $("overlayStatus").classList.remove("image-error");
  $("uploadStatus").textContent = `Using ${result.filename}`;
  $("statusText").textContent = "Image uploaded. Applying auto-fit...";
  if (customImageSize.width && customImageSize.height) {
    autoFitOverlayImage();
  }
  applyTransform();
}

async function saveCalibration() {
  if (!customImage) {
    alert("Upload a high-quality image first.");
    return;
  }
  const payload = {
    layout_id: Number($("layoutSelect").value),
    set_id: Number($("setSelect").value),
    custom_image: customImage,
    ...transformState(),
  };
  const saved = await api("/api/calibration", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  $("statusText").textContent = `Saved calibration at ${saved.updated_at}.`;
}

async function generateThumbnails() {
  const result = await api("/api/generate-thumbnails", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      layout_id: Number($("layoutSelect").value),
      set_id: Number($("setSelect").value),
    }),
  });
  $("statusText").textContent = `Generated ${result.generated} HQ thumbnails in ${result.output_dir}.`;
}

function wire() {
  ["layoutSelect", "setSelect"].forEach((id) => $(id).addEventListener("change", loadLayer));
  ["txInput", "tyInput", "scaleXInput", "scaleYInput", "opacityInput", "cropSizeInput", "zoomInput", "refOpacityInput"].forEach((id) => {
    $(id).addEventListener("input", applyTransform);
  });
  ["showRefInput", "showOverlayInput", "refTopInput", "showDotsInput", "checkerInput"].forEach((id) => {
    $(id).addEventListener("change", applyTransform);
  });
  document.querySelectorAll(".nudge-grid button").forEach((button) => {
    button.addEventListener("click", () => {
      $("txInput").value = Number($("txInput").value || 0) + Number(button.dataset.dx);
      $("tyInput").value = Number($("tyInput").value || 0) + Number(button.dataset.dy);
      applyTransform();
    });
  });
  $("fileInput").addEventListener("change", uploadImage);
  $("referenceImage").addEventListener("load", () => {
    $("referenceStatus").textContent =
      `Reference loaded: ${$("referenceImage").naturalWidth}x${$("referenceImage").naturalHeight}`;
    $("referenceStatus").classList.remove("image-error");
  });
  $("referenceImage").addEventListener("error", () => {
    $("referenceStatus").textContent = `Reference failed to load: ${$("referenceImage").src}`;
    $("referenceStatus").classList.add("image-error");
  });
  $("overlayImage").addEventListener("load", () => {
    $("overlayStatus").textContent =
      `Overlay loaded: ${$("overlayImage").naturalWidth}x${$("overlayImage").naturalHeight}`;
    $("overlayStatus").classList.remove("image-error");
    autoFitOverlayImage();
    applyTransform();
  });
  $("overlayImage").addEventListener("error", () => {
    $("overlayStatus").textContent = `Overlay failed to load: ${$("overlayImage").src}`;
    $("overlayStatus").classList.add("image-error");
  });
  $("autoFitBtn").addEventListener("click", autoFitOverlayImage);
  $("saveBtn").addEventListener("click", saveCalibration);
  $("generateBtn").addEventListener("click", generateThumbnails);
}

window.addEventListener("DOMContentLoaded", async () => {
  wire();
  await loadLayer();
});
