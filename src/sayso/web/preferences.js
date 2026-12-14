import { TRANSLATION_LANGUAGES } from "/languages.js";
import { setLocale, t, translateStatic } from "/i18n.js";

const defaults = {
  contextMethod: "caret",
  polish: "simple",
  comparisonMode: "",
  deepseekModel: "deepseek-flash",
  language: "zh-CN",
  variant: "",
  targets: ["en-US"],
  target: "en-US",
  microphone: "",
  sound: false,
  mute: false,
  shortcuts: {
    dictate: [["AltRight"]],
    translate: [["AltRight", "ControlLeft"]],
    ask: [["AltRight", "Space"]],
    context: [["AltRight", "KeyR"]]
  }
};

let windows = { available: false, canMute: false, startup: false };
let fixture = false;
let capturing = null;
let savingShortcuts = false;
let interactionContext;
let micDevices = [];
let currentTab = "shortcuts";
let apiPending = false;
let polling = false;
let dialogs;
let loadReplyModes;
let selectionTranslation;
let dictationSettings;
let unreadablePreferences;
let windowsRetry;
let deviceRequest = 0;
const keyNames = {
  AltLeft: "Left Alt", AltRight: "Right Alt", ControlLeft: "Left Ctrl", ControlRight: "Right Ctrl",
  ShiftLeft: "Left Shift", ShiftRight: "Right Shift", MetaLeft: "Left Win", MetaRight: "Right Win",
  Space: "Space", Backquote: "Backtick", BracketLeft: "[", BracketRight: "]",
  Comma: ",", Period: ".", Slash: "/", Backslash: "\\", Semicolon: ";",
  Quote: "'", Minus: "-", Equal: "=", ArrowUp: "↑", ArrowDown: "↓", ArrowLeft: "←", ArrowRight: "→",
  Home: "Home", End: "End", Insert: "Insert", Delete: "Delete", PageUp: "Page Up", PageDown: "Page Down",
  NumpadEnter: "Num Enter", NumpadAdd: "Num +", NumpadSubtract: "Num -", NumpadMultiply: "Num *",
  NumpadDivide: "Num /", NumpadDecimal: "Num .", Pause: "Pause", PrintScreen: "Print Screen",
  CapsLock: "Caps Lock", NumLock: "Num Lock", ScrollLock: "Scroll Lock", ContextMenu: "Menu",
  IntlBackslash: "Intl \\", Enter: "Enter", Backspace: "Backspace", Tab: "Tab"
};
const variantChoices = [
  { id: "", zh: "自动", en: "Automatic" },
  { id: "简体中文（中国大陆）", zh: "简体中文（中国大陆）", en: "Simplified Chinese (Mainland China)" },
  { id: "English (United States)", zh: "英语（美国）", en: "English (United States)" },
  { id: "English (United Kingdom)", zh: "英语（英国）", en: "English (United Kingdom)" },
  { id: "Portuguese (Brazil)", zh: "葡萄牙语（巴西）", en: "Portuguese (Brazil)" },
  { id: "Portuguese (Portugal)", zh: "葡萄牙语（葡萄牙）", en: "Portuguese (Portugal)" }
];
const stored = loadPreferences();
export const prefs = { ...defaults, ...stored, shortcuts: loadShortcuts(stored.shortcuts) };
prefs.targets = Array.isArray(prefs.targets)
  ? [...new Set(prefs.targets.filter(id => TRANSLATION_LANGUAGES.some(item => item.id === id)))].slice(0, 3)
  : [];
if (!prefs.targets.length) prefs.targets = [...defaults.targets];
if (!prefs.targets.includes(prefs.target)) prefs.target = prefs.targets[0];
if (!["zh-CN", "en"].includes(prefs.language)) prefs.language = defaults.language;
if (typeof prefs.microphone !== "string") prefs.microphone = "";
prefs.sound = prefs.sound === true;
prefs.mute = prefs.mute === true;
if (!variantChoices.some(item => item.id === prefs.variant)) prefs.variant = defaults.variant;

function loadPreferences() {
  let raw;
  try {
    raw = localStorage.getItem("shenggao-preferences");
    const parsed = JSON.parse(raw || "{}");
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
  } catch { /* Keep invalid data for recovery before the next successful save. */ }
  unreadablePreferences = raw;
  return {};
}

function loadShortcuts(saved) {
  const shortcuts = {};
  const used = new Set();
  const fallback = [];
  function register(mode, binding) {
    if (!Array.isArray(binding) || !binding.length || binding.length > 5 ||
        new Set(binding).size !== binding.length || !binding.every(supportedKey)) return;
    const key = chordKey(binding);
    if (used.has(key) || shortcuts[mode].length >= 12) return;
    shortcuts[mode].push(binding);
    used.add(key);
  }
  for (const mode of Object.keys(defaults.shortcuts)) {
    shortcuts[mode] = [];
    const entries = saved?.[mode];
    if (Array.isArray(entries)) {
      for (const binding of entries) register(mode, binding);
      // An intentionally empty list means that shortcut was disabled.
      if (!entries.length || shortcuts[mode].length) continue;
    }
    fallback.push(mode);
  }
  const legacy = saved?.["selection-translate"];
  if (Array.isArray(legacy)) {
    for (const binding of legacy) {
      if (Array.isArray(binding) && binding.every(supportedKey) && chordKey(binding) !== "AltRight|KeyT")
        register("translate", binding);
    }
  }
  for (const mode of fallback) register(mode, defaults.shortcuts[mode][0]);
  return shortcuts;
}

export function remember() {
  try {
    if (unreadablePreferences) {
      localStorage.setItem("shenggao-preferences-recovery", unreadablePreferences);
      unreadablePreferences = null;
    }
    localStorage.setItem("shenggao-preferences", JSON.stringify(prefs));
    return true;
  } catch {
    window.dispatchEvent(new Event("sayso-storage-error"));
    return false;
  }
}

export function savePreferences(changes) {
  const previous = Object.fromEntries(Object.keys(changes).map(key => [key, prefs[key]]));
  Object.assign(prefs, changes);
  if (remember()) return true;
  Object.assign(prefs, previous);
  return false;
}

export function selectedTarget() {
  return TRANSLATION_LANGUAGES.find(item => item.id === prefs.target)?.en || "English (United States)";
}

function option(value, label) {
  const element = document.createElement("option");
  element.value = value;
  element.textContent = label;
  return element;
}

function showTargets() {
  const languageName = prefs.language === "en" ? "en" : "zh";
  const focusTarget = document.activeElement?.dataset.target;
  dialogs.targetCount.textContent = t("最多选择 3 种");
  dialogs.targetList.replaceChildren(...TRANSLATION_LANGUAGES.map(lang => {
    const label = document.createElement("label");
    const checkbox = document.createElement("input");
    const text = document.createElement("span");
    checkbox.type = "checkbox";
    checkbox.dataset.target = lang.id;
    checkbox.value = lang.id;
    checkbox.checked = prefs.targets.includes(lang.id);
    checkbox.disabled = checkbox.checked ? prefs.targets.length === 1 : prefs.targets.length >= 3;
    text.textContent = lang[languageName];
    label.append(checkbox, text);
    checkbox.addEventListener("change", () => {
      const targets = checkbox.checked ? [...prefs.targets, lang.id] : prefs.targets.filter(value => value !== lang.id);
      savePreferences({ targets, target: targets.includes(prefs.target) ? prefs.target : targets[0] });
      showTargets();
    });
    return label;
  }));
  const targetChoices = prefs.targets.map(id => TRANSLATION_LANGUAGES.find(item => item.id === id));
  dialogs.activeTarget.replaceChildren(...targetChoices.map(lang => option(lang.id, lang[languageName])));
  dialogs.activeTarget.value = prefs.target;
  if (focusTarget) dialogs.targetList.querySelector('[data-target="' + focusTarget + '"]:enabled')?.focus();
}

function showVariants() {
  const languageName = prefs.language === "en" ? "en" : "zh";
  dialogs.languageVariant.replaceChildren(...variantChoices.map(item => option(item.id, item[languageName])));
  dialogs.languageVariant.value = prefs.variant;
}

function keyLabel(code) {
  return keyNames[code] || code.replace(/^(Key|Digit)/, "");
}

function keycaps(codes) {
  return codes.map(code => {
    const key = document.createElement("kbd");
    key.textContent = keyLabel(code);
    return key;
  });
}

const shortcutCaptions = {
  dictate: "口述", translate: "翻译", ask: "随便问", context: "上下文回复"
};

function renderShortcutSummary() {
  const rows = Object.entries(shortcutCaptions).map(([mode, caption]) => {
    const row = document.createElement("div");
    row.className = "shortcut-entry";
    row.dataset.shortcutMode = mode;
    const label = document.createElement("div");
    label.className = "shortcut-caption";
    label.textContent = t(caption);
    const bindings = document.createElement("div");
    bindings.className = "shortcut-bindings";
    for (const binding of prefs.shortcuts[mode]) {
      const combo = document.createElement("span");
      combo.className = "shortcut-combo";
      combo.setAttribute("role", "group");
      combo.setAttribute("aria-label", binding.map(keyLabel).join(" + "));
      combo.append(...keycaps(binding));
      bindings.append(combo);
    }
    if (!bindings.childElementCount) bindings.textContent = t("未设置");
    row.append(label, bindings);
    return row;
  });
  dialogs.inspectorShortcuts.replaceChildren(...rows);
}

function shortcutButton(text, handler, extra = "plain") {
  const button = document.createElement("button");
  button.className = "button " + extra;
  button.type = "button";
  button.textContent = t(text);
  button.addEventListener("click", handler);
  return button;
}

function renderShortcuts() {
  renderShortcutSummary();
  const lists = {
    dictate: dialogs.shortcutsDictate,
    translate: dialogs.shortcutsTranslate,
    ask: dialogs.shortcutsAsk,
    context: dialogs.shortcutsContext
  };
  for (const [mode, list] of Object.entries(lists)) {
    list.replaceChildren();
    for (const [index, binding] of prefs.shortcuts[mode].entries()) {
      const group = document.createElement("div");
      group.className = "binding";
      group.append(...keycaps(binding));
      const remove = shortcutButton("×", () => {
        void saveShortcuts(mode, prefs.shortcuts[mode].filter((_, candidate) => candidate !== index));
      }, "plain remove-binding");
      remove.disabled = savingShortcuts;
      remove.title = t("移除快捷键");
      remove.setAttribute("aria-label", t("移除快捷键") + " " + binding.map(keyLabel).join(" + "));
      group.append(remove);
      list.append(group);
    }
    const add = shortcutButton("添加快捷键", event => {
      if (capturing) return;
      capturing = { mode, codes: [], button: event.currentTarget };
      event.currentTarget.textContent = t("按下组合键");
      event.currentTarget.classList.add("is-capturing");
      dialogs.shortcutFeedback.textContent = t("按下组合键");
    });
    add.setAttribute("aria-label", t("添加快捷键") + " " + t(shortcutCaptions[mode]));
    add.disabled = savingShortcuts || prefs.shortcuts[mode].length >= 4;
    list.append(add);
  }
}

function chordKey(codes) { return [...codes].sort().join("|"); }

async function saveShortcuts(mode, bindings) {
  if (savingShortcuts) return;
  savingShortcuts = true;
  const updated = { ...prefs.shortcuts, [mode]: bindings };
  renderShortcuts();
  try {
    if (windows.available) await callWindows({ action: "shortcuts", bindings: updated });
    if (!savePreferences({ shortcuts: updated })) {
      if (windows.available) await callWindows({ action: "shortcuts", bindings: prefs.shortcuts });
      throw new Error(t("快捷键未能保存"));
    }
    dialogs.shortcutFeedback.textContent = t("已保存快捷键");
  } catch (error) {
    dialogs.shortcutFeedback.textContent = error.message || t("快捷键未能保存");
  } finally {
    savingShortcuts = false;
    renderShortcuts();
    if (dialogs.settings.open && currentTab === "shortcuts")
      document.querySelector(`#shortcuts${mode[0].toUpperCase() + mode.slice(1)} > button:enabled`)?.focus();
  }
}

function supportedKey(code) {
  return typeof code === "string" && (Object.hasOwn(keyNames, code) ||
    /^(Key[A-Z]|Digit[0-9]|F([1-9]|1[0-9]|2[0-4])|Numpad[0-9])$/.test(code));
}

function endCapture() {
  if (!capturing) return;
  const button = capturing.button;
  capturing = null;
  button.classList.remove("is-capturing");
  button.textContent = t("添加快捷键");
  dialogs.shortcutFeedback.textContent = "";
}

function captureDown(event) {
  if (!capturing) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  if (event.code === "Escape") {
    endCapture();
    return;
  }
  if (!supportedKey(event.code) || capturing.codes.includes(event.code) || capturing.codes.length >= 5) return;
  capturing.codes.push(event.code);
  capturing.button.textContent = capturing.codes.map(keyLabel).join(" + ");
}

function captureUp(event) {
  if (!capturing || !capturing.codes.includes(event.code)) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  const { mode, codes } = capturing;
  endCapture();
  if (Object.values(prefs.shortcuts).flat().some(binding => chordKey(binding) === chordKey(codes))) {
    dialogs.shortcutFeedback.textContent = t("快捷键已被使用");
    return;
  }
  void saveShortcuts(mode, [...prefs.shortcuts[mode], codes]);
}

async function callWindows(action) {
  const response = await fetch("/api/windows", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(action)
  });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || t("Windows 服务暂不可用"));
  return data;
}

function renderWindows() {
  dialogs.startupApp.checked = !!windows.startup;
  dialogs.startupApp.disabled = !windows.available || apiPending;
  dialogs.muteDuringRecording.checked = !!prefs.mute;
  dialogs.muteDuringRecording.disabled = !windows.canMute || fixture;
  dialogs.startupFeedback.textContent = !windows.available
    ? t(fixture ? "演示模式不会修改 Windows 设置" : "Windows 服务暂不可用") : "";
  dialogs.soundFeedback.textContent = !windows.canMute && windows.available ? t("需要安装 Windows 音频组件") : "";
}

async function getWindowsState() {
  try {
    const response = await fetch("/api/windows", { cache: "no-store" });
    if (!response.ok) throw new Error();
    const data = await response.json();
    windows = data.capabilities ? { ...data.capabilities, ...data } : data;
    if (windows.available) await callWindows({ action: "shortcuts", bindings: prefs.shortcuts });
    dialogs.shortcutFeedback.textContent = "";
  } catch {
    dialogs.shortcutFeedback.textContent = t("无法启用 Windows 全局快捷键。");
    renderWindows();
    return false;
  }
  renderWindows();
  return true;
}

async function refreshMicrophones(requestAccess = false) {
  const request = ++deviceRequest;
  if (requestAccess) dialogs.refreshMicrophones.disabled = true;
  try {
    if (requestAccess) {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach(track => track.stop());
    }
    const devices = await navigator.mediaDevices.enumerateDevices();
    if (request !== deviceRequest) return;
    micDevices = devices.filter(item => item.kind === "audioinput" && item.deviceId && item.deviceId !== "default");
    renderMicrophones();
    if (micDevices.length) dialogs.soundFeedback.textContent = "";
    if (requestAccess && !micDevices.length) dialogs.soundFeedback.textContent = t("无法读取麦克风设备");
  } catch (error) {
    if (requestAccess && request === deviceRequest) dialogs.soundFeedback.textContent = t(error.name === "NotAllowedError" ? "浏览器未授权麦克风" : "无法读取麦克风设备");
  } finally {
    if (requestAccess) dialogs.refreshMicrophones.disabled = false;
  }
}

function renderMicrophones() {
  const options = [option("", t("系统默认"))];
  if (prefs.microphone && !micDevices.some(item => item.deviceId === prefs.microphone)) {
    options.push(option(prefs.microphone, t("当前设备不可用")));
  }
  for (const [index, item] of micDevices.entries()) options.push(option(item.deviceId, item.label || t("麦克风") + " " + (index + 1)));
  dialogs.microphone.replaceChildren(...options);
  dialogs.microphone.value = prefs.microphone;
}

function revealTab(id, focus = false) {
  if (currentTab !== id) dialogs.settings.querySelector(".preferences-content").scrollTop = 0;
  currentTab = id;
  if (id !== "shortcuts") endCapture();
  for (const tab of dialogs.settings.querySelectorAll("[data-settings-tab]")) {
    const active = tab.dataset.settingsTab === id;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
    if (active && focus) tab.focus();
  }
  if (id === "sound") void refreshMicrophones();
  if (id === "reply") void loadReplyModes();
  if (id === "selection-translation") void selectionTranslation.load();
  if (id === "general") void dictationSettings.load();
}

export function openPreferenceTab(tab) { revealTab(tab || currentTab); }

export async function muteForRecording(active) {
  if (!windows.canMute || fixture || (active && !prefs.mute)) return false;
  try {
    await callWindows({ action: "recording", active, mute: prefs.mute });
    return true;
  } catch {
    return false;
  }
}

export function releaseNativeAudio() {
  if (!windows.canMute || fixture) return;
  void fetch("/api/windows", {
    method: "POST", headers: { "Content-Type": "application/json" }, keepalive: true,
    body: JSON.stringify({ action: "recording", active: false, mute: false })
  }).catch(() => {});
}

export function soundCue(isStart) {
  if (!prefs.sound) return;
  try {
    interactionContext ||= new AudioContext();
    void interactionContext.resume().then(() => {
      const oscillator = interactionContext.createOscillator();
      const volume = interactionContext.createGain();
      const at = interactionContext.currentTime;
      oscillator.frequency.setValueAtTime(isStart ? 620 : 480, at);
      oscillator.frequency.exponentialRampToValueAtTime(isStart ? 820 : 360, at + 0.085);
      volume.gain.setValueAtTime(0.001, at);
      volume.gain.exponentialRampToValueAtTime(0.045, at + 0.018);
      volume.gain.exponentialRampToValueAtTime(0.001, at + 0.12);
      oscillator.connect(volume).connect(interactionContext.destination);
      oscillator.start(at);
      oscillator.stop(at + 0.125);
    }).catch(() => {});
  } catch {}
}

function bindReplyPrompts() {
  const mode = document.getElementById("replyPromptMode");
  const prompt = document.getElementById("replyPrompt");
  const save = document.getElementById("saveReplyPrompt");
  const feedback = document.getElementById("replyPromptFeedback");
  const drafts = new Map();
  let saved;
  let pending = false;

  function updateControls() {
    mode.disabled = prompt.disabled = !saved || pending;
    save.disabled = prompt.disabled || !prompt.value.trim() || prompt.value.trim() === saved.prompts[mode.value];
  }

  function showPrompt() {
    prompt.value = drafts.get(mode.value) ?? saved.prompts[mode.value];
    updateControls();
  }

  mode.addEventListener("change", () => {
    feedback.textContent = "";
    showPrompt();
  });

  prompt.addEventListener("input", () => {
    feedback.textContent = "";
    if (prompt.value === saved.prompts[mode.value]) drafts.delete(mode.value);
    else drafts.set(mode.value, prompt.value);
    updateControls();
  });

  save.addEventListener("click", async () => {
    const selected = mode.value;
    pending = true;
    feedback.textContent = "";
    updateControls();
    try {
      const response = await fetch("/api/reply-modes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: selected, prompt: prompt.value })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      saved = data;
      drafts.delete(selected);
      feedback.textContent = t("提示词已保存。");
      showPrompt();
    } catch (error) {
      feedback.textContent = t(error.message?.startsWith("提示词") ? error.message : "无法保存提示词，请重试。");
    } finally {
      pending = false;
      updateControls();
    }
  });

  return async () => {
    if (pending) return;
    pending = true;
    feedback.textContent = "";
    updateControls();
    try {
      const response = await fetch("/api/reply-modes", { cache: "no-store" });
      if (!response.ok) throw new Error();
      saved = await response.json();
      for (const option of mode.options) option.textContent = t(option.dataset.label);
      mode.value = saved.mode;
      showPrompt();
    } catch {
      feedback.textContent = t("无法读取回复模式，请重试。");
    } finally {
      pending = false;
      updateControls();
    }
  };
}

function bindProviderSettings(prefix, path, getCatalog, loadError, saveError, onSaved) {
  const provider = dialogs[prefix + "Provider"];
  const model = dialogs[prefix + "Model"];
  const target = dialogs[prefix + "Target"];
  const feedback = dialogs[prefix + "Feedback"];
  const targetNames = { "en-US": "English (United States)", "en-GB": "English (United Kingdom)" };
  let saved = null;
  let pending = false;
  let issue = "";

  function render() {
    const catalog = getCatalog(saved?.provider || provider.value);
    if (target) {
      const displayLanguage = prefs.language === "en" ? "en" : "zh";
      target.replaceChildren(...TRANSLATION_LANGUAGES.map(language =>
        option(targetNames[language.id] || language.en, language[displayLanguage])));
      if (saved) target.value = saved.target;
      target.disabled = pending || !saved;
    }
    model.replaceChildren(...catalog.models.map(name => option(name, name)));
    if (!catalog.models.length) {
      model.add(option("", t(catalog.synced ? "无可用模型" : "测试连接以获取模型")));
    }
    if (saved) {
      provider.value = saved.provider;
      if (catalog.models.includes(saved.model)) model.value = saved.model;
    }
    provider.disabled = pending || !saved;
    model.disabled = pending || !saved || !catalog.models.length;
    feedback.textContent = t(issue);
  }

  async function request(update = null) {
    if (pending) return;
    pending = true;
    provider.disabled = model.disabled = true;
    if (target) target.disabled = true;
    feedback.textContent = issue = "";
    try {
      const response = await fetch(path, update ? {
        method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
        body: JSON.stringify(update)
      } : { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) {
        issue = typeof data.error === "string" ? data.error : "";
        throw new Error();
      }
      saved = data;
      onSaved?.(saved);
    } catch {
      issue ||= update ? saveError : loadError;
    } finally {
      pending = false;
      render();
    }
  }

  provider.addEventListener("change", () => void request({ provider: provider.value }));
  model.addEventListener("change", () => void request({ model: model.value }));
  target?.addEventListener("change", () => void request({ target: target.value }));
  return { load: request, render };
}

export function initPreferences(elements, onLocale, getCatalog, onDictationSaved) {
  dialogs = elements;
  loadReplyModes = bindReplyPrompts();
  selectionTranslation = bindProviderSettings(
    "selectionTranslation", "/api/selection-translation/settings", provider => getCatalog(provider, "translate"),
    "无法读取划词翻译设置。", "划词翻译设置未保存。"
  );
  dictationSettings = bindProviderSettings(
    "dictation", "/api/dictation/settings", provider => getCatalog(provider, "direct"),
    "无法读取口述设置。", "口述设置未保存。", onDictationSaved
  );
  const method = document.getElementById("contextMethod");
  if (!["caret", "mouse", "window"].includes(prefs.contextMethod)) prefs.contextMethod = "caret";
  method.value = prefs.contextMethod;
  function bindChoice(element, name) {
    element.addEventListener("change", () => {
      if (!savePreferences({ [name]: element.value })) element.value = prefs[name];
    });
  }
  bindChoice(method, "contextMethod");
  const polish = document.getElementById("polishStrength");
  if (![...polish.options].some(option => option.value === prefs.polish)) prefs.polish = defaults.polish;
  polish.value = prefs.polish;
  bindChoice(polish, "polish");
  setLocale(prefs.language);
  dialogs.uiLanguage.value = prefs.language;
  dialogs.interactionSound.checked = !!prefs.sound;
  showTargets();
  showVariants();
  renderShortcuts();
  renderWindows();
  renderMicrophones();
  translateStatic();
  const tabs = [...dialogs.settings.querySelectorAll("[data-settings-tab]")];
  const compactSettings = matchMedia("(max-width: 640px)");
  function updateTabDirection() {
    dialogs.settings.querySelector('[role="tablist"]').setAttribute(
      "aria-orientation", compactSettings.matches ? "horizontal" : "vertical"
    );
  }
  updateTabDirection();
  compactSettings.addEventListener("change", updateTabDirection);
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => revealTab(tab.dataset.settingsTab, true));
    tab.addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const targetIndex = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 :
        (index + (["ArrowLeft", "ArrowUp"].includes(event.key) ? -1 : 1) *
          (compactSettings.matches && ["ArrowUp", "ArrowDown"].includes(event.key) ? 4 : 1) + tabs.length) % tabs.length;
      revealTab(tabs[targetIndex].dataset.settingsTab, true);
    });
  });
  document.addEventListener("keydown", captureDown, true);
  document.addEventListener("keyup", captureUp, true);
  // Native select menus can truncate long device names and model identifiers.
  const showFullOption = event => {
    const select = event.target;
    if (select instanceof HTMLSelectElement) select.title = select.selectedOptions[0]?.label || "";
  };
  for (const event of ["pointerover", "focusin", "change"]) document.addEventListener(event, showFullOption);
  dialogs.settings.addEventListener("pointerdown", event => {
    if (capturing && !capturing.button.contains(event.target)) endCapture();
  });
  dialogs.settings.addEventListener("close", endCapture);
  window.addEventListener("blur", endCapture);
  dialogs.uiLanguage.addEventListener("change", () => {
    if (!savePreferences({language: dialogs.uiLanguage.value})) {
      dialogs.uiLanguage.value = prefs.language;
      return;
    }
    setLocale(prefs.language);
    translateStatic();
    renderShortcuts();
    showTargets();
    showVariants();
    selectionTranslation.render();
    dictationSettings.render();
    renderWindows();
    renderMicrophones();
    onLocale();
  });
  bindChoice(dialogs.languageVariant, "variant");
  bindChoice(dialogs.activeTarget, "target");
  bindChoice(dialogs.microphone, "microphone");
  dialogs.refreshMicrophones.addEventListener("click", () => void refreshMicrophones(true));
  navigator.mediaDevices?.addEventListener("devicechange", () => void refreshMicrophones());
  dialogs.interactionSound.addEventListener("change", () => {
    if (!savePreferences({sound: dialogs.interactionSound.checked})) dialogs.interactionSound.checked = prefs.sound;
    if (prefs.sound) soundCue(true);
  });
  dialogs.muteDuringRecording.addEventListener("change", () => {
    if (!savePreferences({mute: dialogs.muteDuringRecording.checked})) dialogs.muteDuringRecording.checked = prefs.mute;
  });
  dialogs.startupApp.addEventListener("change", async () => {
    const intended = dialogs.startupApp.checked;
    apiPending = true;
    dialogs.startupApp.disabled = true;
    try {
      const data = await callWindows({ action: "startup", enabled: intended });
      windows.startup = data.startup ?? intended;
      dialogs.startupFeedback.textContent = "";
    } catch (error) {
      dialogs.startupFeedback.textContent = error.message || t("无法更新开机启动设置");
    } finally {
      apiPending = false;
      dialogs.startupApp.checked = !!windows.startup;
      dialogs.startupApp.disabled = !windows.available;
    }
  });
  return { loadDictation: dictationSettings.load };
}

export async function initWindows(demo, onHotkey, attempt = 0) {
  fixture = demo;
  if (polling) return;
  clearTimeout(windowsRetry);
  if (!await getWindowsState()) {
    const backoff = Math.min(attempt, 5);
    windowsRetry = setTimeout(() => initWindows(demo, onHotkey, backoff + 1), 1000 * 2 ** backoff);
    return;
  }
  if (!windows.available || polling) return;
  polling = true;
  const poll = async () => {
    let delay = 0;
    try {
      const response = await fetch("/api/windows/events", { cache: "no-store" });
      if (!response.ok) throw new Error();
      const { events = [], needsRegistration } = await response.json();
      if (needsRegistration && !savingShortcuts) await getWindowsState();
      if (!events.length) delay = 60;
      for (const [index, event] of events.entries()) {
        const dismissesMenu = ["escape", "reply-modes-release", "reply-modes-cancel"].includes(event.mode);
        if (dismissesMenu || (!dialogs.settings.open && !dialogs.referenceDialog.open)) {
          const alreadyReleased = event.mode === "reply-modes" &&
            events.slice(index + 1).some(next => next.mode === "reply-modes-release");
          await onHotkey(event.mode, event.anchor, alreadyReleased);
        }
      }
    } catch {
      delay = 400;
    }
    if (polling) setTimeout(poll, delay);
  };
  window.addEventListener("pagehide", () => { polling = false; }, {once: true});
  void poll();
}
