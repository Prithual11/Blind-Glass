const videoStream = document.getElementById("videoStream");
const phoneVideo = document.getElementById("phoneVideo");
const phoneOverlay = document.getElementById("phoneOverlay");
const phoneCanvas = document.getElementById("phoneCanvas");
const directionBanner = document.getElementById("directionBanner");
const seeingText = document.getElementById("seeingText");
const doText = document.getElementById("doText");
const doBox = document.getElementById("doBox");
const objectsList = document.getElementById("objectsList");
const errorText = document.getElementById("errorText");
const espStatus = document.getElementById("espStatus");
const scanBadge = document.getElementById("scanBadge");
const muteBtn = document.getElementById("muteBtn");
const toggleScanBtn = document.getElementById("toggleScanBtn");
const motorBadge = document.getElementById("motorBadge");
const leftMotorLight = document.getElementById("leftMotorLight");
const rightMotorLight = document.getElementById("rightMotorLight");
const songModeBtn = document.getElementById("songModeBtn");
const trackLabel = document.getElementById("trackLabel");
const rateRange = document.getElementById("rateRange");
const rateVal = document.getElementById("rateVal");
const intervalRange = document.getElementById("intervalRange");
const intervalVal = document.getElementById("intervalVal");
const boxesCheck = document.getElementById("boxesCheck");
const browserTtsCheck = document.getElementById("browserTtsCheck");
const espIpInput = document.getElementById("espIpInput");
const modelSelect = document.getElementById("modelSelect");
const apiKeyInput = document.getElementById("apiKeyInput");
const saveMsg = document.getElementById("saveMsg");
const personNameInput = document.getElementById("personNameInput");
const capturePersonBtn = document.getElementById("capturePersonBtn");
const uploadPersonInput = document.getElementById("uploadPersonInput");
const personMsg = document.getElementById("personMsg");
const peopleList = document.getElementById("peopleList");
const peopleCount = document.getElementById("peopleCount");
const togglePeopleBtn = document.getElementById("togglePeopleBtn");

const FACE_MODEL_URL = "https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/model";
const LOCAL_FACES_KEY = "evo11_faces_v1";

let phoneStream = null;
let phoneTimer = null;
let phoneSending = false;
let phoneDetecting = false;
let cocoModel = null;
let cocoLoading = false;
let faceModelsReady = false;
let faceModelsLoading = false;
let faceMatcher = null;
let lastFaceCheckAt = 0;
let lastBrowserFaces = [];
let lastBrowserFacesAt = 0;
let lastCloudCheck = 0;
let forceCloudNext = false;
let lastBrowserSpoken = "";
let lastBrowserSpeakAt = 0;
let lastAnnouncedPeople = {};
let lastRecognizedPerson = null;
let cloudOverlayUntil = 0;
let currentState = {};

function loadLocalFaces() {
  try {
    const raw = localStorage.getItem(LOCAL_FACES_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function saveLocalFaces(db) {
  try {
    localStorage.setItem(LOCAL_FACES_KEY, JSON.stringify(db));
  } catch (err) {
    console.warn("Could not persist faces in localStorage:", err);
  }
  rebuildFaceMatcher(db);
}

function rebuildFaceMatcher(db = loadLocalFaces()) {
  if (!faceModelsReady || typeof faceapi === "undefined") {
    faceMatcher = null;
    return;
  }
  const labeled = [];
  Object.entries(db).forEach(([name, entry]) => {
    const descs = (entry.descriptors || [])
      .filter((d) => Array.isArray(d) && d.length === 128)
      .map((d) => new Float32Array(d));
    if (descs.length) {
      labeled.push(new faceapi.LabeledFaceDescriptors(name, descs));
    }
  });
  faceMatcher = labeled.length ? new faceapi.FaceMatcher(labeled, 0.56) : null;
}

async function postJson(url, data) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return res.json();
}

function speakInBrowser(text, urgent = false) {
  if (!text || !("speechSynthesis" in window)) return;
  const now = performance.now();
  if (text === lastBrowserSpoken && !urgent && now - lastBrowserSpeakAt < 3500) return;
  if (!urgent && window.speechSynthesis.speaking && now - lastBrowserSpeakAt < 1200) return;
  lastBrowserSpoken = text;
  lastBrowserSpeakAt = now;
  window.speechSynthesis.cancel();
  const utt = new SpeechSynthesisUtterance(text);
  utt.rate = Math.min(2.0, Number(rateRange.value) / 180);
  window.speechSynthesis.speak(utt);
}

function renderState(s) {
  currentState = s;

  if (!phoneStream || !cocoModel || performance.now() < cloudOverlayUntil) {
    seeingText.textContent = s.seeing || "Waiting...";
    doText.textContent = s.action || "—";
    doBox.classList.toggle("obstacle", Boolean(s.has_obstacle));

    if (s.has_obstacle && s.action && s.action !== "—") {
      directionBanner.textContent = s.action.toUpperCase();
      directionBanner.classList.remove("hidden");
    } else {
      directionBanner.classList.add("hidden");
    }

    objectsList.innerHTML = "";
    (s.objects || []).forEach((obj) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = obj.label;
      objectsList.appendChild(chip);
    });
  }

  if (s.last_error) {
    errorText.textContent = s.last_error;
    errorText.classList.remove("hidden");
  } else {
    errorText.classList.add("hidden");
  }

  espStatus.textContent = s.esp32_connected ? `ESP32: ${s.esp32_ip}` : "ESP32: Offline";
  espStatus.className = `pill ${s.esp32_connected ? "pill-live" : "pill-muted"}`;

  scanBadge.textContent = s.scanning ? (s.analyzing ? "Scanning..." : "Active") : "Paused";
  scanBadge.className = `pill ${s.scanning ? "pill-live" : "pill-muted"}`;
  toggleScanBtn.textContent = s.scanning ? "Pause Scan" : "Resume Scan";

  muteBtn.textContent = s.muted ? "Voice MUTED" : "Voice ON";
  muteBtn.classList.toggle("pill-warn", Boolean(s.muted));

  motorBadge.textContent = s.motor_status || "OFF";
  leftMotorLight.classList.toggle("active", s.vibration === "left" || s.vibration === "both");
  rightMotorLight.classList.toggle("active", s.vibration === "right" || s.vibration === "both");

  songModeBtn.textContent = s.song_mode ? "Song Mode: ON" : "Song Mode: OFF";
  songModeBtn.classList.toggle("active", Boolean(s.song_mode));
  trackLabel.textContent = s.song_label || "Spotify";

  if (document.activeElement !== rateRange) {
    rateRange.value = s.speech_rate || 240;
    rateVal.textContent = rateRange.value;
  }
  if (document.activeElement !== intervalRange) {
    intervalRange.value = s.interval_sec || 0.25;
    intervalVal.textContent = Number(intervalRange.value).toFixed(2);
  }
  boxesCheck.checked = s.with_boxes !== false;
  browserTtsCheck.checked = Boolean(s.browser_tts);
  if (document.activeElement !== espIpInput && s.esp32_ip) espIpInput.value = s.esp32_ip;
  if (document.activeElement !== modelSelect && s.model) modelSelect.value = s.model;

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    const mode = phoneStream ? "phone" : s.source_mode;
    btn.classList.toggle("active", btn.dataset.source === mode);
  });

  if (s.recognized_people && s.recognized_people.length) {
    const known = s.recognized_people.find((p) => p.known);
    if (known) {
      lastRecognizedPerson = { name: known.name, position: known.position || "ahead", at: performance.now() };
      if (!s.muted && s.browser_tts) {
        const prevAt = lastAnnouncedPeople[known.name] || 0;
        if (performance.now() - prevAt >= 12000) {
          lastAnnouncedPeople[known.name] = performance.now();
          speakInBrowser(`${known.name} is ${known.position || "ahead"}`, true);
        }
      }
    }
  } else if (s.speak_now && s.browser_tts && !s.muted && s.spoken_text && (!phoneStream || !cocoModel || performance.now() < cloudOverlayUntil)) {
    speakInBrowser(s.spoken_text, performance.now() < cloudOverlayUntil);
  }

  renderPeopleList(s.people || []);
}

function renderPeopleList(serverPeople = currentState.people || []) {
  const localDb = loadLocalFaces();
  const merged = new Map();

  (serverPeople || []).forEach((p) => {
    merged.set(p.name, {
      name: p.name,
      samples: p.samples || 1,
      thumbnail: p.thumbnail || "",
      browserReady: false,
    });
  });

  Object.entries(localDb).forEach(([name, entry]) => {
    const prev = merged.get(name);
    const descCount = (entry.descriptors || []).length;
    merged.set(name, {
      name,
      samples: Math.max(descCount, prev ? prev.samples : 0),
      thumbnail: entry.thumbnail || (prev ? prev.thumbnail : ""),
      browserReady: descCount > 0,
    });
  });

  const items = Array.from(merged.values()).sort((a, b) => a.name.localeCompare(b.name));
  peopleCount.textContent = `${items.length} Saved`;
  peopleList.innerHTML = "";

  items.forEach((p) => {
    const tag = document.createElement("span");
    tag.className = "person-tag";
    if (p.thumbnail) {
      const img = document.createElement("img");
      img.src = p.thumbnail;
      img.alt = p.name;
      img.className = "person-avatar";
      tag.appendChild(img);
    }
    const label = document.createElement("span");
    label.textContent = (p.browserReady || p.thumbnail) ? `${p.name} (${p.samples})` : `${p.name} (re-capture)`;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "person-del";
    del.title = `Remove ${p.name}`;
    del.textContent = "×";
    del.addEventListener("click", async () => {
      const db = loadLocalFaces();
      delete db[p.name];
      saveLocalFaces(db);
      const res = await postJson("/api/people/delete", { name: p.name });
      renderPeopleList(res.people || []);
    });
    tag.appendChild(label);
    tag.appendChild(del);
    peopleList.appendChild(tag);
  });
}

async function stopPhoneCam() {
  if (phoneTimer) {
    clearInterval(phoneTimer);
    phoneTimer = null;
  }
  if (phoneStream) {
    phoneStream.getTracks().forEach((t) => t.stop());
    phoneStream = null;
  }
  lastBrowserFaces = [];
  phoneVideo.classList.add("hidden");
  phoneOverlay.classList.add("hidden");
  videoStream.classList.remove("hidden");
}

async function ensureCocoModel() {
  if (cocoModel || cocoLoading || typeof cocoSsd === "undefined") return;
  cocoLoading = true;
  try {
    seeingText.textContent = "Loading fast browser vision...";
    cocoModel = await cocoSsd.load({ base: "lite_mobilenet_v2" });
    seeingText.textContent = "Fast browser vision ready!";
  } catch (err) {
    console.warn("COCO-SSD load failed, using server fallback:", err);
  } finally {
    cocoLoading = false;
  }
}

async function ensureFaceModels() {
  if (faceModelsReady) return true;
  if (typeof faceapi === "undefined") return false;
  if (faceModelsLoading) {
    for (let i = 0; i < 60; i++) {
      if (faceModelsReady) return true;
      await new Promise((r) => setTimeout(r, 150));
    }
    return faceModelsReady;
  }
  faceModelsLoading = true;
  try {
    await Promise.all([
      faceapi.nets.tinyFaceDetector.loadFromUri(FACE_MODEL_URL),
      faceapi.nets.faceLandmark68TinyNet.loadFromUri(FACE_MODEL_URL),
      faceapi.nets.faceRecognitionNet.loadFromUri(FACE_MODEL_URL),
    ]);
    faceModelsReady = true;
    rebuildFaceMatcher();
    return true;
  } catch (err) {
    console.warn("FaceAPI model load failed:", err);
    return false;
  } finally {
    faceModelsLoading = false;
  }
}

function makeFaceThumbnailFromSource(source, box) {
  const sw = source.videoWidth || source.naturalWidth || source.width || 640;
  const sh = source.videoHeight || source.naturalHeight || source.height || 480;
  const padX = box.width * 0.25;
  const padY = box.height * 0.25;
  const sx = Math.max(0, Math.floor(box.x - padX));
  const sy = Math.max(0, Math.floor(box.y - padY));
  const ex = Math.min(sw, Math.ceil(box.x + box.width + padX));
  const ey = Math.min(sh, Math.ceil(box.y + box.height + padY));
  const cw = Math.max(1, ex - sx);
  const ch = Math.max(1, ey - sy);
  phoneCanvas.width = 96;
  phoneCanvas.height = 96;
  const ctx = phoneCanvas.getContext("2d");
  ctx.drawImage(source, sx, sy, cw, ch, 0, 0, 96, 96);
  return phoneCanvas.toDataURL("image/jpeg", 0.8);
}

async function detectAndRecognizeBrowserFaces(source, vw, vh) {
  if (!faceModelsReady || typeof faceapi === "undefined") return [];
  const opts = new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: 0.4 });
  const dets = await faceapi.detectAllFaces(source, opts).withFaceLandmarks(true).withFaceDescriptors();
  return dets.map((d) => {
    const b = d.detection.box;
    const cx = (b.x + b.width / 2) / Math.max(1, vw);
    const pos = cx < 0.36 ? "on your left" : cx > 0.64 ? "on your right" : "ahead";
    let name = "Face (Unknown)";
    let known = false;
    let conf = Math.round((d.detection.score || 0.7) * 100);
    if (faceMatcher) {
      const match = faceMatcher.findBestMatch(d.descriptor);
      if (match && match.label !== "unknown") {
        name = match.label;
        known = true;
        conf = Math.max(50, Math.round((1 - Math.min(1, match.distance)) * 100));
      }
    }
    return {
      name,
      known,
      conf,
      position: pos,
      bbox: [b.x, b.y, b.width, b.height],
    };
  });
}

function drawPhoneDetections(preds, faces, vw, vh) {
  if (phoneOverlay.width !== vw) phoneOverlay.width = vw;
  if (phoneOverlay.height !== vh) phoneOverlay.height = vh;
  const ctx = phoneOverlay.getContext("2d");
  ctx.clearRect(0, 0, vw, vh);
  if (!boxesCheck.checked) return;

  const palette = ["#00e678", "#00c8ff", "#ffb400", "#ff6eb4", "#82ff82"];
  preds.forEach((p, idx) => {
    const [x, y, w, h] = p.bbox;
    const color = palette[idx % palette.length];
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.5;
    ctx.strokeRect(x, y, w, h);

    const label = `${p.class} ${Math.round(p.score * 100)}%`;
    ctx.font = "bold 13px system-ui, sans-serif";
    const tw = ctx.measureText(label).width + 10;
    const ly = Math.max(20, y);
    ctx.fillStyle = color;
    ctx.fillRect(x, ly - 20, tw, 20);
    ctx.fillStyle = "#0f0f0f";
    ctx.fillText(label, x + 5, ly - 5);
  });

  // Always draw face boxes clearly on top of object boxes
  (faces || []).forEach((f) => {
    const [x, y, w, h] = f.bbox;
    const color = f.known ? "#22d3ee" : "#f59e0b";
    ctx.strokeStyle = color;
    ctx.lineWidth = 3.5;
    ctx.strokeRect(x, y, w, h);

    const label = f.known ? `${f.name} (${f.conf}%)` : "Face (Unknown)";
    ctx.font = "bold 14px system-ui, sans-serif";
    const tw = ctx.measureText(label).width + 12;
    const ly = Math.max(22, y);
    ctx.fillStyle = color;
    ctx.fillRect(x, ly - 22, tw, 22);
    ctx.fillStyle = "#06121f";
    ctx.fillText(label, x + 6, ly - 6);
  });
}

function analyzePredictionsLocally(preds, faces, vw, vh) {
  let leftBlocked = false;
  let rightBlocked = false;
  let centerBlocked = false;
  let hasPerson = false;

  const objects = preds.map((p) => {
    const [x, y, w, h] = p.bbox;
    if (p.class === "person") hasPerson = true;
    const area = (w * h) / Math.max(1, vw * vh);
    const ymax = (y + h) / Math.max(1, vh);
    const cx = (x + w / 2) / Math.max(1, vw);
    if (area >= 0.14 || ymax >= 0.78) {
      if (cx < 0.36) leftBlocked = true;
      else if (cx > 0.64) rightBlocked = true;
      else centerBlocked = true;
    }
    return { label: p.class };
  });

  (faces || []).forEach((f) => {
    objects.push({ label: f.known ? `${f.name} (${f.position})` : "Face" });
  });

  let action = "—";
  let hasObstacle = false;
  let urgent = false;
  if (centerBlocked || (leftBlocked && rightBlocked)) {
    hasObstacle = true;
    if (!leftBlocked) action = "Go left";
    else if (!rightBlocked) action = "Go right";
    else {
      action = "Stop";
      urgent = true;
    }
  } else if (leftBlocked) {
    hasObstacle = true;
    action = "Go right";
  } else if (rightBlocked) {
    hasObstacle = true;
    action = "Go left";
  }

  const knownFace = (faces || []).find((f) => f.known);
  const uniqueLabels = [...new Set(objects.map((o) => o.label))].slice(0, 3);
  const freshPerson = !knownFace && lastRecognizedPerson && (performance.now() - lastRecognizedPerson.at < 4000)
    ? lastRecognizedPerson
    : null;

  let seeing = uniqueLabels.length ? uniqueLabels.join(", ") : "Path looks clear";
  if (knownFace) {
    seeing = `${knownFace.name} ${knownFace.position}`;
  } else if (freshPerson && hasPerson) {
    seeing = `${freshPerson.name} ${freshPerson.position}`;
  }

  let spoken = hasObstacle ? `${seeing}, ${action}` : seeing;
  let speakUrgent = urgent;

  if (knownFace) {
    const prevAt = lastAnnouncedPeople[knownFace.name] || 0;
    if (performance.now() - prevAt >= 12000) {
      lastAnnouncedPeople[knownFace.name] = performance.now();
      spoken = `${knownFace.name} is ${knownFace.position}`;
      speakUrgent = true;
    }
  }

  if (performance.now() >= cloudOverlayUntil) {
    seeingText.textContent = seeing;
    doText.textContent = action;
    doBox.classList.toggle("obstacle", hasObstacle);
    if (hasObstacle && action !== "—") {
      directionBanner.textContent = action.toUpperCase();
      directionBanner.classList.remove("hidden");
    } else {
      directionBanner.classList.add("hidden");
    }

    objectsList.innerHTML = "";
    objects.forEach((obj) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = obj.label;
      objectsList.appendChild(chip);
    });
  }

  if (!currentState.muted && (!currentState.song_mode || hasObstacle || speakUrgent)) {
    if (performance.now() >= cloudOverlayUntil || speakUrgent || hasObstacle) {
      speakInBrowser(spoken, speakUrgent);
    }
  }

  return { hasPerson };
}

async function sendPhoneFrameOnce() {
  if (!phoneStream || phoneSending || currentState.analyzing || phoneVideo.readyState < 2) return;
  phoneSending = true;
  phoneCanvas.width = 640;
  phoneCanvas.height = 480;
  const ctx = phoneCanvas.getContext("2d");
  ctx.drawImage(phoneVideo, 0, 0, 640, 480);
  phoneCanvas.toBlob(async (blob) => {
    try {
      if (!blob) return;
      const res = await fetch("/api/analyze_frame", { method: "POST", body: blob });
      if (res.ok) renderState(await res.json());
    } finally {
      phoneSending = false;
    }
  }, "image/jpeg", 0.72);
}

async function phoneTick() {
  if (!phoneStream || !currentState.scanning || phoneVideo.readyState < 2) return;
  if (cocoModel) {
    if (phoneDetecting) return;
    phoneDetecting = true;
    try {
      const vw = phoneVideo.videoWidth || 640;
      const vh = phoneVideo.videoHeight || 480;
      const preds = await cocoModel.detect(phoneVideo, 10, 0.35);
      const hasPersonPred = preds.some((p) => p.class === "person");

      const now = performance.now();
      const faceInterval = hasPersonPred ? 250 : 450;
      if (faceModelsReady && now - lastFaceCheckAt >= faceInterval) {
        lastFaceCheckAt = now;
        lastBrowserFaces = await detectAndRecognizeBrowserFaces(phoneVideo, vw, vh);
        lastBrowserFacesAt = now;
      } else if (now - lastBrowserFacesAt > 900) {
        lastBrowserFaces = [];
      }

      drawPhoneDetections(preds, lastBrowserFaces, vw, vh);
      analyzePredictionsLocally(preds, lastBrowserFaces, vw, vh);

      if (forceCloudNext) {
        forceCloudNext = false;
        lastCloudCheck = now;
        sendPhoneFrameOnce();
      }
    } finally {
      phoneDetecting = false;
    }
  } else if (performance.now() - lastCloudCheck >= 750) {
    lastCloudCheck = performance.now();
    await sendPhoneFrameOnce();
  }
}

async function startPhoneCam() {
  await stopPhoneCam();
  await postJson("/api/camera", { source: "off" });
  if (!currentState.browser_tts) {
    await postJson("/api/mode", { browser_tts: true });
  }
  ensureCocoModel();
  ensureFaceModels();
  try {
    phoneStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment", width: { ideal: 640 }, height: { ideal: 480 } },
      audio: false,
    });
    phoneVideo.srcObject = phoneStream;
    videoStream.classList.add("hidden");
    phoneVideo.classList.remove("hidden");
    phoneOverlay.classList.remove("hidden");

    phoneTimer = setInterval(phoneTick, 150);
  } catch (err) {
    errorText.textContent = `Phone camera error: ${err.message}`;
    errorText.classList.remove("hidden");
  }
}

// Camera source switcher
document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const src = btn.dataset.source;
    if (src === "phone") {
      await startPhoneCam();
      return;
    }
    await stopPhoneCam();
    renderState(await postJson("/api/camera", { source: src }));
    if (src !== "off") {
      videoStream.src = `/video_feed?t=${Date.now()}`;
    }
  });
});

toggleScanBtn.addEventListener("click", async () => {
  renderState(await postJson("/api/scan", { scanning: !currentState.scanning }));
});

document.getElementById("scanNowBtn").addEventListener("click", async () => {
  cloudOverlayUntil = performance.now() + 4500;
  renderState(await postJson("/api/scan", { now: true, mode: "guide" }));
  if (phoneStream) { forceCloudNext = true; await sendPhoneFrameOnce(); }
});

document.getElementById("readTextBtn").addEventListener("click", async () => {
  cloudOverlayUntil = performance.now() + 6000;
  renderState(await postJson("/api/scan", { now: true, mode: "ocr" }));
  if (phoneStream) { forceCloudNext = true; await sendPhoneFrameOnce(); }
});

document.getElementById("findForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("findInput").value.trim();
  if (!q) return;
  cloudOverlayUntil = performance.now() + 6000;
  renderState(await postJson("/api/scan", { now: true, mode: "find", query: q }));
  if (phoneStream) { forceCloudNext = true; await sendPhoneFrameOnce(); }
});

document.querySelectorAll("[data-vibrate]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    await postJson("/api/vibrate", { side: btn.dataset.vibrate, ms: 350 });
  });
});

muteBtn.addEventListener("click", async () => {
  renderState(await postJson("/api/mode", { muted: !currentState.muted }));
});

songModeBtn.addEventListener("click", async () => {
  renderState(await postJson("/api/mode", { song_mode: !currentState.song_mode }));
});

document.getElementById("spPlayBtn").addEventListener("click", async () => {
  renderState(await postJson("/api/spotify", { action: "playpause" }));
});
document.getElementById("spNextBtn").addEventListener("click", async () => {
  renderState(await postJson("/api/spotify", { action: "next" }));
});
document.getElementById("spPrevBtn").addEventListener("click", async () => {
  renderState(await postJson("/api/spotify", { action: "prev" }));
});

document.getElementById("spotifyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("spotifyQuery").value.trim();
  renderState(await postJson("/api/spotify", { action: "start", query: q || null }));
});

rateRange.addEventListener("input", () => {
  rateVal.textContent = rateRange.value;
});
rateRange.addEventListener("change", async () => {
  await postJson("/api/mode", { speech_rate: Number(rateRange.value) });
});

intervalRange.addEventListener("input", () => {
  intervalVal.textContent = Number(intervalRange.value).toFixed(2);
});
intervalRange.addEventListener("change", async () => {
  await postJson("/api/mode", { interval_sec: Number(intervalRange.value) });
});

boxesCheck.addEventListener("change", async () => {
  await postJson("/api/mode", { with_boxes: boxesCheck.checked });
});
browserTtsCheck.addEventListener("change", async () => {
  await postJson("/api/mode", { browser_tts: browserTtsCheck.checked });
});

document.getElementById("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  saveMsg.textContent = "Saving...";
  await postJson("/api/settings", {
    esp32_ip: espIpInput.value.trim(),
    model: modelSelect.value,
    api_key: apiKeyInput.value.trim(),
  });
  apiKeyInput.value = "";
  saveMsg.textContent = "Saved!";
  setTimeout(() => { saveMsg.textContent = ""; }, 2000);
});

async function enrollFromSource(name, source, imageBase64) {
  const ready = await ensureFaceModels();
  let browserSaved = false;

  if (ready && source) {
    const opts = new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.35 });
    const det = await faceapi.detectSingleFace(source, opts).withFaceLandmarks(true).withFaceDescriptor();
    if (!det) {
      personMsg.textContent = "No clear face detected. Look at the camera in good light.";
      return;
    }
    const thumb = makeFaceThumbnailFromSource(source, det.detection.box);
    const db = loadLocalFaces();
    const existing = db[name] || { descriptors: [], thumbnail: "" };
    existing.descriptors.push(Array.from(det.descriptor));
    if (existing.descriptors.length > 6) {
      existing.descriptors = existing.descriptors.slice(-6);
    }
    if (thumb) existing.thumbnail = thumb;
    db[name] = existing;
    saveLocalFaces(db);
    browserSaved = true;
  }

  let serverPeople = currentState.people || [];
  try {
    const res = await postJson("/api/people/enroll", { name, image_base64: imageBase64 });
    serverPeople = res.people || serverPeople;
    if (!browserSaved && !res.ok) {
      personMsg.textContent = res.message || "Could not enroll face.";
      return;
    }
    // If enrolled from server webcam, try extracting browser descriptor from server thumbnail too
    if (!browserSaved && res.ok) {
      const hit = serverPeople.find((p) => p.name === name && p.thumbnail);
      if (hit && ready) {
        const img = new Image();
        img.src = hit.thumbnail;
        await new Promise((resolve) => { img.onload = resolve; img.onerror = resolve; });
        const det = await faceapi.detectSingleFace(img, new faceapi.TinyFaceDetectorOptions({ inputSize: 160, scoreThreshold: 0.3 }))
          .withFaceLandmarks(true).withFaceDescriptor();
        if (det) {
          const db = loadLocalFaces();
          const existing = db[name] || { descriptors: [], thumbnail: hit.thumbnail };
          existing.descriptors.push(Array.from(det.descriptor));
          existing.thumbnail = hit.thumbnail;
          db[name] = existing;
          saveLocalFaces(db);
        }
      }
    }
  } catch (err) {
    console.warn("Server enroll skipped:", err);
  }

  personNameInput.value = "";
  personMsg.textContent = `Saved ${name}!`;
  renderPeopleList(serverPeople);
}

capturePersonBtn.addEventListener("click", async () => {
  const name = personNameInput.value.trim();
  if (!name) {
    personMsg.textContent = "Enter a name first.";
    return;
  }
  personMsg.textContent = "Detecting face...";
  if (phoneStream && phoneVideo.readyState >= 2) {
    phoneCanvas.width = phoneVideo.videoWidth || 640;
    phoneCanvas.height = phoneVideo.videoHeight || 480;
    phoneCanvas.getContext("2d").drawImage(phoneVideo, 0, 0, phoneCanvas.width, phoneCanvas.height);
    const imageBase64 = phoneCanvas.toDataURL("image/jpeg", 0.9);
    await enrollFromSource(name, phoneVideo, imageBase64);
  } else {
    await enrollFromSource(name, null, "");
  }
});

uploadPersonInput.addEventListener("change", async () => {
  const file = uploadPersonInput.files && uploadPersonInput.files[0];
  uploadPersonInput.value = "";
  if (!file) return;
  const name = personNameInput.value.trim();
  if (!name) {
    personMsg.textContent = "Enter a name before uploading a photo.";
    return;
  }
  personMsg.textContent = "Detecting face in photo...";
  const reader = new FileReader();
  reader.onload = async () => {
    const img = new Image();
    img.onload = async () => {
      await enrollFromSource(name, img, reader.result);
    };
    img.onerror = () => {
      personMsg.textContent = "Could not load selected image.";
    };
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
});

togglePeopleBtn.addEventListener("click", () => {
  const isHidden = peopleList.classList.toggle("hidden");
  togglePeopleBtn.textContent = isHidden ? "Show saved people" : "Hide saved people";
  togglePeopleBtn.setAttribute("aria-expanded", String(!isHidden));
});

// Preload face recognition models in background and render saved people immediately
renderPeopleList([]);
ensureFaceModels();

// Connect to Server-Sent Events stream
const evtSource = new EventSource("/api/events");
evtSource.onmessage = (event) => {
  try {
    renderState(JSON.parse(event.data));
  } catch (err) {
    console.error(err);
  }
};
