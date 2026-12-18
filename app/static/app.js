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
const musicProviderSelect = document.getElementById("musicProviderSelect");
const musicFilesInput = document.getElementById("musicFilesInput");
const musicAudio = document.getElementById("musicAudio");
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
const voiceCmdBtn = document.getElementById("voiceCmdBtn");

const accountBtn = document.getElementById("accountBtn");
const authModal = document.getElementById("authModal");
const closeAuthBtn = document.getElementById("closeAuthBtn");
const authSignedOutView = document.getElementById("authSignedOutView");
const authSignedInView = document.getElementById("authSignedInView");
const authUserInput = document.getElementById("authUserInput");
const authPassInput = document.getElementById("authPassInput");
const authUserLabel = document.getElementById("authUserLabel");
const authMsg = document.getElementById("authMsg");
const loginBtn = document.getElementById("loginBtn");
const registerBtn = document.getElementById("registerBtn");
const syncNowBtn = document.getElementById("syncNowBtn");
const logoutBtn = document.getElementById("logoutBtn");
const exportProfileBtn = document.getElementById("exportProfileBtn");
const importProfileInput = document.getElementById("importProfileInput");

const FACE_MODEL_URL = "https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/model";
const MEDIAPIPE_BUNDLE_URL = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/vision_bundle.mjs";
const MEDIAPIPE_WASM_URL = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm";
const MEDIAPIPE_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite2/float16/1/efficientdet_lite2.tflite";
const LOCAL_FACES_KEY = "evo11_faces_v1";
const LOCAL_MUSIC_KEY = "evo11_music_v1";
const LOCAL_TOKEN_KEY = "evo11_token_v1";

const MUSIC_SEARCH_URLS = {
  spotify: (q) => `https://open.spotify.com/search/${encodeURIComponent(q)}`,
  ytmusic: (q) => `https://music.youtube.com/search?q=${encodeURIComponent(q)}`,
  apple: (q) => `https://music.apple.com/search?term=${encodeURIComponent(q)}`,
  soundcloud: (q) => `https://soundcloud.com/search?q=${encodeURIComponent(q)}`,
  jiosaavn: (q) => `https://www.jiosaavn.com/search/${encodeURIComponent(q)}`,
};

let phoneStream = null;
let phoneRafId = null;
let phoneSending = false;
let phoneDetecting = false;
let lastDetectAt = 0;

let mpDetector = null;
let mpLoading = false;
let mpFailed = false;
let cocoModel = null;
let cocoLoading = false;

let faceModelsReady = false;
let faceModelsLoading = false;
let faceMatcher = null;
let lastFaceCheckAt = 0;
let lastBrowserFaces = [];
let lastBrowserFacesAt = 0;
let prevTrackCounts = new Map();

let lastCloudCheck = 0;
let forceCloudNext = false;
let lastBrowserSpoken = "";
let lastBrowserSpeakAt = 0;
let lastAnnouncedPeople = {};
let lastRecognizedPerson = null;
let cloudOverlayUntil = 0;
let currentState = {};
let currentUser = null;

// In-browser audio playlist & auto-ducking state
let localPlaylist = [];
let localTrackIndex = 0;
let duckRestoreTimer = null;
let duckFadeTimer = null;
let btAudioCtx = null;
let voiceRec = null;
let voiceCmdsActive = false;

function authHeaders(extra = {}) {
  const token = localStorage.getItem(LOCAL_TOKEN_KEY) || "";
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: authHeaders(options.headers || {}),
  });
  return res.json();
}

async function postJson(url, data) {
  return apiJson(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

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
  faceMatcher = labeled.length ? new faceapi.FaceMatcher(labeled, 0.55) : null;
}

function loadLocalMusicPrefs() {
  try {
    const raw = localStorage.getItem(LOCAL_MUSIC_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function saveLocalMusicPrefs(patch) {
  const next = { ...loadLocalMusicPrefs(), ...patch };
  try {
    localStorage.setItem(LOCAL_MUSIC_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota issues
  }
  return next;
}

function wakeBluetoothAudio() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    if (!btAudioCtx) btAudioCtx = new Ctx();
    if (btAudioCtx.state === "suspended") btAudioCtx.resume();
    // Ultra-quiet 25ms pulse prevents Bluetooth earbuds from clipping first syllable
    const osc = btAudioCtx.createOscillator();
    const gain = btAudioCtx.createGain();
    gain.gain.setValueAtTime(0.0005, btAudioCtx.currentTime);
    osc.connect(gain);
    gain.connect(btAudioCtx.destination);
    osc.start();
    osc.stop(btAudioCtx.currentTime + 0.025);
  } catch {
    // AudioContext blocked before gesture
  }
}

function fadeAudioVolume(targetVol, stepMs = 35) {
  if (duckFadeTimer) {
    clearInterval(duckFadeTimer);
    duckFadeTimer = null;
  }
  if (musicAudio.paused) {
    musicAudio.volume = targetVol;
    return;
  }
  duckFadeTimer = setInterval(() => {
    const diff = targetVol - musicAudio.volume;
    if (Math.abs(diff) <= 0.08) {
      musicAudio.volume = targetVol;
      clearInterval(duckFadeTimer);
      duckFadeTimer = null;
    } else {
      musicAudio.volume = Math.max(0, Math.min(1, musicAudio.volume + Math.sign(diff) * 0.08));
    }
  }, stepMs);
}

function duckBrowserAudio() {
  if (duckRestoreTimer) {
    clearTimeout(duckRestoreTimer);
    duckRestoreTimer = null;
  }
  if (!musicAudio.paused) {
    fadeAudioVolume(0.15, 25);
  }
}

function unduckBrowserAudio() {
  if (duckRestoreTimer) clearTimeout(duckRestoreTimer);
  duckRestoreTimer = setTimeout(() => {
    if (!window.speechSynthesis || !window.speechSynthesis.speaking) {
      fadeAudioVolume(1.0, 40);
    }
  }, 300);
}

function speakInBrowser(text, urgent = false) {
  if (!text || !("speechSynthesis" in window)) return;
  const now = performance.now();
  if (text === lastBrowserSpoken && !urgent && now - lastBrowserSpeakAt < 3200) return;
  if (!urgent && window.speechSynthesis.speaking && now - lastBrowserSpeakAt < 1100) return;
  lastBrowserSpoken = text;
  lastBrowserSpeakAt = now;
  wakeBluetoothAudio();
  window.speechSynthesis.cancel();
  const utt = new SpeechSynthesisUtterance(text);
  utt.rate = Math.min(2.0, Number(rateRange.value) / 180);
  utt.onstart = duckBrowserAudio;
  utt.onend = unduckBrowserAudio;
  utt.onerror = unduckBrowserAudio;
  duckBrowserAudio();
  window.speechSynthesis.speak(utt);
}

function hasClientVision() {
  return Boolean(phoneStream && (mpDetector || cocoModel));
}

function renderState(s) {
  currentState = s;

  if (!hasClientVision() || performance.now() < cloudOverlayUntil) {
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
  if (!localPlaylist.length && s.song_label) {
    trackLabel.textContent = s.song_label;
  }
  if (document.activeElement !== musicProviderSelect && s.music_provider) {
    musicProviderSelect.value = s.music_provider;
  }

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
  if (document.activeElement !== modelSelect && s.model) {
    const hasOpt = Array.from(modelSelect.options).some((o) => o.value === s.model);
    if (hasOpt) modelSelect.value = s.model;
  }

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
  } else if (s.speak_now && s.browser_tts && !s.muted && s.spoken_text && (!hasClientVision() || performance.now() < cloudOverlayUntil)) {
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
      if (currentUser) syncProfileToCloud({ faces: { [p.name]: null } });
    });
    tag.appendChild(label);
    tag.appendChild(del);
    peopleList.appendChild(tag);
  });
}

async function stopPhoneCam() {
  if (phoneRafId) {
    cancelAnimationFrame(phoneRafId);
    phoneRafId = null;
  }
  if (phoneStream) {
    phoneStream.getTracks().forEach((t) => t.stop());
    phoneStream = null;
  }
  lastBrowserFaces = [];
  prevTrackCounts.clear();
  phoneVideo.classList.add("hidden");
  phoneOverlay.classList.add("hidden");
  videoStream.classList.remove("hidden");
}

async function ensureObjectDetector() {
  if (mpDetector || cocoModel || mpLoading || cocoLoading) return;
  mpLoading = true;
  try {
    seeingText.textContent = "Loading fast high-accuracy vision...";
    const mp = await import(MEDIAPIPE_BUNDLE_URL);
    const vision = await mp.FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_URL);
    try {
      mpDetector = await mp.ObjectDetector.createFromOptions(vision, {
        baseOptions: { modelAssetPath: MEDIAPIPE_MODEL_URL, delegate: "GPU" },
        scoreThreshold: 0.34,
        maxResults: 12,
        runningMode: "VIDEO",
      });
    } catch {
      mpDetector = await mp.ObjectDetector.createFromOptions(vision, {
        baseOptions: { modelAssetPath: MEDIAPIPE_MODEL_URL, delegate: "CPU" },
        scoreThreshold: 0.34,
        maxResults: 12,
        runningMode: "VIDEO",
      });
    }
    seeingText.textContent = "Fast EfficientDet-Lite2 vision ready!";
    return;
  } catch (err) {
    mpFailed = true;
    console.warn("MediaPipe failed, falling back to COCO-SSD:", err);
  } finally {
    mpLoading = false;
  }

  if (typeof cocoSsd !== "undefined") {
    cocoLoading = true;
    try {
      if (typeof tf !== "undefined" && tf.setBackend) {
        await tf.setBackend("webgl").catch(() => {});
        await tf.ready();
      }
      cocoModel = await cocoSsd.load({ base: "mobilenet_v2" });
      seeingText.textContent = "Fast browser vision ready!";
    } catch (err) {
      console.warn("COCO-SSD fallback failed:", err);
    } finally {
      cocoLoading = false;
    }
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
  const opts = new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.42 });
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
        conf = Math.max(55, Math.round((1 - Math.min(1, match.distance)) * 100));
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

function stabilizePredictions(rawPreds) {
  const nextCounts = new Map();
  const kept = [];
  rawPreds.forEach((p) => {
    const prev = prevTrackCounts.get(p.class) || 0;
    const streak = prev + 1;
    nextCounts.set(p.class, streak);
    if (p.score >= 0.44 || streak >= 2) {
      kept.push(p);
    }
  });
  prevTrackCounts = nextCounts;
  return kept;
}

async function detectObjectsUnified(video, nowMs) {
  if (mpDetector) {
    const res = mpDetector.detectForVideo(video, nowMs);
    const raw = (res.detections || []).map((d) => {
      const cat = d.categories && d.categories[0];
      const bb = d.boundingBox || { originX: 0, originY: 0, width: 0, height: 0 };
      return {
        class: cat ? cat.categoryName : "object",
        score: cat ? cat.score : 0.5,
        bbox: [bb.originX, bb.originY, bb.width, bb.height],
      };
    });
    return stabilizePredictions(raw);
  }
  if (cocoModel) {
    const raw = await cocoModel.detect(video, 12, 0.34);
    return stabilizePredictions(raw);
  }
  return null;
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
    const distTag = area >= 0.28 ? " close" : "";
    return { label: `${p.class}${distTag}` };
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
      const res = await fetch("/api/analyze_frame", { method: "POST", body: blob, headers: authHeaders() });
      if (res.ok) renderState(await res.json());
    } finally {
      phoneSending = false;
    }
  }, "image/jpeg", 0.72);
}

function schedulePhoneLoop() {
  if (!phoneStream) return;
  phoneRafId = requestAnimationFrame(async (ts) => {
    if (!phoneStream) return;
    const minIntervalMs = Math.max(55, Number(intervalRange.value || 0.25) * 280);
    if (currentState.scanning && phoneVideo.readyState >= 2 && !phoneDetecting && (ts - lastDetectAt >= minIntervalMs)) {
      lastDetectAt = ts;
      phoneDetecting = true;
      try {
        const vw = phoneVideo.videoWidth || 640;
        const vh = phoneVideo.videoHeight || 480;
        const now = performance.now();
        const shouldFace = faceModelsReady && (now - lastFaceCheckAt >= 260);
        if (shouldFace) lastFaceCheckAt = now;

        const [preds, faces] = await Promise.all([
          detectObjectsUnified(phoneVideo, now),
          shouldFace ? detectAndRecognizeBrowserFaces(phoneVideo, vw, vh) : Promise.resolve(null),
        ]);

        if (faces !== null) {
          lastBrowserFaces = faces;
          lastBrowserFacesAt = now;
        } else if (now - lastBrowserFacesAt > 900) {
          lastBrowserFaces = [];
        }

        if (preds !== null) {
          drawPhoneDetections(preds, lastBrowserFaces, vw, vh);
          analyzePredictionsLocally(preds, lastBrowserFaces, vw, vh);
          if (forceCloudNext) {
            forceCloudNext = false;
            lastCloudCheck = now;
            sendPhoneFrameOnce();
          }
        } else if (now - lastCloudCheck >= 750) {
          lastCloudCheck = now;
          await sendPhoneFrameOnce();
        }
      } finally {
        phoneDetecting = false;
      }
    }
    schedulePhoneLoop();
  });
}

async function startPhoneCam() {
  await stopPhoneCam();
  await postJson("/api/camera", { source: "off" });
  if (!currentState.browser_tts) {
    await postJson("/api/mode", { browser_tts: true });
  }
  ensureObjectDetector();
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
    schedulePhoneLoop();
  } catch (err) {
    errorText.textContent = `Phone camera error: ${err.message}`;
    errorText.classList.remove("hidden");
  }
}

// Universal Music Hub helpers
function playLocalTrack(index) {
  if (!localPlaylist.length) return;
  localTrackIndex = ((index % localPlaylist.length) + localPlaylist.length) % localPlaylist.length;
  const track = localPlaylist[localTrackIndex];
  musicAudio.src = track.url;
  musicAudio.volume = 1.0;
  musicAudio.play().catch(() => {});
  trackLabel.textContent = track.name;
  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({ title: track.name, artist: "evo11 Music Hub" });
  }
  if (!currentState.song_mode) {
    postJson("/api/mode", { song_mode: true });
  }
}

function toggleLocalPlayback() {
  if (!localPlaylist.length) return false;
  if (!musicAudio.src) {
    playLocalTrack(localTrackIndex);
    return true;
  }
  if (musicAudio.paused) {
    musicAudio.play().catch(() => {});
  } else {
    musicAudio.pause();
  }
  return true;
}

musicAudio.addEventListener("ended", () => {
  if (localPlaylist.length) playLocalTrack(localTrackIndex + 1);
});

if ("mediaSession" in navigator) {
  try {
    navigator.mediaSession.setActionHandler("play", () => toggleLocalPlayback());
    navigator.mediaSession.setActionHandler("pause", () => toggleLocalPlayback());
    navigator.mediaSession.setActionHandler("previoustrack", () => playLocalTrack(localTrackIndex - 1));
    navigator.mediaSession.setActionHandler("nexttrack", () => playLocalTrack(localTrackIndex + 1));
  } catch {
    // Some browsers disallow certain mediaSession actions
  }
}

musicFilesInput.addEventListener("change", () => {
  const files = Array.from(musicFilesInput.files || []);
  musicFilesInput.value = "";
  if (!files.length) return;
  localPlaylist.forEach((t) => { if (t.isObjectUrl) URL.revokeObjectURL(t.url); });
  localPlaylist = files.map((f) => ({
    name: f.name.replace(/\.[^.]+$/, ""),
    url: URL.createObjectURL(f),
    isObjectUrl: true,
  }));
  musicProviderSelect.value = "local";
  playLocalTrack(0);
});

musicProviderSelect.addEventListener("change", async () => {
  const provider = musicProviderSelect.value;
  saveLocalMusicPrefs({ provider });
  await postJson("/api/music", { action: "select", provider, track_label: musicProviderSelect.options[musicProviderSelect.selectedIndex].text });
  if (currentUser) syncProfileToCloud({ music: { provider } });
});

// Camera source switcher (ESP32-CAM, Phone Cam, Off)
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
  if (toggleLocalPlayback()) return;
  renderState(await postJson("/api/music", { action: "playpause", provider: musicProviderSelect.value }));
});
document.getElementById("spNextBtn").addEventListener("click", async () => {
  if (localPlaylist.length) { playLocalTrack(localTrackIndex + 1); return; }
  renderState(await postJson("/api/music", { action: "next", provider: musicProviderSelect.value }));
});
document.getElementById("spPrevBtn").addEventListener("click", async () => {
  if (localPlaylist.length) { playLocalTrack(localTrackIndex - 1); return; }
  renderState(await postJson("/api/music", { action: "prev", provider: musicProviderSelect.value }));
});

document.getElementById("spotifyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("spotifyQuery").value.trim();
  const provider = musicProviderSelect.value;

  if (q && /\.(mp3|m4a|wav|ogg|aac)(\?.*)?$/i.test(q)) {
    localPlaylist = [{ name: q.split("/").pop().split("?")[0] || "Audio Stream", url: q, isObjectUrl: false }];
    playLocalTrack(0);
    return;
  }

  if (q) {
    let targetUrl = q.startsWith("http://") || q.startsWith("https://") ? q : "";
    if (!targetUrl && MUSIC_SEARCH_URLS[provider]) {
      targetUrl = MUSIC_SEARCH_URLS[provider](q);
    }
    if (targetUrl) window.open(targetUrl, "_blank", "noopener");
  } else if (localPlaylist.length) {
    playLocalTrack(localTrackIndex);
    return;
  }

  renderState(await postJson("/api/music", { action: "start", provider, query: q || null, track_label: q || provider }));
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
  const payload = {
    esp32_ip: espIpInput.value.trim(),
    model: modelSelect.value,
    api_key: apiKeyInput.value.trim(),
  };
  await postJson("/api/settings", payload);
  apiKeyInput.value = "";
  saveMsg.textContent = "Saved!";
  if (currentUser) {
    syncProfileToCloud({
      settings: {
        esp32_ip: payload.esp32_ip,
        model: payload.model,
        speech_rate: Number(rateRange.value),
        interval_sec: Number(intervalRange.value),
      },
    });
  }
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
    if (currentUser) syncProfileToCloud({ faces: { [name]: existing } });
  }

  let serverPeople = currentState.people || [];
  try {
    const res = await postJson("/api/people/enroll", { name, image_base64: imageBase64 });
    serverPeople = res.people || serverPeople;
    if (!browserSaved && !res.ok) {
      personMsg.textContent = res.message || "Could not enroll face.";
      return;
    }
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
          if (currentUser) syncProfileToCloud({ faces: { [name]: existing } });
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

// Account Sign-In & Anywhere Sync
function collectLocalProfile() {
  return {
    faces: loadLocalFaces(),
    music: loadLocalMusicPrefs(),
    settings: {
      esp32_ip: espIpInput.value.trim(),
      model: modelSelect.value,
      speech_rate: Number(rateRange.value),
      interval_sec: Number(intervalRange.value),
    },
  };
}

function applySyncedProfile(profile) {
  if (!profile) return;
  if (profile.faces && typeof profile.faces === "object") {
    const merged = { ...loadLocalFaces(), ...profile.faces };
    saveLocalFaces(merged);
    renderPeopleList();
  }
  if (profile.music && profile.music.provider) {
    saveLocalMusicPrefs(profile.music);
    musicProviderSelect.value = profile.music.provider;
  }
  if (profile.settings) {
    const st = profile.settings;
    if (st.esp32_ip) espIpInput.value = st.esp32_ip;
    if (st.model) modelSelect.value = st.model;
    if (st.speech_rate) {
      rateRange.value = st.speech_rate;
      rateVal.textContent = st.speech_rate;
    }
    if (st.interval_sec) {
      intervalRange.value = st.interval_sec;
      intervalVal.textContent = Number(st.interval_sec).toFixed(2);
    }
  }
}

function updateAccountUi(user) {
  currentUser = user || null;
  if (currentUser) {
    accountBtn.textContent = `Account: ${currentUser.username}`;
    accountBtn.classList.add("pill-live");
    authUserLabel.textContent = currentUser.username;
    authSignedOutView.classList.add("hidden");
    authSignedInView.classList.remove("hidden");
  } else {
    accountBtn.textContent = "Sign In / Sync";
    accountBtn.classList.remove("pill-live");
    authSignedOutView.classList.remove("hidden");
    authSignedInView.classList.add("hidden");
  }
}

async function syncProfileToCloud(patch = null) {
  if (!currentUser) return null;
  try {
    const res = await postJson("/api/profile/sync", patch || collectLocalProfile());
    if (res.ok && res.profile) applySyncedProfile(res.profile);
    return res;
  } catch (err) {
    console.warn("Cloud sync skipped:", err);
    return null;
  }
}

accountBtn.addEventListener("click", () => {
  authMsg.textContent = "";
  authModal.classList.remove("hidden");
});
closeAuthBtn.addEventListener("click", () => {
  authModal.classList.add("hidden");
});
authModal.addEventListener("click", (e) => {
  if (e.target === authModal) authModal.classList.add("hidden");
});

loginBtn.addEventListener("click", async () => {
  authMsg.textContent = "Signing in...";
  const res = await postJson("/api/auth/login", {
    username: authUserInput.value.trim(),
    password: authPassInput.value,
  });
  authMsg.textContent = res.message || (res.ok ? "Signed in!" : "Sign in failed.");
  if (res.ok) {
    if (res.token) localStorage.setItem(LOCAL_TOKEN_KEY, res.token);
    authPassInput.value = "";
    updateAccountUi(res.user);
    applySyncedProfile(res.profile);
    await syncProfileToCloud();
  }
});

registerBtn.addEventListener("click", async () => {
  authMsg.textContent = "Creating account...";
  const res = await postJson("/api/auth/register", {
    username: authUserInput.value.trim(),
    password: authPassInput.value,
    profile: collectLocalProfile(),
  });
  authMsg.textContent = res.message || (res.ok ? "Account ready!" : "Registration failed.");
  if (res.ok) {
    if (res.token) localStorage.setItem(LOCAL_TOKEN_KEY, res.token);
    authPassInput.value = "";
    updateAccountUi(res.user);
    applySyncedProfile(res.profile);
  }
});

syncNowBtn.addEventListener("click", async () => {
  authMsg.textContent = "Syncing...";
  const res = await syncProfileToCloud();
  authMsg.textContent = res && res.ok ? "Synced across devices!" : "Sync failed.";
});

logoutBtn.addEventListener("click", async () => {
  localStorage.removeItem(LOCAL_TOKEN_KEY);
  await postJson("/api/auth/logout", {});
  updateAccountUi(null);
  authMsg.textContent = "Signed out.";
});

exportProfileBtn.addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(collectLocalProfile(), null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "evo11-profile-backup.json";
  a.click();
  URL.revokeObjectURL(a.href);
  authMsg.textContent = "Backup downloaded!";
});

importProfileInput.addEventListener("change", () => {
  const file = importProfileInput.files && importProfileInput.files[0];
  importProfileInput.value = "";
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const data = JSON.parse(String(reader.result || "{}"));
      applySyncedProfile(data);
      if (currentUser) await syncProfileToCloud();
      authMsg.textContent = "Backup restored!";
    } catch {
      authMsg.textContent = "Invalid backup file.";
    }
  };
  reader.readAsText(file);
});

async function restoreSessionOnBoot() {
  const musicPrefs = loadLocalMusicPrefs();
  if (musicPrefs.provider) musicProviderSelect.value = musicPrefs.provider;
  try {
    const res = await apiJson("/api/auth/me");
    if (res.user) {
      updateAccountUi(res.user);
      applySyncedProfile(res.profile);
    }
  } catch {
    // Offline or guest mode
  }
}

// Hands-free Voice Commands (Web SpeechRecognition)
async function handleVoiceCommand(rawText) {
  const cmd = rawText.toLowerCase().replace(/^(hey\s+)?(evo\s*11|evo|glasses)[,\s]*/i, "").trim();
  if (!cmd) return;
  if (cmd.includes("read text") || cmd.includes("read this") || cmd === "ocr") {
    speakInBrowser("Reading text", true);
    document.getElementById("readTextBtn").click();
  } else if (cmd.startsWith("find ")) {
    const item = cmd.slice(5).replace(/^my\s+/i, "").trim();
    if (item) {
      document.getElementById("findInput").value = item;
      speakInBrowser(`Finding ${item}`, true);
      document.getElementById("findForm").dispatchEvent(new Event("submit", { cancelable: true }));
    }
  } else if (cmd.includes("scan now") || cmd.includes("what do you see") || cmd === "look") {
    document.getElementById("scanNowBtn").click();
  } else if (cmd.includes("pause scan") || cmd.includes("stop scan")) {
    renderState(await postJson("/api/scan", { scanning: false }));
    speakInBrowser("Scanning paused", true);
  } else if (cmd.includes("resume scan") || cmd.includes("start scan")) {
    renderState(await postJson("/api/scan", { scanning: true }));
    speakInBrowser("Scanning resumed", true);
  } else if (cmd.includes("song mode") || cmd.includes("music mode")) {
    renderState(await postJson("/api/mode", { song_mode: !currentState.song_mode }));
    speakInBrowser(!currentState.song_mode ? "Song mode on" : "Song mode off", true);
  } else if (cmd.includes("next song") || cmd.includes("next track")) {
    document.getElementById("spNextBtn").click();
  } else if (cmd.includes("previous song") || cmd.includes("prev song") || cmd.includes("previous track")) {
    document.getElementById("spPrevBtn").click();
  } else if (cmd.includes("play music") || cmd.includes("pause music")) {
    document.getElementById("spPlayBtn").click();
  } else if (cmd.includes("unmute")) {
    renderState(await postJson("/api/mode", { muted: false }));
    speakInBrowser("Voice unmuted", true);
  } else if (cmd.includes("mute")) {
    renderState(await postJson("/api/mode", { muted: true }));
  }
}

function toggleVoiceCommands() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    errorText.textContent = "Voice commands require Chrome, Edge, or Android WebView.";
    errorText.classList.remove("hidden");
    return;
  }
  if (voiceCmdsActive && voiceRec) {
    voiceCmdsActive = false;
    try { voiceRec.stop(); } catch {}
    voiceCmdBtn.textContent = "Voice Cmds: OFF";
    voiceCmdBtn.classList.remove("pill-live");
    return;
  }
  voiceRec = new SR();
  voiceRec.continuous = true;
  voiceRec.interimResults = false;
  voiceRec.lang = "en-US";
  voiceRec.onresult = (event) => {
    const res = event.results[event.results.length - 1];
    if (res && res.isFinal && res[0] && res[0].transcript) {
      if (window.speechSynthesis && window.speechSynthesis.speaking) return;
      handleVoiceCommand(res[0].transcript);
    }
  };
  voiceRec.onend = () => {
    if (voiceCmdsActive) {
      setTimeout(() => { try { voiceRec.start(); } catch {} }, 350);
    }
  };
  voiceRec.onerror = () => {};
  voiceCmdsActive = true;
  voiceRec.start();
  voiceCmdBtn.textContent = "Voice Cmds: ON";
  voiceCmdBtn.classList.add("pill-live");
  speakInBrowser("Voice commands ready", true);
}

voiceCmdBtn.addEventListener("click", () => {
  wakeBluetoothAudio();
  toggleVoiceCommands();
});

// Preload face recognition models, register offline PWA worker, and restore session
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
document.addEventListener("pointerdown", wakeBluetoothAudio, { once: true });
renderPeopleList([]);
ensureFaceModels();
restoreSessionOnBoot();

// Connect to Server-Sent Events stream
const evtSource = new EventSource("/api/events");
evtSource.onmessage = (event) => {
  try {
    renderState(JSON.parse(event.data));
  } catch (err) {
    console.error(err);
  }
};
