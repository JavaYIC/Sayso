import { decodeAudio, startRecording, fileToBase64, MAX_RECORD_SECONDS } from "/audio.js";

import {
  initPreferences, initWindows, openPreferenceTab, muteForRecording, releaseNativeAudio,
  soundCue, selectedTarget, prefs, savePreferences
} from "/preferences.js";
import { t } from "/i18n.js";
import { refreshUsage, renderUsage } from "/usage.js";
import { initUpdater } from "/update_ui.js";
import { bindDeepSeek } from "/deepseek-settings.js";
import { bindDictionary, MAX_VOCABULARY_LENGTH } from "/dictionary.js";

const byId = id => document.getElementById(id);
const $ = Object.fromEntries(Array.from(document.querySelectorAll("[id]"), node => [node.id, node]));
const dictionary = bindDictionary($);
window.addDictationCorrection = dictionary.addCorrection;
const standardRoutes = ["raw", "direct", "cascade"];
const threeWayRoutes = ["raw", "cascade", "deepseek"];
const routeIds = [...standardRoutes, "deepseek"];
const panels = Object.fromEntries(Array.from(document.querySelectorAll("[data-route]"), node => [
  node.dataset.route,
  {
    node,
    text: node.querySelector(".result-text"),
    copy: node.querySelector(".copy"),
    removed: node.querySelector(".removed-text"),
    foot: node.querySelector(".result-foot"),
    meta: node.querySelector(".result-meta"),
    model: node.querySelector(".model")
  }
]));
const bars = Array.from({ length: 104 }, () => document.createElement("span"));
$.waveBars.replaceChildren(...bars);
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
let theme = "system";
try { theme = localStorage.getItem("shenggao-theme") || "system"; } catch {}
if (!["system", "light", "dark"].includes(theme)) theme = "system";

const state = {
  audio: null,
  workspace: "usage",
  voice: {},
  nativeMute: Promise.resolve(false),
  captureTask: null,
  translationProbe: null,
  url: "",
  mode: "idle",
  hasKey: false,
  hasSavedKey: false,
  statusLoaded: false,
  statusPending: false,
  keyVerified: false,
  justVerified: false,
  credentialBusy: false,
  credentialError: "",
  credentialRevision: 0,
  keyTestRequest: null,
  keyTestError: "",
  fixture: false,
  serviceError: false,
  desktopWindowId: "",
  results: null,
  openaiModelCatalog: { choices: {}, synced: false },
  dictationProvider: "openai",
  compareThree: null,
  reference: "",
  recorder: null,
  recordedAt: 0,
  recordTimer: 0,
  pendingMic: null,
  toastTimer: 0,
  visibleBars: 0
};

const deepseek = bindDeepSeek($, {
  fixture: () => state.fixture || state.serviceError || !state.statusLoaded,
  selectedModel: () => prefs.deepseekModel,
  setSelectedModel: model => {
    if (!savePreferences({ deepseekModel: model })) $.deepseekModel.value = prefs.deepseekModel;
  },
  onChange: () => {
    syncComparisonMode();
    updateSettings();
    updateApiStatus();
    renderResults();
  }
});

function syncComparisonMode() {
  const saved = prefs.comparisonMode;
  $.comparisonMode.value = ["standard", "three"].includes(saved) ? saved :
    deepseek.status.hasKey ? "three" : "standard";
}

function secondsLabel(value) {
  const sec = Math.max(0, Math.floor(value || 0));
  return String(Math.floor(sec / 60)).padStart(2, "0") + ":" + String(sec % 60).padStart(2, "0");
}

function applyTheme() {
  const dark = theme === "dark" || (theme === "system" && systemTheme.matches);
  document.documentElement.classList.toggle("dark", dark);
  const color = getComputedStyle(document.documentElement).getPropertyValue("--gray-1").trim();
  document.querySelector('meta[name="theme-color"]').content = color;
  document.querySelector('[name="theme"][value="' + theme + '"]').checked = true;
}

function setMode(mode) {
  state.mode = mode;
  const recording = mode === "recording";
  const idle = mode === "idle";
  const comparing = mode === "comparing";
  $.pickAudio.disabled = !idle;
  $.record.disabled = !(idle || recording || mode === "requesting");
  $.record.dataset.recording = String(recording);
  $.recordIcon.dataset.icon = recording ? "stop" : mode === "requesting" ? "circle-notch" : "microphone";
  const isQuick = !!state.captureTask || state.workspace === "usage";
  const generating = state.captureTask && (mode === "loading" || comparing);
  $.recordLabel.textContent = t(recording ? (isQuick ? "停止口述" : "停止录音") :
    mode === "requesting" ? "取消录音" : generating ? "正在生成" : isQuick ? "开始口述" : "录音");
  $.clearAudio.disabled = !idle;
  $.compare.disabled = !idle || !state.audio || state.serviceError;
  $.comparisonMode.disabled = !idle;
  $.vocabulary.disabled = comparing;
  $.compareIcon.dataset.icon = comparing ? "circle-notch" : "arrows-left-right";
  const runningLabels = { dictate: "正在对照", translate: "正在翻译", ask: "正在回答" };
  const startLabels = { dictate: "开始对照", translate: "翻译", ask: "提问" };
  $.compareLabel.textContent = t((comparing ? runningLabels : startLabels)[state.workspace] || startLabels.dictate);
  $.activeTarget.disabled = !idle;
  for (const button of document.querySelectorAll("[data-mode]")) button.disabled = !idle;
  $.audioPanel.dataset.state = recording ? "recording" : state.audio ? "ready" : "empty";
  $.play.disabled = $.seek.disabled = !state.audio || recording || mode === "requesting" || mode === "loading";
  $.results.setAttribute("aria-busy", String(comparing));
  $.voiceSection.setAttribute("aria-busy", String(comparing));
  $.openReference.disabled = !idle;
  if (!recording && state.audio) drawWave(state.audio.peaks);
}

function clearNotice() {
  $.notice.hidden = true;
}

function notice(message, tone = "error") {
  $.toast.hidden = true;
  $.notice.dataset.tone = tone;
  $.noticeText.textContent = t(message);
  $.noticeIcon.dataset.icon = tone === "error" ? "warning-circle" : "text-aa";
  $.notice.hidden = false;
}

function toast(message) {
  clearTimeout(state.toastTimer);
  clearNotice();
  $.toastText.textContent = t(message);
  $.toast.hidden = false;
  state.toastTimer = setTimeout(() => { $.toast.hidden = true; }, 2000);
}

function applyCredentialStatus(status) {
  if (["hasKey", "hasSavedKey", "keyVerified"].some(name => typeof status[name] !== "boolean")) {
    throw new Error("无法读取密钥状态。");
  }
  state.hasKey = status.hasKey;
  state.hasSavedKey = status.hasSavedKey;
  state.keyVerified = status.keyVerified;
  state.credentialError = status.credentialError || "";
}

function updateApiStatus() {
  const needsDeepSeek = state.dictationProvider === "deepseek";
  const verified = state.keyVerified && !state.keyTestRequest && !$.apiKey.value.trim() &&
    (!needsDeepSeek || (deepseek.status.keyVerified && !deepseek.busy && !$.deepseekKey.value.trim()));
  const ready = state.hasKey && (!needsDeepSeek || deepseek.status.hasKey);
  const status = state.serviceError ? "error" : state.fixture ? "fixture" : verified ? "verified" : ready ? "ready" : "missing";
  const labels = { error: "服务未连接", fixture: "演示模式", verified: "API 已连接", ready: "API 已配置", missing: "配置 API" };
  $.apiStatus.dataset.state = status;
  $.apiLabel.textContent = t(labels[status]);
  $.apiStatus.setAttribute("aria-label", $.apiLabel.textContent);
  $.apiStatus.title = status === "error" ? t("重试") : status === "verified" && !state.justVerified
    ? t("上次测试成功") : $.apiLabel.textContent;
}

function updateSettings() {
  const draft = $.apiKey.value.trim();
  const testing = !!state.keyTestRequest;
  const busy = state.credentialBusy;
  $.apiKey.disabled = state.fixture || busy || state.serviceError || !state.statusLoaded;
  $.apiKey.placeholder = state.hasSavedKey && !state.credentialError ? t("已配置，可输入新密钥替换") : "sk-…";
  $.keyHint.textContent = t(state.fixture ? "演示模式不会调用 OpenAI" :
    !draft && state.hasKey && !state.hasSavedKey ? "可使用启动环境中的密钥" :
    !draft && state.hasSavedKey && !state.credentialError ? "密钥已由 Windows 加密保存。" : "密钥由 Windows 加密保存，重启后可继续使用。");
  $.clearKey.hidden = !state.hasSavedKey;
  $.clearKey.disabled = busy;
  $.testConnection.disabled = !state.statusLoaded || state.fixture || state.serviceError || testing || busy || !(draft || state.hasKey);
  $.testConnection.setAttribute("aria-busy", String(testing));
  $.finishSettings.disabled = testing || busy || deepseek.busy || (!!draft && (!state.statusLoaded || state.serviceError));
  $.settings.querySelector('[data-close="settings"]').disabled = busy || deepseek.writing;
  deepseek.render();
  const feedback = $.connectionFeedback;
  const error = state.keyTestError || state.credentialError;
  feedback.dataset.state = busy ? "saving" : testing ? "testing" : error ? "error" : state.keyVerified && !draft ? "success" : "idle";
  feedback.textContent = t(busy ? "正在更新…" : testing ? "正在测试…" : error ||
    (feedback.dataset.state === "success" ? (state.justVerified ? "连接成功" : "上次测试成功") : ""));
}

async function writeCredential(payload) {
  if (state.credentialBusy || state.fixture) return false;
  state.credentialBusy = true;
  state.keyTestError = "";
  updateSettings();
  try {
    const response = await fetch("/api/credential", {
      method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "无法更新密钥。");
    applyCredentialStatus(result);
    if (result.modelChoices) {
      bindModelSettings(result);
      renderResults();
      renderVoice();
    }
    state.credentialRevision++;
    state.justVerified = payload.action === "confirm";
    $.apiKey.value = "";
    return true;
  } catch (error) {
    state.keyTestError = error instanceof TypeError ? "本机服务连接中断，请重试。" : error instanceof SyntaxError ? "无法读取密钥状态。" : error.message;
    return false;
  } finally {
    state.credentialBusy = false;
    updateApiStatus();
    updateSettings();
  }
}

function cancelKeyTest() {
  state.keyTestRequest?.abort();
  state.keyTestRequest = null;
  state.keyTestError = "";
}

function validateDraft(draft) {
  if (!draft || /^sk-[A-Za-z0-9_-]{10,}$/.test(draft)) return true;
  state.keyTestError = "请输入有效格式的 OpenAI API 密钥。";
  openPreferenceTab("openai");
  updateSettings();
  $.apiKey.focus();
  return false;
}

async function testConnection() {
  if (!$.settings.open || $.testConnection.disabled) return;
  const draft = $.apiKey.value.trim();
  if (!validateDraft(draft)) return;
  const request = new AbortController();
  state.keyTestRequest = request;
  state.keyTestError = "";
  updateApiStatus();
  updateSettings();
  try {
    const response = await fetch("/api/test-connection", {
      method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
      body: JSON.stringify(draft ? { key: draft } : {}), signal: request.signal
    });
    const result = await response.json();
    if (state.keyTestRequest !== request || !$.settings.open) return;
    if (response.ok && result.ok === true && typeof result.proof === "string" && result.proof) {
      state.keyTestRequest = null;
      await writeCredential({ action: "confirm", proof: result.proof });
    } else {
      if (!draft) state.keyVerified = false;
      state.keyTestError = result.error || "连接测试失败，请重试。";
    }
  } catch {
    if (state.keyTestRequest !== request || !$.settings.open) return;
    if (!draft) state.keyVerified = false;
    state.keyTestError = "本机服务连接中断，请重试。";
  } finally {
    if (state.keyTestRequest === request) {
      state.keyTestRequest = null;
      updateApiStatus();
      updateSettings();
    }
  }
}

function openSettings(focusKey) {
  if ($.settings.open) return;
  updateSettings();
  const tab = focusKey === "deepseek" ? "deepseek" : "openai";
  openPreferenceTab(focusKey ? tab : undefined);
  $.settings.showModal();
  if (focusKey && !state.fixture) (tab === "deepseek" ? $.deepseekKey : $.apiKey).focus();
  else $.settings.querySelector('[role="tab"][aria-selected="true"]').focus();
}

function bindModelSettings(status) {
  state.models = status.models;
  const synced = status.modelListSynced || state.fixture;
  state.openaiModelCatalog = { choices: synced ? status.modelChoices : {}, synced };
  for (const select of document.querySelectorAll("[data-model-role]")) {
    const role = select.dataset.modelRole;
    const options = synced ? status.modelChoices[role] : [];
    select.replaceChildren(...options.map(model => new Option(model, model)));
    if (options.length) select.value = state.models[role];
    else select.add(new Option(t(synced ? "无可用模型" : "测试连接以获取模型"), ""));
    select.disabled = !options.length;
    select.onchange = async () => {
      $.modelFeedback.textContent = "";
      select.disabled = true;
      const currentModels = state.models;
      try {
        const response = await fetch("/api/models", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role, model: select.value })
        });
        if (!response.ok) throw new Error();
        const saved = await response.json();
        if (currentModels !== state.models) return;
        state.models[role] = saved.model;
        renderResults();
        renderVoice();
      } catch {
        if (currentModels !== state.models) return;
        select.value = state.models[role];
        $.modelFeedback.textContent = t("模型选择未保存。");
      } finally {
        if (currentModels === state.models) select.disabled = false;
      }
    };
  }
}

async function fetchStatus() {
  if (state.statusPending) return;
  state.statusPending = true;
  $.apiStatus.disabled = true;
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error();
    const status = await response.json();
    if (typeof status.version === "string" && status.version) {
      $.appVersion.textContent = "v" + status.version.replace(/^(\d+\.\d+)\.0$/, "$1");
      $.appVersion.hidden = false;
    }
    state.fixture = status.fixture;
    state.serviceError = false;
    clearNotice();
    if (status.modelStorageError) notice("无法读取模型设置。请检查本地存储后重启 Sayso。");
    applyCredentialStatus(status);
    if (status.deepseek) deepseek.applyStatus(status.deepseek);
    if (status.desktop) registerDesktopWindow();
    bindModelSettings(status);
    renderResults();
    renderVoice();
  } catch {
    state.serviceError = true;
    notice("本机服务未连接，请重新打开 Sayso。");
  }
  state.statusLoaded = true;
  state.statusPending = false;
  $.apiStatus.disabled = false;
  updateApiStatus();
  updateSettings();
  setMode(state.mode);
  if (state.serviceError) return;
  await providerSettings.loadDictation();
  void initWindows(state.fixture, handleGlobalHotkey);
}

function drawWave(peaks) {
  for (let i = 0; i < bars.length; i++) {
    const value = peaks?.[i] || 0;
    const height = (2 + 48 * value).toFixed(1) + "px";
    if (bars[i].style.getPropertyValue("--amplitude") !== height) bars[i].style.setProperty("--amplitude", height);
  }
}

function updatePlayback() {
  const time = $.player.currentTime || 0;
  const duration = state.audio?.duration || 0;
  $.currentTime.textContent = secondsLabel(time);
  $.seek.value = String(time);
  $.seek.setAttribute("aria-valuetext", secondsLabel(time) + " / " + secondsLabel(duration));
  const count = Math.max(0, Math.min(bars.length, Math.round(time / (duration || 1) * bars.length)));
  for (let index = Math.min(state.visibleBars, count); index < Math.max(state.visibleBars, count); index++) {
    bars[index].classList.toggle("played", index < count);
  }
  state.visibleBars = count;
}

function releasePlayer() {
  $.player.pause();
  $.player.removeAttribute("src");
  $.player.load();
  if (state.url) URL.revokeObjectURL(state.url);
  state.url = "";
}

function resetComparison(clearReference = false) {
  state.results = null;
  state.compareThree = null;
  if (clearReference) state.reference = "";
  $.showChanges.checked = false;
  $.resultStatus.hidden = true;
  renderResults();
}

function setAudio(audio, name, source) {
  resetComparison(!!state.audio);
  state.voice = {};
  renderVoice();
  releasePlayer();
  state.audio = audio ? { ...audio, name, source } : null;
  $.audioName.textContent = name || t("未载入音频");
  $.audioName.title = name || "";
  $.audioInfo.textContent = audio ? audio.format.toUpperCase() + " / " + t(source) : t("拖入音频文件，或直接录音");
  $.fileIcon.dataset.icon = "file-audio";
  $.clearAudio.hidden = !audio;
  $.seek.max = String(audio?.duration || 1);
  $.duration.textContent = secondsLabel(audio?.duration);
  if (audio) {
    state.url = URL.createObjectURL(audio.blob);
    $.player.src = state.url;
  } else {
    drawWave();
  }
  updatePlayback();
  setMode("idle");
}

async function loadAudio(file, source = "导入文件") {
  if (state.mode !== "idle" || !file) return;
  clearNotice();
  setMode("loading");
  try {
    const audio = await decodeAudio(file);
    setAudio(audio, file.name, source);
  } catch (error) {
    notice(error.message || "无法读取音频，请重试。");
  } finally {
    setMode("idle");
  }
}

function presentQuickText(text) {
  $.quickText.value = text;
  if (!$.quickResult.open) $.quickResult.showModal();
}

async function noSpeech(task) {
  if (task?.native) {
    try {
      if (await window.pywebview.api.voice_no_speech(task.id)) return;
    } catch {}
  }
  toast("未检测到语音");
}

async function completeDictation(task, focusReady, audio) {
  const result = await processVoice(task.mode, true, audio);
  if (result?.code === "no_speech") return noSpeech(task);
  if (!result?.text) throw new Error(result?.error || t("处理失败"));
  if (task.native) {
    try {
      await focusReady;
      const outcome = await window.pywebview.api.voice_finish(task.id, result.text, task.mode === "dictate");
      if (outcome === "inserted" || outcome === "popup") return;
    } catch { /* Preserve generated text if the native target or helper disappeared. */ }
  }
  presentQuickText(result.text);
}

async function reportCaptureError(task, message) {
  notice(message);
  if (task?.native) {
    try { await window.pywebview.api.voice_fail(task.id, t(message)); } catch {}
  }
}

async function recordAudio(quickMode = null) {
  if (state.mode === "recording") {
    const recorder = state.recorder;
    const task = state.captureTask;
    clearInterval(state.recordTimer);
    state.recorder = null;
    $.audioName.textContent = t("正在处理录音");
    $.audioInfo.textContent = t("准备试听");
    setMode("loading");
    const unmute = state.nativeMute.then(muted => muted && muteForRecording(false));
    try {
      const stopped = recorder.stop();
      // Begin the upload as soon as the recording is ready. Focus inspection is
      // only required before handing the finished text back to Windows.
      const focusReady = task?.native
        ? window.pywebview.api.voice_generating(task.id).catch(() => {})
        : Promise.resolve();
      const audio = await stopped;
      if (!task) await unmute;
      void unmute.then(() => soundCue(false));
      // A global dictation should not discard a comparison, reference draft or imported file.
      const preserve = task?.mode === "dictate" &&
        (state.reference || state.results || state.audio?.source === "导入文件" || state.voice.ask || state.voice.translate);
      if (!preserve) setAudio(audio, t("麦克风录音.wav"), "麦克风");
      if (task) await completeDictation(task, focusReady, audio);
      if (preserve) restoreAudioView(false);
    } catch (error) {
      restoreAudioView(false);
      if (error.code === "no_speech") await noSpeech(task);
      else await reportCaptureError(task, error.message || "未录到音频，请重试。");
    } finally {
      await unmute;
      state.nativeMute = Promise.resolve(false);
      state.captureTask = null;
      setMode("idle");
    }
    return;
  }
  if (state.mode !== "idle" || state.translationProbe) return;
  if (quickMode && !state.fixture && !state.hasKey) {
    if (!state.statusLoaded) return;
    void window.pywebview?.api?.activate?.().catch(() => {});
    openSettings(true);
    return;
  }
  if (quickMode === "dictate" && !state.fixture && state.dictationProvider === "deepseek" && !deepseek.status.hasKey) {
    void window.pywebview?.api?.activate?.().catch(() => {});
    openSettings("deepseek");
    return;
  }
  const task = quickMode ? { mode: quickMode, id: crypto.randomUUID(), native: false, stopPending: false } : null;
  const pendingMic = {};
  state.pendingMic = pendingMic;
  state.captureTask = task;
  clearNotice();
  $.player.pause();
  setMode("requesting");
  const history = Array(bars.length).fill(0);
  let drawnAt = 0;
  let sendingLevel = false;
  try {
    if (task && window.pywebview?.api?.voice_start) {
      task.native = await window.pywebview.api.voice_start(task.id, prefs.language,
        document.documentElement.classList.contains("dark"), quickMode === "dictate").catch(() => false);
    }
    if (state.pendingMic !== pendingMic) {
      if (task.native) await window.pywebview.api.voice_cancel(task.id).catch(() => {});
      return;
    }
    const recorder = await startRecording(level => {
      const now = performance.now();
      if (state.mode !== "recording" || now - drawnAt < 58) return;
      drawnAt = now;
      if (!$.audioPanel.hidden && !document.hidden) {
        history.shift();
        history.push(Math.min(1, level * 2.6));
        drawWave(history);
      }
      if (task?.native && !sendingLevel) {
        sendingLevel = true;
        window.pywebview.api.voice_level(task.id, level).catch(() => {}).finally(() => { sendingLevel = false; });
      }
    }, prefs.microphone, { compactTransfer: quickMode === "dictate" && state.dictationProvider === "deepseek" });
    if (state.pendingMic !== pendingMic) {
      recorder.cancel();
      return;
    }
    state.pendingMic = null;
    state.recorder = recorder;
    soundCue(true);
    state.nativeMute = muteForRecording(true);
    if (prefs.mute) {
      void state.nativeMute.then(muted => {
        if (!muted && !state.fixture && state.mode === "recording") notice(t("录音静音未能启用"));
      });
    }
    $.audioName.textContent = t("正在录音");
    $.audioInfo.textContent = t("麦克风");
    $.fileIcon.dataset.icon = "microphone";
    $.clearAudio.hidden = true;
    $.currentTime.textContent = "00:00";
    $.duration.textContent = secondsLabel(MAX_RECORD_SECONDS);
    drawWave();
    state.recordedAt = performance.now();
    setMode("recording");
    // MediaRecorder may finish before the next hotkey (disconnect, device
    // error, or the five-minute limit). Join the same stop/cleanup path once.
    const finalize = () => {
      if (state.recorder === recorder && state.mode === "recording") void recordAudio();
    };
    recorder.finished.then(finalize, finalize);
    if (task?.native) await window.pywebview.api.voice_recording(task.id).catch(() => {});
    if (state.recorder !== recorder || state.mode !== "recording") return;
    if (task?.stopPending) { void recordAudio(); return; }
    state.recordTimer = setInterval(() => {
      const elapsed = (performance.now() - state.recordedAt) / 1000;
      $.currentTime.textContent = secondsLabel(elapsed);
      if (elapsed >= MAX_RECORD_SECONDS) finalize();
    }, 250);
  } catch (error) {
    if (pendingMic.cancelled) return;
    state.pendingMic = null;
    state.recorder?.cancel();
    state.recorder = null;
    if (await state.nativeMute) await muteForRecording(false);
    state.nativeMute = Promise.resolve(false);
    state.captureTask = null;
    restoreAudioView();
    await reportCaptureError(task, error.message || "无法打开麦克风。");
  }
}

async function cancelRecording() {
  const task = state.captureTask;
  if (state.mode === "requesting") {
    if (state.pendingMic) state.pendingMic.cancelled = true;
    state.pendingMic = null;
    state.captureTask = null;
    if (task?.native) void window.pywebview.api.voice_cancel(task.id).catch(() => {});
    restoreAudioView();
    return;
  }
  if (state.mode !== "recording") return;
  setMode("loading");
  clearInterval(state.recordTimer);
  try {
    state.recorder.cancel();
    state.recorder = null;
    if (task?.native) await window.pywebview.api.voice_cancel(task.id).catch(() => {});
  } finally {
    if (await state.nativeMute) await muteForRecording(false);
    state.nativeMute = Promise.resolve(false);
    state.captureTask = null;
    restoreAudioView();
  }
}

window.cancelDesktopDictation = token => {
  if (state.captureTask?.id === token && state.captureTask) return cancelRecording();
};

document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || event.isComposing || document.querySelector("dialog[open]")) return;
  if (state.mode === "recording" || state.mode === "requesting") {
    event.preventDefault();
    void cancelRecording();
  }
});

window.stopDesktopDictation = token => {
  if (state.captureTask?.id !== token) return;
  if (state.mode === "recording") void recordAudio();
  else if (state.mode === "requesting") state.captureTask.stopPending = true;
};

function restoreAudioView(idle = true) {
  const previous = state.audio;
  $.audioName.textContent = previous?.name || t("未载入音频");
  $.audioInfo.textContent = previous ? previous.format.toUpperCase() + " / " + t(previous.source) : t("拖入音频文件，或直接录音");
  $.fileIcon.dataset.icon = "file-audio";
  $.clearAudio.hidden = !previous;
  $.duration.textContent = secondsLabel(previous?.duration);
  if (!previous) drawWave();
  updatePlayback();
  if (idle) setMode("idle");
}

function tokens(text) {
  return text.match(/[A-Za-z0-9]+(?:[.'’-][A-Za-z0-9]+)*|\s+|[^\s]/gu) || [];
}

function changes(original, edited) {
  const before = tokens(original);
  const after = tokens(edited);
  const n = before.length;
  const m = after.length;
  if (n * m > 1_500_000) {
    // Common in long dictations with a few corrections. Avoid the quadratic
    // matrix by taking the unchanged edges out of the comparison first.
    let left = 0, right = 0;
    while (left < Math.min(n, m) && before[left] === after[left]) left++;
    while (left + right < Math.min(n, m) && before[n - right - 1] === after[m - right - 1]) right++;
    if (left + right === 0) return null;
    const middle = changes(before.slice(left, n - right).join(""), after.slice(left, m - right).join(""));
    if (!middle) return null;
    middle.output.unshift([after.slice(0, left).join(""), false]);
    middle.output.push([after.slice(m - right).join(""), false]);
    return middle;
  }
  const width = m + 1;
  const scores = new Uint16Array((n + 1) * width);
  for (let i = n - 1; i >= 0; i--) {
    const row = i * width;
    for (let j = m - 1; j >= 0; j--) {
      scores[row + j] = before[i] === after[j]
        ? scores[row + width + j + 1] + 1
        : Math.max(scores[row + width + j], scores[row + j + 1]);
    }
  }
  const output = [];
  const removed = [];
  let removal = "";
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && before[i] === after[j]) {
      if (removal.trim()) removed.push(removal.trim());
      removal = "";
      output.push([after[j], false]);
      i++;
      j++;
    } else if (i < n && (j >= m || scores[(i + 1) * width + j] >= scores[i * width + j + 1])) {
      removal += before[i++];
    } else {
      output.push([after[j++], true]);
    }
  }
  if (removal.trim()) removed.push(removal.trim());
  return { output, removed };
}

function renderChanged(panel, base, text) {
  panel.text.textContent = text;
  panel.removed.hidden = true;
  if (!$.showChanges.checked || !base || !text || base === text) return;
  const delta = changes(base, text);
  if (!delta) {
    panel.removed.textContent = t("差异过多，已显示完整原文。");
    panel.removed.hidden = false;
    return;
  }
  const fragment = document.createDocumentFragment();
  let content = "";
  let mode = false;
  function flush() {
    if (mode && content.trim()) {
      // Keep the original spaces, without loose highlight slivers at a line break.
      const value = content.trim();
      const start = content.indexOf(value);
      const mark = document.createElement("mark");
      mark.textContent = value;
      fragment.append(content.slice(0, start), mark, content.slice(start + value.length));
    } else if (content) {
      fragment.append(content);
    }
    content = "";
  }
  for (const [value, marked] of delta.output) {
    if (mode !== marked) flush();
    content += value;
    mode = marked;
  }
  flush();
  panel.text.replaceChildren(fragment);
  const removed = delta.removed.join(" / ");
  if (removed) {
    panel.removed.textContent = (prefs.language === "en" ? "Removed: " : "删改内容：") + removed;
    panel.removed.hidden = false;
  }
}

function renderResults() {
  const base = state.results?.raw?.text;
  $.showChanges.disabled = !base ||
    !(state.results?.direct?.text || state.results?.cascade?.text || state.results?.deepseek?.text || state.reference);
  const resultSet = state.results ?? {};
  const three = state.compareThree ?? ($.comparisonMode.value === "three");
  $.gptPolishTitle.textContent = t(three ? "GPT 润色" : "转写后润色");
  panels.cascade.copy.title = t(three ? "复制 GPT 结果" : "复制转写后润色");
  panels.cascade.copy.setAttribute("aria-label", panels.cascade.copy.title);
  const activeRoutes = three ? threeWayRoutes : standardRoutes;
  for (const route of routeIds) {
    const panel = panels[route];
    panel.node.hidden = !activeRoutes.includes(route);
    if (panel.node.hidden) continue;
    const result = resultSet[route];
    const currentModel = route === "deepseek" ? $.deepseekModel.value : state.models?.[route];
    const model = resultSet.models?.[route] || currentModel;
    if (model || state.models) panel.model.textContent = model || t("无可用模型");
    panel.model.title = panel.model.textContent;
    const loading = state.mode === "comparing";
    panel.node.dataset.state = loading ? "loading" : result?.error ? "error" : result?.text ? "ready" : "empty";
    panel.text.className = "result-text" + (result?.error ? " error" : result?.text ? "" : " empty");
    panel.copy.disabled = !result?.text;
    panel.foot.hidden = state.fixture || !result?.text || !Number.isFinite(result.ms);
    panel.meta.textContent = !panel.foot.hidden ? formatElapsed(result.ms) : "";
    if (result?.text) {
      renderChanged(panel, route === "raw" ? null : base, result.text);
    } else {
      panel.removed.hidden = true;
      panel.text.textContent = t(result?.error || (loading ? "处理中…" : route === "raw" ? "等待转写" : "等待润色"));
    }
  }
  const ref = panels.reference;
  ref.node.hidden = !state.reference && !three;
  ref.copy.disabled = !state.reference;
  ref.text.classList.toggle("empty", !state.reference);
  renderChanged(ref, state.reference ? base : null, state.reference || t("等待添加 Typeless 结果"));
  $.openReference.textContent = t(state.reference ? "编辑 Typeless 结果" : "添加 Typeless 结果");
}

function finishStatus(text, error = false) {
  $.resultStatus.textContent = t(text);
  $.resultStatus.dataset.tone = error ? "error" : "ready";
  $.resultStatus.hidden = false;
}

function applyAudioCredentialStatus(result, revision) {
  if (result.credentials && revision === state.credentialRevision && !state.credentialBusy) {
    applyCredentialStatus(result.credentials);
    updateApiStatus();
    updateSettings();
  }
}

function requestVocabulary(temporary = "") {
  const vocabulary = dictionary.hints(temporary);
  if (Array.from(vocabulary).length <= MAX_VOCABULARY_LENGTH) return vocabulary;
  notice("词典和临时词汇合计最多 1000 个字符。");
  return null;
}

async function compare() {
  if (state.mode !== "idle" || !state.audio || state.serviceError) return;
  if (!state.fixture && !state.hasKey) {
    openSettings(true);
    return;
  }
  clearNotice();
  if (state.workspace !== "dictate") {
    await processVoice(state.workspace);
    return;
  }
  const three = $.comparisonMode.value === "three";
  if (three && !state.fixture && !deepseek.status.hasKey) {
    openSettings("deepseek");
    return;
  }
  const deepseekModel = $.deepseekModel.value;
  if (three && !deepseekModel) {
    notice(t("请选择 DeepSeek 润色模型。"));
    return;
  }
  const vocabulary = requestVocabulary($.vocabulary.value);
  if (vocabulary === null) return;
  // setAudio and a change of comparison mode both invalidate the old result.
  const expected = three ? threeWayRoutes : standardRoutes;
  const previous = state.compareThree === three && expected.some(route => state.results?.[route]?.text)
    ? state.results : null;
  const highlighted = $.showChanges.checked;
  setMode("comparing");
  resetComparison();
  state.compareThree = three;
  finishStatus("处理中");
  const credentialRevision = state.credentialRevision;
  const deepseekRevision = deepseek.revision;
  try {
    const payload = {
      polish: prefs.polish,
      ...(three ? { deepseekModel } : {}),
      audio: await fileToBase64(state.audio.blob),
      format: state.audio.format,
      vocabulary,
      variant: prefs.variant
    };
    const response = await fetch("/api/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    applyAudioCredentialStatus(result, credentialRevision);
    if (!response.ok) throw new Error(result.error || "对照失败，请重试。");
    if (result.deepseekCredentials && deepseekRevision === deepseek.revision && !deepseek.busy) {
      deepseek.applyStatus(result.deepseekCredentials);
    }
    const completed = expected.filter(route => result[route]?.text).length;
    if (!completed && previous) {
      throw new Error(expected.map(route => result[route]?.error).find(Boolean) || t("对照失败，请重试。"));
    }
    state.results = result;
    if (completed) void refreshUsage();
    finishStatus(completed === expected.length ? (state.fixture ? "演示结果" : "已完成") :
      completed ? "部分完成" : "对照失败", completed === 0);
  } catch (error) {
    notice(error instanceof TypeError ? "本机服务连接中断，请重试。" : (error.message || "对照失败，请重试。"));
    if (previous) {
      state.results = previous;
      $.showChanges.checked = highlighted;
    }
    finishStatus(previous ? "失败，已保留上次结果" : "对照失败", true);
  } finally {
    setMode("idle");
    renderResults();
  }
}

function renderVoice() {
  const mode = state.workspace;
  if (mode !== "translate" && mode !== "ask") return;
  const answer = mode === "ask";
  const current = state.voice[mode];
  $.voiceTitle.textContent = t(answer ? "回答结果" : "翻译结果");
  $.voiceRoute.textContent = t(answer ? "回答" : "翻译");
  if (state.models) $.voiceRoute.nextElementSibling.textContent = [state.models.raw, current?.model || state.models[mode]].filter(Boolean).join(" + ") || t("无可用模型");
  $.voiceRoute.nextElementSibling.title = $.voiceRoute.nextElementSibling.textContent;
  $.voiceStatus.hidden = !current?.text;
  $.voiceStatus.textContent = t(current?.retained ? "失败，已保留上次结果" : state.fixture ? "演示结果" : "已完成");
  $.voiceStatus.dataset.tone = current?.retained ? "error" : "ready";
  $.voiceText.textContent = t(current?.error || (current?.loading ? "处理中…" : "等待处理"));
  if (current?.text) $.voiceText.textContent = current.text;
  $.voiceText.className = "result-text" + (current?.error ? " error" : current?.text ? "" : " empty");
  $.copyVoice.disabled = !current?.text;
  $.voiceFoot.hidden = state.fixture || !current?.text || !Number.isFinite(current.ms);
  $.voiceTime.textContent = $.voiceFoot.hidden ? "" : formatElapsed(current.ms);
}

function switchWorkspace(mode) {
  if (!["usage", "dictate", "dictionary", "translate", "ask"].includes(mode)) return;
  state.workspace = mode;
  for (const button of document.querySelectorAll("[data-mode]")) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
  }
  const usage = mode === "usage";
  const showDictionary = mode === "dictionary";
  document.body.dataset.workspace = mode;
  $.workspaceHeader.hidden = usage;
  $.workspaceTitle.textContent = t({ usage: "首页", dictate: "语音对照", dictionary: "词典",
    translate: "语音翻译", ask: "随便问" }[mode]);
  $.record.hidden = showDictionary;
  $.usageSection.hidden = !usage;
  $.usageDayPanel.hidden = !usage;
  $.dictionarySection.hidden = !showDictionary;
  $.audioPanel.hidden = usage || showDictionary;
  $.comparisonSection.hidden = mode !== "dictate";
  $.voiceSection.hidden = mode !== "translate" && mode !== "ask";
  $.translationControl.hidden = mode !== "translate";
  $.comparisonSetup.hidden = mode !== "dictate";
  setMode(state.mode);
  renderVoice();
  if (usage) {
    renderUsage();
    void refreshUsage();
  }
  if (showDictionary) dictionary.render();
}

function startVoiceShortcut(mode) {
  if (mode !== "dictate") switchWorkspace(mode);
  void recordAudio(mode);
}

async function translateFromShortcut(api, anchor) {
  const probe = {};
  state.translationProbe = probe;
  let route;
  try {
    route = await api.translate_hotkey(anchor[0], prefs.language,
      document.documentElement.classList.contains("dark"), ...anchor.slice(1, 3));
  } catch {
    if (state.translationProbe === probe) {
      state.translationProbe = null;
      notice(t("无法打开划词翻译窗口"));
    }
    return;
  }
  if (state.translationProbe !== probe) return;
  state.translationProbe = null;
  if (route === "voice" && state.mode === "idle" &&
      !$.settings.open && !$.quickResult.open && !$.referenceDialog.open) {
    startVoiceShortcut("translate");
  }
}

async function handleGlobalHotkey(mode, anchor, alreadyReleased = false) {
  const api = window.pywebview?.api;
  if (mode === "escape") {
    const wasChecking = state.translationProbe !== null;
    state.translationProbe = null;
    if (await api?.hide_selection_translation?.().catch(() => false) || wasChecking) return;
    if (state.captureTask) void window.cancelDesktopDictation(state.captureTask.id);
    api?.hide_reply_modes().catch(() => {});
    return;
  }
  if (mode === "reply-modes-release") {
    await api?.release_reply_modes(...(anchor || [])).catch(() => {});
    return;
  }
  if (mode === "reply-modes-cancel") {
    await api?.hide_reply_modes().catch(() => {});
    return;
  }
  if (state.translationProbe) return;
  if (mode === "reply-modes") {
    if (state.mode === "idle" && !$.quickResult.open && Array.isArray(anchor)) {
      if (alreadyReleased) return;
      await api?.show_reply_modes(anchor[0], prefs.language, document.documentElement.classList.contains("dark"), ...anchor.slice(1, 3))
        .catch(() => notice(t("无法打开回复模式选择")));
      return;
    }
    if (state.mode !== "recording") return;
    mode = "dictate";
  }
  api?.hide_reply_modes().catch(() => {});
  if (mode === "context") {
    if (state.mode === "idle" && Array.isArray(anchor)) {
      api?.context_reply(anchor[0], prefs.contextMethod, anchor[1] ?? null, anchor[2] ?? null,
        prefs.language, document.documentElement.classList.contains("dark"))
        .catch(() => notice(t("无法打开上下文识别窗口")));
    }
    return;
  }
  if (!["dictate", "translate", "ask"].includes(mode) || $.quickResult.open) return;
  if (state.captureTask?.mode === mode) {
    window.stopDesktopDictation(state.captureTask.id);
  } else if (state.mode === "idle") {
    if (mode === "translate" && api?.translate_hotkey) {
      if (Array.isArray(anchor) && Number.isSafeInteger(anchor[0]) && anchor[0] > 0) {
        void translateFromShortcut(api, anchor);
      }
      return;
    }
    startVoiceShortcut(mode);
  } else if (state.mode === "recording" && !state.captureTask && state.workspace === mode) {
    void recordAudio();
  }
}

async function processVoice(mode, quick = false, audio = state.audio) {
  const vocabulary = requestVocabulary(quick ? "" : $.vocabulary.value);
  if (vocabulary === null) return;
  const target = mode === "translate" ? selectedTarget() : "";
  const previous = !quick && state.voice[mode]?.target === target ? state.voice[mode] : null;
  let outcome;
  setMode("comparing");
  state.voice[mode] = { loading: true };
  renderVoice();
  const credentialRevision = state.credentialRevision;
  const deepseekRevision = deepseek.revision;
  try {
    const payload = {
      ...(mode === "dictate" ? { polish: prefs.polish } : {}),
      duration: audio.duration,
      mode,
      target,
      variant: prefs.variant,
      vocabulary
    };
    const submit = async input => fetch("/api/voice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, audio: await fileToBase64(input.blob), format: input.format })
    });
    const compact = quick && mode === "dictate" && state.dictationProvider === "deepseek" && audio.transcription;
    let response = await submit(compact || audio);
    // The provider can change while the microphone is running. A local 415 means
    // the server rejected the compressed format before contacting either API.
    if (compact && response.status === 415) response = await submit(audio);
    const result = await response.json();
    applyAudioCredentialStatus(result, credentialRevision);
    if (result.deepseekCredentials && deepseekRevision === deepseek.revision && !deepseek.busy) {
      deepseek.applyStatus(result.deepseekCredentials);
    }
    outcome = response.ok && result.text ? { ...result, target } :
      { code: result.code, error: result.error || t("处理失败") };
    if (outcome.text) void refreshUsage();
  } catch {
    outcome = { error: t("本机服务连接中断，请重试。") };
  } finally {
    if (previous?.text && outcome?.error) {
      state.voice[mode] = { ...previous, retained: true };
      notice(outcome.error);
    } else {
      state.voice[mode] = outcome;
    }
    if (!quick) setMode("idle");
    renderVoice();
  }
  // Only this request can supply text to a global shortcut.
  return outcome;
}

function formatElapsed(ms) {
  return (ms / 1000).toFixed(2) + (prefs.language === "en" ? " s" : " 秒");
}

for (const button of document.querySelectorAll("[data-mode]")) {
  button.addEventListener("click", () => switchWorkspace(button.dataset.mode));
}

$.openSettings.addEventListener("click", () => openSettings(false));
$.editShortcuts.addEventListener("click", () => {
  openPreferenceTab("shortcuts");
  openSettings(false);
});
$.apiStatus.addEventListener("click", () => {
  if (state.serviceError) { void fetchStatus(); void refreshUsage(); return; }
  const missingDeepSeek = state.hasKey && state.dictationProvider === "deepseek" && !deepseek.status.keyVerified;
  openSettings(missingDeepSeek ? "deepseek" : true);
});
window.addEventListener("sayso-storage-error", () => {
  const message = t("本地设置未保存，请检查可用空间。");
  if ($.settings.open) $.settingsFeedback.textContent = message;
  else notice(message);
});
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => byId(button.dataset.close).close());
}
document.querySelectorAll('[name="theme"]').forEach(radio => {
  radio.addEventListener("change", () => {
    try {
      localStorage.setItem("shenggao-theme", radio.value);
      theme = radio.value;
    } catch { window.dispatchEvent(new Event("sayso-storage-error")); }
    applyTheme();
  });
});
systemTheme.addEventListener("change", applyTheme);
$.apiKey.addEventListener("input", () => {
  cancelKeyTest();
  updateApiStatus();
  updateSettings();
});
$.testConnection.addEventListener("click", testConnection);
$.comparisonMode.addEventListener("change", () => {
  if (!savePreferences({comparisonMode: $.comparisonMode.value})) {
    syncComparisonMode();
    return;
  }
  resetComparison();
});
$.settingsForm.addEventListener("submit", async event => {
  event.preventDefault();
  if ($.finishSettings.disabled) return;
  const value = $.apiKey.value.trim();
  if (!validateDraft(value)) return;
  if (value && !await writeCredential({ action: "save", key: value })) {
    openPreferenceTab("openai");
    return;
  }
  if (!await deepseek.saveDraft()) {
    openPreferenceTab("deepseek");
    $.deepseekKey.focus();
    return;
  }
  $.settings.close();
});
$.settings.addEventListener("cancel", event => {
  if (state.credentialBusy || deepseek.writing) event.preventDefault();
});
$.settings.addEventListener("close", () => {
  if ($.settings.open) return;
  cancelKeyTest();
  $.apiKey.value = "";
  $.settingsFeedback.textContent = "";
  $.modelFeedback.textContent = "";
  deepseek.close();
  updateApiStatus();
  updateSettings();
});
function bindClearKey(button, clear) {
  let timeout;
  const reset = () => {
    clearTimeout(timeout);
    timeout = null;
    button.textContent = t("清除密钥");
    button.removeAttribute("data-confirm");
  };
  button.addEventListener("click", () => {
    if (timeout) {
      reset();
      void clear();
      return;
    }
    button.dataset.confirm = "true";
    button.textContent = t("确认清除");
    timeout = setTimeout(reset, 4500);
  });
  button.addEventListener("blur", reset);
  $.settings.addEventListener("close", reset);
}
bindClearKey($.clearKey, () => { cancelKeyTest(); return writeCredential({action: "clear"}); });
bindClearKey($.deepseekClear, () => deepseek.clear());
$.openReference.addEventListener("click", () => {
  $.referenceText.value = state.reference;
  $.clearReference.hidden = !state.reference;
  $.referenceDialog.showModal();
  $.referenceText.focus();
});
$.referenceForm.addEventListener("submit", event => {
  event.preventDefault();
  state.reference = $.referenceText.value.trim();
  $.referenceDialog.close();
  renderResults();
});
$.clearReference.addEventListener("click", () => {
  state.reference = "";
  $.referenceDialog.close();
  renderResults();
});

$.pickAudio.addEventListener("click", () => $.audioFile.click());
$.audioFile.addEventListener("change", () => {
  const file = $.audioFile.files[0];
  $.audioFile.value = "";
  void loadAudio(file);
});
$.clearAudio.addEventListener("click", () => {
  clearNotice();
  setAudio(null);
});
$.record.addEventListener("click", () => {
  if (state.mode === "requesting") void cancelRecording();
  else void recordAudio(state.workspace === "usage" ? "dictate" : null);
});
$.quickCopy.addEventListener("click", async () => {
  $.quickCopy.disabled = true;
  try {
    if (await copyResult($.quickText.value, $.quickResult)) $.quickResult.close();
  } finally {
    $.quickCopy.disabled = false;
  }
});
$.quickResult.addEventListener("close", () => {
  $.quickText.value = "";
  $.quickFeedback.textContent = "";
});
$.play.addEventListener("click", async () => {
  try {
    if ($.player.paused) {
      if ($.player.ended) $.player.currentTime = 0;
      await $.player.play();
    } else {
      $.player.pause();
    }
  } catch {
    notice("无法播放这段音频。");
  }
});
for (const event of ["timeupdate", "seeking", "ended", "loadedmetadata", "emptied"]) {
  $.player.addEventListener(event, () => {
    if (!["recording", "requesting"].includes(state.mode)) updatePlayback();
  });
}
for (const event of ["play", "pause", "ended"]) {
  $.player.addEventListener(event, () => {
    const playing = !$.player.paused && !$.player.ended;
    const label = t(playing ? "暂停" : "播放");
    $.playIcon.dataset.icon = playing ? "pause" : "play";
    $.play.title = label;
    $.play.setAttribute("aria-label", label);
  });
}
$.seek.addEventListener("input", () => {
  if (state.audio) {
    if (!Number.isFinite($.player.duration)) return;
    $.player.currentTime = Number($.seek.value);
    updatePlayback();
  }
});
$.compare.addEventListener("click", () => void compare());
$.dismissNotice.addEventListener("click", clearNotice);
$.showChanges.addEventListener("change", renderResults);

function copyWithSelection(text, parent) {
  const textarea = document.createElement("textarea");
  const previousFocus = document.activeElement;
  textarea.className = "clipboard-helper";
  textarea.readOnly = true;
  textarea.value = text;
  // Content outside an open modal is inert and cannot hold the copy selection.
  parent.append(textarea);
  textarea.focus({ preventScroll: true });
  textarea.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
    previousFocus?.focus({ preventScroll: true });
  }
}

async function copyResult(text, dialog = null) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    if (dialog && !dialog.open) return false;
    if (!copyWithSelection(text, dialog || document.body)) {
      if (dialog) {
        $.quickFeedback.textContent = t("复制失败，按 Ctrl+C 复制。");
        $.quickText.focus();
        $.quickText.select();
      } else {
        notice("无法写入剪贴板，请选中文字复制。");
      }
      return false;
    }
  }
  toast("已复制");
  return true;
}

for (const [route, panel] of Object.entries(panels)) {
  panel.copy.addEventListener("click", () =>
    void copyResult(route === "reference" ? state.reference : state.results?.[route]?.text));
}
$.copyVoice.addEventListener("click", () => void copyResult(state.voice[state.workspace]?.text));

let dragDepth = 0;
document.addEventListener("dragenter", event => {
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  dragDepth++;
  $.audioPanel.classList.toggle("is-dragging", state.mode === "idle");
});
document.addEventListener("dragover", event => {
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = state.mode === "idle" ? "copy" : "none";
});
document.addEventListener("dragleave", event => {
  if (!event.dataTransfer?.types.includes("Files")) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) $.audioPanel.classList.remove("is-dragging");
});
document.addEventListener("drop", event => {
  if (!event.dataTransfer?.files.length) {
    if (!event.target.closest("input, textarea")) event.preventDefault();
    return;
  }
  event.preventDefault();
  dragDepth = 0;
  $.audioPanel.classList.remove("is-dragging");
  if (state.mode === "idle" && !document.querySelector("dialog[open]") && event.dataTransfer.files[0]) {
    if (state.workspace === "usage" || state.workspace === "dictionary") switchWorkspace("dictate");
    void loadAudio(event.dataTransfer.files[0]);
  }
});
function desktopActivity(active, keepalive = false) {
  void fetch("/api/window", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ client: state.desktopWindowId, active }),
    keepalive
  }).catch(() => {});
}

function registerDesktopWindow() {
  state.desktopWindowId = crypto.randomUUID();
  desktopActivity(true);
  setInterval(() => desktopActivity(true), 20000);
  window.addEventListener("pageshow", () => desktopActivity(true));
}

window.addEventListener("pagehide", () => {
  if (state.desktopWindowId) desktopActivity(false, true);
  clearInterval(state.recordTimer);
  if (state.pendingMic) state.pendingMic.cancelled = true;
  state.pendingMic = null;
  state.recorder?.cancel();
  state.recorder = null;
  if (state.captureTask?.native) void window.pywebview.api.voice_cancel(state.captureTask.id).catch(() => {});
  releaseNativeAudio();
  cancelKeyTest();
  $.apiKey.value = "";
  updateApiStatus();
  updateSettings();
});

applyTheme();
drawWave();
syncComparisonMode();
renderResults();
const providerSettings = initPreferences($, () => {
  if (state.mode === "idle") restoreAudioView();
  updateApiStatus();
  switchWorkspace(state.workspace);
  renderResults();
  if ($.settings.open) updateSettings();
}, (provider, role) => provider === "deepseek" ? { models: deepseek.status.models, synced: true } : {
  models: state.openaiModelCatalog.choices[role] || [],
  synced: state.openaiModelCatalog.synced
}, settings => {
  state.dictationProvider = settings.provider;
  updateApiStatus();
  if (settings.provider === "openai" && state.models && state.models.direct !== settings.model) {
    state.models.direct = settings.model;
    $["model-direct"].value = settings.model;
    renderResults();
  }
});
switchWorkspace(state.workspace);
void fetchStatus();
initUpdater(() => state.mode === "idle" && !state.translationProbe && !state.credentialBusy &&
  !state.keyTestRequest && !$.settings.open && !$.quickResult.open && !$.referenceDialog.open,
  message => notice(message));
function initWindowChrome() {
  if (!window.pywebview?.api || !$.windowControls.hidden) return;
  $.windowControls.hidden = false;
  document.querySelector(".window-drag").hidden = false;
  let pending = false;
  const maximize = $.windowControls.querySelector('[data-window-action="maximize"]');
  window.updateWindowChrome = maximized => {
    const label = t(maximized ? "还原" : "最大化");
    maximize.querySelector(".caption-glyph").dataset.restorable = String(maximized);
    maximize.setAttribute("aria-label", label);
    maximize.title = label;
  };
  for (const button of $.windowControls.querySelectorAll("[data-window-action]")) {
    button.addEventListener("click", async () => {
      if (pending) return;
      pending = true;
      try {
        const maximized = await window.pywebview.api.window_action(button.dataset.windowAction);
        if (typeof maximized === "boolean") window.updateWindowChrome(maximized);
      } finally {
        pending = false;
      }
    });
  }
}
window.addEventListener("pywebviewready", initWindowChrome);
initWindowChrome();
