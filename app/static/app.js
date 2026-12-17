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

let phoneStream = null;
let phoneTimer = null;
let phoneSending = false;
let phoneDetecting = false;
let cocoModel = null;
let cocoLoading = false;
let lastCloudCheck = 0;
let forceCloudNext = false;
let lastBrowserSpoken = "";
let lastBrowserSpeakAt = 0;
let lastRecognizedPerson = null;
let currentState = {};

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
        speakInBrowser(`${known.name} is ${known.position || "ahead"}`, true);
      }
    }
  } else if (s.speak_now && s.browser_tts && !s.muted && s.spoken_text) {
    speakInBrowser(s.spoken_text);
  }

  renderPeopleList(s.people || []);
}

function renderPeopleList(people) {
  peopleCount.textContent = `${people.length} Saved`;
  peopleList.innerHTML = "";
  people.forEach((p) => {
    const tag = document.createElement("span");
    tag.className = "person-tag";
    const label = document.createElement("span");
    label.textContent = `${p.name} (${p.samples})`;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "person-del";
    del.title = `Remove ${p.name}`;
    del.textContent = "×";
    del.addEventListener("click", async () => {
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

function drawPhoneDetections(preds, vw, vh) {
  phoneOverlay.width = vw;
  phoneOverlay.height = vh;
  const ctx = phoneOverlay.getContext("2d");
  ctx.clearRect(0, 0, vw, vh);
  if (!boxesCheck.checked) return;

  const palette = ["#00e678", "#00c8ff", "#ffb400", "#ff6eb4", "#82ff82"];
  preds.forEach((p, idx) => {
    const [x, y, w, h] = p.bbox;
    const color = palette[idx % palette.length];
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    ctx.strokeRect(x, y, w, h);

    const label = `${p.class} ${Math.round(p.score * 100)}%`;
    ctx.font = "bold 14px system-ui, sans-serif";
    const tw = ctx.measureText(label).width + 10;
    const ly = Math.max(20, y);
    ctx.fillStyle = color;
    ctx.fillRect(x, ly - 20, tw, 20);
    ctx.fillStyle = "#0f0f0f";
    ctx.fillText(label, x + 5, ly - 5);
  });
}

function analyzePredictionsLocally(preds, vw, vh) {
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

  const uniqueLabels = [...new Set(objects.map((o) => o.label))].slice(0, 3);
  const freshPerson = lastRecognizedPerson && (performance.now() - lastRecognizedPerson.at < 4000)
    ? lastRecognizedPerson
    : null;
  let seeing = uniqueLabels.length ? uniqueLabels.join(", ") : "Path looks clear";
  if (freshPerson && hasPerson) {
    seeing = `${freshPerson.name} ${freshPerson.position}`;
  }
  const spoken = hasObstacle ? `${seeing}, ${action}` : seeing;

  // Update UI immediately without waiting for cloud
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

  if (!currentState.muted && (!currentState.song_mode || hasObstacle)) {
    speakInBrowser(spoken, urgent);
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
      const preds = await cocoModel.detect(phoneVideo, 10, 0.4);
      drawPhoneDetections(preds, vw, vh);
      const { hasPerson } = analyzePredictionsLocally(preds, vw, vh);

      const now = performance.now();
      const hasSavedPeople = (currentState.people || []).length > 0;
      if (forceCloudNext || (hasPerson && hasSavedPeople && now - lastCloudCheck >= 1500)) {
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
  renderState(await postJson("/api/scan", { now: true, mode: "guide" }));
  if (phoneStream) { forceCloudNext = true; await sendPhoneFrameOnce(); }
});

document.getElementById("readTextBtn").addEventListener("click", async () => {
  renderState(await postJson("/api/scan", { now: true, mode: "ocr" }));
  if (phoneStream) { forceCloudNext = true; await sendPhoneFrameOnce(); }
});

document.getElementById("findForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("findInput").value.trim();
  if (!q) return;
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

capturePersonBtn.addEventListener("click", async () => {
  const name = personNameInput.value.trim();
  if (!name) {
    personMsg.textContent = "Enter a name first.";
    return;
  }
  personMsg.textContent = "Capturing...";
  let imageBase64 = "";
  if (phoneStream && phoneVideo.readyState >= 2) {
    phoneCanvas.width = 640;
    phoneCanvas.height = 480;
    phoneCanvas.getContext("2d").drawImage(phoneVideo, 0, 0, 640, 480);
    imageBase64 = phoneCanvas.toDataURL("image/jpeg", 0.9);
  }
  const res = await postJson("/api/people/enroll", { name, image_base64: imageBase64 });
  personMsg.textContent = res.message || (res.ok ? "Saved!" : "Failed");
  if (res.ok) {
    personNameInput.value = "";
    renderPeopleList(res.people || []);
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
  personMsg.textContent = "Saving photo...";
  const reader = new FileReader();
  reader.onload = async () => {
    const res = await postJson("/api/people/enroll", { name, image_base64: reader.result });
    personMsg.textContent = res.message || (res.ok ? "Saved!" : "Failed");
    if (res.ok) {
      personNameInput.value = "";
      renderPeopleList(res.people || []);
    }
  };
  reader.readAsDataURL(file);
});

// Connect to Server-Sent Events stream
const evtSource = new EventSource("/api/events");
evtSource.onmessage = (event) => {
  try {
    renderState(JSON.parse(event.data));
  } catch (err) {
    console.error(err);
  }
};
