let layer = null;
let customImage = null;
let pendingAutoFit = false;
let customImageSize = null;
let layerRequestId = 0;
let lockedScaleRatio = 1;
let savedCalibrations = [];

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
  setOffset("x", values.tx ?? 0, false);
  setOffset("y", values.ty ?? 0, false);
  $("scaleXInput").value = values.scale_x ?? 1;
  $("scaleYInput").value = values.scale_y ?? 1;
  updateLockedScaleRatioFromXY();
  syncUniformScaleFromXY();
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

function cacheBust(url) {
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}v=${Date.now()}`;
}

function calibrationLabel(calibration) {
  return `${calibration.layout} / ${calibration.set} - ${calibration.custom_image} - ${calibration.updated_at}`;
}

function currentLayerName() {
  return layer
    ? `${layer.layout} / ${layer.set}`
    : `${$("layoutSelect").selectedOptions[0]?.textContent || "Selected Layout"} / ${$("setSelect").selectedOptions[0]?.textContent || "Selected Material"}`;
}

function updateActionLabels() {
  const name = currentLayerName();
  const count = layer?.points.length;
  $("saveBtn").textContent = `Save ${name} Calibration`;
  $("generateBtn").textContent = count
    ? `Generate ${count} ${name} HQ Thumbnails`
    : `Generate ${name} HQ Thumbnails`;
  $("applyMaterialsBtn").textContent = `Apply Current ${layer?.layout || "Layout"} Transform to Selected Materials`;
}

async function refreshCalibrations() {
  savedCalibrations = await api("/api/calibrations");
  const select = $("savedCalibrationSelect");
  select.innerHTML = "";
  if (!savedCalibrations.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No saved calibrations";
    select.appendChild(option);
    $("calibrationLibraryStatus").textContent = "No saved calibrations yet.";
    return;
  }
  for (const calibration of savedCalibrations) {
    const option = document.createElement("option");
    option.value = calibration.key;
    option.textContent = calibrationLabel(calibration);
    select.appendChild(option);
  }
  $("calibrationLibraryStatus").textContent = `${savedCalibrations.length} saved calibration${savedCalibrations.length === 1 ? "" : "s"} available.`;
}

async function loadSavedCalibration() {
  const key = $("savedCalibrationSelect").value;
  const calibration = savedCalibrations.find((item) => item.key === key);
  if (!calibration) {
    $("calibrationLibraryStatus").textContent = "Choose a saved calibration first.";
    return;
  }
  $("layoutSelect").value = String(calibration.layout_id);
  $("setSelect").value = String(calibration.set_id);
  await loadLayer();
  $("calibrationLibraryStatus").textContent = `Loaded ${calibration.layout} / ${calibration.set}.`;
}

function selectedTargetSetIds() {
  const targets = [];
  if ($("applyWoodInput").checked) targets.push(12);
  if ($("applyPlasticInput").checked) targets.push(13);
  return targets;
}

function sliderForAxis(axis) {
  return axis === "x" ? $("txSlider") : $("tySlider");
}

function inputForAxis(axis) {
  return axis === "x" ? $("txInput") : $("tyInput");
}

function keepSliderRangeIncludes(slider, value) {
  const numeric = Number(value || 0);
  if (numeric < Number(slider.min)) {
    slider.min = String(Math.floor(numeric / 100) * 100);
  }
  if (numeric > Number(slider.max)) {
    slider.max = String(Math.ceil(numeric / 100) * 100);
  }
}

function setOffset(axis, value, shouldApply = true) {
  const numeric = Number(value || 0);
  const slider = sliderForAxis(axis);
  const input = inputForAxis(axis);
  keepSliderRangeIncludes(slider, numeric);
  slider.value = String(numeric);
  input.value = String(numeric);
  if (shouldApply) {
    applyTransform();
  }
}

function formatScale(value) {
  return Number(value).toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
}

function updateLockedScaleRatioFromXY() {
  const scaleX = Number($("scaleXInput").value || 1);
  const scaleY = Number($("scaleYInput").value || 1);
  lockedScaleRatio = scaleX ? scaleY / scaleX : 1;
}

function syncUniformScaleFromXY() {
  const scaleX = Number($("scaleXInput").value || 1);
  $("uniformScaleInput").value = formatScale(scaleX);
}

function setUniformScale(value) {
  const scale = Math.max(0.0001, Number(value || 1));
  $("uniformScaleInput").value = formatScale(scale);
  $("scaleXInput").value = formatScale(scale);
  $("scaleYInput").value = formatScale(scale * lockedScaleRatio);
  applyTransform();
}

function setLockedScaleFromAxis(axis, value) {
  const numeric = Math.max(0.0001, Number(value || 1));
  if (axis === "x") {
    setUniformScale(numeric);
  } else {
    const nextX = lockedScaleRatio ? numeric / lockedScaleRatio : numeric;
    setUniformScale(nextX);
  }
}

function changeScaleBy(factor) {
  const current = Number($("uniformScaleInput").value || $("scaleXInput").value || 1);
  setUniformScale(current * Number(factor));
}

function offsetStep(event) {
  if (event.shiftKey) return 10;
  if (event.altKey) return 0.1;
  return 1;
}

function shouldIgnoreArrowKey(event) {
  const target = event.target;
  if (!target) return false;
  const tagName = target.tagName?.toLowerCase();
  return (
    tagName === "input" ||
    tagName === "select" ||
    tagName === "textarea" ||
    target.isContentEditable
  );
}

function handleArrowNudge(event) {
  if (shouldIgnoreArrowKey(event)) return;
  const step = offsetStep(event);
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    setOffset("x", Number($("txInput").value || 0) - step);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    setOffset("x", Number($("txInput").value || 0) + step);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    setOffset("y", Number($("tyInput").value || 0) - step);
  } else if (event.key === "ArrowDown") {
    event.preventDefault();
    setOffset("y", Number($("tyInput").value || 0) + step);
  }
}

function applyTransform() {
  const t = transformState();
  const overlay = $("overlayImage");
  const reference = $("referenceImage");
  const stage = $("stage");
  const zoom = Number($("zoomInput").value || 0.75);
  overlay.style.transform = `translate(${t.tx}px, ${t.ty}px) scale(${t.scale_x}, ${t.scale_y})`;
  overlay.style.opacity = String(t.opacity);
  reference.style.display = $("showRefInput").checked ? "block" : "none";
  reference.style.opacity = String(Number($("refOpacityInput").value || 0.75));
  reference.classList.toggle("ref-top", $("refTopInput").checked);
  overlay.style.display = $("showOverlayInput").checked && overlay.getAttribute("src") ? "block" : "none";
  $("dotLayer").style.display = $("showDotsInput").checked ? "block" : "none";
  stage.classList.toggle("checker", $("checkerInput").checked);
  stage.style.setProperty("--stage-zoom", String(zoom));
  $("stageSizer").style.width = `${(layer?.reference_size.width || 1080) * zoom}px`;
  $("stageSizer").style.height = `${(layer?.reference_size.height || 1144) * zoom}px`;
  updateScaleRatioStatus();
}

function updateScaleRatioStatus() {
  const scaleX = Number($("scaleXInput").value || 1);
  const scaleY = Number($("scaleYInput").value || 1);
  const ratio = scaleX ? scaleY / scaleX : 1;
  const verticalDelta = (ratio - 1) * 100;
  const status = $("scaleRatioStatus");
  status.textContent =
    `Scale ratio Y/X: ${ratio.toFixed(4)} (${verticalDelta >= 0 ? "+" : ""}${verticalDelta.toFixed(2)}% vertical).`;
  status.classList.toggle("scale-warning", Math.abs(verticalDelta) > 3);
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
  const requestId = ++layerRequestId;
  const layoutId = $("layoutSelect").value;
  const setId = $("setSelect").value;
  const reference = $("referenceImage");
  const overlay = $("overlayImage");
  const previousReferenceUrl = reference.getAttribute("src");
  $("activeLayerStatus").textContent = `Active layer: loading layout ${layoutId}, material ${setId}...`;
  $("statusText").textContent = "Loading selected reference layer...";
  $("dotLayer").innerHTML = "";
  overlay.removeAttribute("src");
  overlay.style.display = "none";
  customImage = null;
  customImageSize = null;
  pendingAutoFit = false;

  const nextLayer = await api(`/api/layer?layout=${layoutId}&set=${setId}`);
  if (requestId !== layerRequestId) return;
  layer = nextLayer;
  const referenceUrl = cacheBust(layer.reference_url);
  if (previousReferenceUrl !== referenceUrl) {
    reference.src = referenceUrl;
  }
  $("referenceLink").href = layer.reference_url;
  $("activeLayerStatus").textContent =
    `Active layer: ${layer.layout} / ${layer.set} (${layer.points.length} holds)`;
  updateActionLabels();
  $("referenceStatus").textContent = `Reference loading: ${layer.reference_url}`;
  $("referenceStatus").classList.remove("image-error");
  reference.width = layer.reference_size.width;
  reference.height = layer.reference_size.height;
  $("stage").style.width = `${layer.reference_size.width}px`;
  $("stage").style.height = `${layer.reference_size.height}px`;
  renderDots();
  if (layer.calibration) {
    customImage = layer.calibration.custom_image;
    pendingAutoFit = false;
    customImageSize = null;
    overlay.src = cacheBust(`/custom/${customImage}`);
    $("overlayLink").href = `/custom/${customImage}`;
    $("overlayLink").classList.remove("hidden");
    $("overlayStatus").textContent = `Overlay loading: /custom/${customImage}`;
    $("overlayStatus").classList.remove("image-error");
    setTransform(layer.calibration);
    $("statusText").textContent = `Loaded saved calibration for ${layer.layout} / ${layer.set} from labeling/calibrations/${layer.layout_id}_${layer.set_id}.json.`;
  } else {
    customImage = null;
    customImageSize = null;
    pendingAutoFit = false;
    overlay.removeAttribute("src");
    overlay.style.display = "none";
    $("overlayLink").classList.add("hidden");
    $("overlayStatus").textContent = "Overlay: no image uploaded yet";
    $("overlayStatus").classList.remove("image-error");
    setTransform({ tx: 0, ty: 0, scale_x: 1, scale_y: 1, opacity: 0.45, crop_size: 180 });
    $("statusText").textContent = `Loaded ${layer.points.length} bright green coordinate dots for ${layer.layout} / ${layer.set}. Upload a matching high-quality image next.`;
  }
  applyTransform();
}

function autoFitOverlayImage({ stretch = false } = {}) {
  const overlay = $("overlayImage");
  const width = customImageSize?.width || overlay.naturalWidth;
  const height = customImageSize?.height || overlay.naturalHeight;
  if (!layer || !width || !height) {
    $("statusText").textContent = "Auto fit is waiting for image dimensions...";
    return;
  }
  const fitX = layer.reference_size.width / width;
  const fitY = layer.reference_size.height / height;
  const sx = fitX;
  const sy = stretch ? fitY : fitX;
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
    stretch
      ? `Stretch-fit applied from ${width}x${height} to ${layer.reference_size.width}x${layer.reference_size.height}. Watch the scale-ratio warning; this can distort row spacing.`
      : `No-stretch auto-fit applied from ${width}x${height}. Fine tune X/Y offset and scale until the green dots sit on hold centers.`;
}

async function uploadImage() {
  const file = $("fileInput").files[0];
  if (!file) return;
  const form = new FormData();
  form.append("image", file);
  $("uploadStatus").textContent = "Uploading...";
  try {
    const result = await fetch("/api/upload", { method: "POST", body: form }).then(async (r) => {
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || "Upload failed");
      return data;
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
  } catch (error) {
    $("uploadStatus").textContent = error.message;
    $("statusText").textContent = `Upload failed: ${error.message}`;
  }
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
  try {
    const saved = await api("/api/calibration", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("statusText").textContent =
      `Saved ${saved.layout} / ${saved.set} calibration as ${saved.path} at ${saved.updated_at}. This applies to ${saved.set} holds only.`;
    $("calibrationLibraryStatus").textContent = `Saved ${saved.path}.`;
    await refreshCalibrations();
  } catch (error) {
    $("statusText").textContent = `Save failed: ${error.message}`;
  }
}

async function applyCurrentCalibrationToMaterials() {
  if (!customImage) {
    $("calibrationLibraryStatus").textContent = "Upload or load a calibrated image first.";
    return;
  }
  const targets = selectedTargetSetIds();
  if (!targets.length) {
    $("calibrationLibraryStatus").textContent = "Choose Wood, Plastic, or both.";
    return;
  }
  const payload = {
    layout_id: Number($("layoutSelect").value),
    set_id: Number($("setSelect").value),
    target_set_ids: targets,
    custom_image: customImage,
    ...transformState(),
  };
  try {
    const result = await api("/api/calibration/apply-to-materials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    savedCalibrations = result.calibrations;
    await refreshCalibrations();
    const savedPaths = result.saved.map((item) => item.path).join(", ");
    $("calibrationLibraryStatus").textContent =
      `Saved current ${result.saved[0].layout} transform to ${result.saved.map((item) => item.set).join(" and ")}: ${savedPaths}.`;
    $("statusText").textContent = `Applied current transform to selected materials: ${savedPaths}.`;
  } catch (error) {
    $("calibrationLibraryStatus").textContent = `Apply failed: ${error.message}`;
  }
}

async function generateThumbnails() {
  try {
    const result = await api("/api/generate-thumbnails", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        layout_id: Number($("layoutSelect").value),
        set_id: Number($("setSelect").value),
      }),
    });
    const warning = result.out_of_bounds
      ? ` ${result.out_of_bounds} crops extended outside the uploaded image; re-check scale/offset before labeling.`
      : "";
    $("statusText").textContent =
      `Generated ${result.generated} HQ thumbnails for ${result.layout} / ${result.set} (${result.hold_scope}) in ${result.output_dir}, using ${result.calibration_file}.${warning}`;
  } catch (error) {
    $("statusText").textContent = `Thumbnail generation failed: ${error.message}`;
  }
}

function wire() {
  ["layoutSelect", "setSelect"].forEach((id) => {
    $(id).addEventListener("change", loadLayer);
    $(id).addEventListener("input", loadLayer);
  });
  ["opacityInput", "cropSizeInput", "zoomInput", "refOpacityInput"].forEach((id) => {
    $(id).addEventListener("input", applyTransform);
  });
  $("uniformScaleInput").addEventListener("input", () => {
    setUniformScale($("uniformScaleInput").value);
  });
  [
    ["x", "scaleXInput"],
    ["y", "scaleYInput"],
  ].forEach(([axis, id]) => {
    $(id).addEventListener("input", () => {
      if ($("lockScaleInput").checked) {
        setLockedScaleFromAxis(axis, $(id).value);
      } else {
        updateLockedScaleRatioFromXY();
        syncUniformScaleFromXY();
        applyTransform();
      }
    });
  });
  $("lockScaleInput").addEventListener("change", () => {
    if ($("lockScaleInput").checked) {
      updateLockedScaleRatioFromXY();
      syncUniformScaleFromXY();
      applyTransform();
    }
  });
  ["showRefInput", "showOverlayInput", "refTopInput", "showDotsInput", "checkerInput"].forEach((id) => {
    $(id).addEventListener("change", applyTransform);
  });
  document.querySelectorAll(".scale-grid button").forEach((button) => {
    button.addEventListener("click", () => changeScaleBy(button.dataset.scale));
  });
  [
    ["x", "txSlider", "txInput"],
    ["y", "tySlider", "tyInput"],
  ].forEach(([axis, sliderId, inputId]) => {
    $(sliderId).addEventListener("input", () => setOffset(axis, $(sliderId).value));
    $(inputId).addEventListener("input", () => setOffset(axis, $(inputId).value));
  });
  document.querySelectorAll(".nudge-grid button").forEach((button) => {
    button.addEventListener("click", () => {
      setOffset("x", Number($("txInput").value || 0) + Number(button.dataset.dx), false);
      setOffset("y", Number($("tyInput").value || 0) + Number(button.dataset.dy));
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
    if (pendingAutoFit) {
      autoFitOverlayImage();
    }
    applyTransform();
  });
  $("overlayImage").addEventListener("error", () => {
    $("overlayStatus").textContent = `Overlay failed to load: ${$("overlayImage").src}`;
    $("overlayStatus").classList.add("image-error");
  });
  $("autoFitBtn").addEventListener("click", () => autoFitOverlayImage());
  $("stretchFitBtn").addEventListener("click", () => autoFitOverlayImage({ stretch: true }));
  $("saveBtn").addEventListener("click", saveCalibration);
  $("loadCalibrationBtn").addEventListener("click", loadSavedCalibration);
  $("applyMaterialsBtn").addEventListener("click", applyCurrentCalibrationToMaterials);
  $("generateBtn").addEventListener("click", generateThumbnails);
  document.addEventListener("keydown", handleArrowNudge);
  updateActionLabels();
}

window.addEventListener("DOMContentLoaded", async () => {
  wire();
  try {
    await loadLayer();
    await refreshCalibrations();
  } catch (error) {
    $("statusText").textContent = `Layer load failed: ${error.message}`;
  }
});
