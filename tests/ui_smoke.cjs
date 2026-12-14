// Optional, offline browser integration tests. Run with Node and Playwright.
// Never attach to an existing app. Only use a new loopback --fixture service.
const { spawn } = require("node:child_process");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

async function launch() {
  const env = { ...process.env };
  delete env.OPENAI_API_KEY;
  delete env.DEEPSEEK_API_KEY;
  const service = spawn(process.env.SAYSO_PYTHON || "python",
    ["-B", "-X", "utf8", "src/sayso/server.py", "--no-window", "--port", "0", "--fixture"],
    { cwd: path.resolve(__dirname, ".."), env, stdio: ["ignore", "pipe", "inherit"], windowsHide: true });
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error("Fixture startup timed out")), 15000);
      service.once("error", reject);
      service.once("exit", code => { clearTimeout(timer); reject(Error("Fixture exited: " + code)); });
      service.stdout.once("data", line => { clearTimeout(timer); resolve(line.toString().trim()); });
    });
    assert.match(url, /^http:\/\/127\.0\.0\.1:\d+\/$/);
    browser = await chromium.launch({
      executablePath: process.env.SAYSO_CHROMIUM || undefined,
      args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-background-networking"],
    });
    const page = await browser.newPage({ viewport: { width: 1160, height: 780 }, reducedMotion: "reduce" });
    const errors = [];
    page.setDefaultTimeout(7000);
    page.on("pageerror", err => { errors.push(err.message); console.error(err.message); });
    await page.goto(url);
    assert.equal(await page.evaluate(() => fetch("/api/status").then(r => r.json()).then(s => s.fixture)), true);
    await page.waitForSelector('#apiStatus[data-state="fixture"]');
    await usage(page);
    await dictionary(page);
    await preferences(page);
    await audio(page);
    await failureRecovery(page);
    await layout(page);
    assert.deepEqual(errors, []);
    console.log("All offline UI checks passed.");
  } finally {
    await browser?.close();
    service.kill();
  }
}

async function usage(page) {
  const active = '#usageCalendar button[aria-pressed=true]';
  await page.waitForSelector(active);
  const day = () => page.getAttribute(active, "data-day");
  const today = await day();
  await page.locator(active).press("Home");
  assert.notEqual(await day(), today);
  await page.locator(active).press("End");
  assert.equal(await day(), today);
  await page.locator(active).press("ArrowLeft");
  const previous = await day();
  await page.route("**/api/usage", route => route.fulfill({ status: 503, json: { error: true } }), { times: 1 });
  await page.click('[data-mode="usage"]');
  await page.waitForSelector("#usageRetry");
  assert.equal(await day(), previous);
  await page.click("#usageRetry");
  await page.waitForSelector("#usageRetry", { state: "hidden" });
  await page.click("#olderWeeks");
  assert.ok((await day()) < previous);
  await page.click("#usageToday");
  assert.equal(await day(), today);
  assert.equal(await page.locator("#newerWeeks").isDisabled(), true);
  console.log("Heatmap keyboard, paging, date selection and retry passed.");
}

async function dictionary(page) {
  await page.click('[data-mode="dictionary"]');
  const add = async value => {
    await page.fill("#dictionaryWord", value);
    await page.click("#dictionaryAdd");
  };
  const list = () => page.locator("#dictionaryList [data-dictionary-term]").allTextContents();
  await add("Sayso");
  await add("SAYSO");
  assert.deepEqual(await list(), ["Sayso"]);
  await add("字".repeat(65));
  assert.match(await page.textContent("#dictionaryFeedback"), /64/);
  await add("<b>plain</b>");
  assert.equal(await page.locator("#dictionaryList b").count(), 0);
  assert.equal(await page.evaluate(() => window.addDictationCorrection("宋运韬", true)), "saved");
  await page.fill("#dictionaryWord", "保留草稿");
  await page.getByRole("button", { name: "编辑词条 Sayso" }).click();
  await page.keyboard.press("Escape");
  assert.equal(await page.inputValue("#dictionaryWord"), "保留草稿");
  await page.getByRole("button", { name: "编辑词条 宋运韬" }).click();
  await add("宋运韬老师");
  assert.equal(await page.inputValue("#dictionaryWord"), "保留草稿");
  await page.click('#dictionaryFilter label:has([value=automatic])');
  assert.deepEqual(await list(), ["宋运韬老师"]);
  await page.getByRole("button", { name: "移除词条 宋运韬老师" }).click();
  assert.deepEqual(await list(), []);
  await page.click("#dictionaryRestore");
  assert.deepEqual(await list(), ["宋运韬老师"]);
  await page.click('#dictionaryFilter label:has([value=all])');
  await page.keyboard.press("Control+f");
  assert.equal(await page.evaluate(() => document.activeElement.id), "dictionarySearch");
  await page.fill("#dictionarySearch", "sAY");
  assert.deepEqual(await list(), ["Sayso"]);
  await page.fill("#dictionarySearch", "");
  await page.getByRole("button", { name: "移除词条 Sayso" }).click();
  await page.evaluate(() => window.addDictationCorrection("新词"));
  assert.equal(await page.isVisible("#dictionaryRestore"), false);
  await page.click("#dictionaryUndo");
  await page.reload();
  await page.click('[data-mode="dictionary"]');
  await page.click('#dictionaryFilter label:has([value=automatic])');
  assert.deepEqual(await list(), ["宋运韬老师"]);
  console.log("Dictionary normalization, edit, search, removal, undo and reload passed.");
}

async function preferences(page) {
  await page.click("#editShortcuts");
  await page.focus("#tab-shortcuts");
  await page.keyboard.press("ArrowDown");
  assert.equal(await page.evaluate(() => document.activeElement.id), "tab-language");
  await page.keyboard.press("End");
  assert.equal(await page.evaluate(() => document.activeElement.id), "tab-deepseek");
  await page.keyboard.press("Home");
  await page.click("#shortcutsAsk > button");
  await page.keyboard.press("F8");
  await page.waitForSelector("#shortcutsAsk kbd:text-is('F8')");
  await page.click("#shortcutsTranslate > button");
  await page.keyboard.press("F8");
  assert.match(await page.innerText("#shortcutFeedback"), /已被使用/);
  await page.click("#shortcutsTranslate > button");
  await page.keyboard.press("Escape");
  assert.ok(await page.isVisible("#settings"));
  await page.locator("#shortcutsAsk .remove-binding").last().click();
  assert.equal(await page.locator("#shortcutsAsk kbd:text-is('F8')").count(), 0);
  await page.selectOption("#contextMethod", "mouse");
  await page.click("#tab-general");
  await page.click('label:has([name="theme"][value="dark"])');
  assert.ok(await page.evaluate(() => document.documentElement.classList.contains("dark")));
  await page.waitForSelector("#dictationProvider:enabled");
  const original = await page.inputValue("#dictationProvider");
  await page.click("#tab-selection-translation");
  await page.waitForSelector("#selectionTranslationProvider:enabled");
  await page.selectOption("#selectionTranslationProvider", "deepseek");
  await page.waitForSelector("#selectionTranslationProvider:enabled");
  assert.equal(await page.inputValue("#selectionTranslationProvider"), "deepseek");
  await page.click("#tab-general");
  await page.waitForSelector("#dictationProvider:enabled");
  assert.equal(await page.inputValue("#dictationProvider"), original);
  await page.click("#tab-reply");
  await page.waitForSelector("#replyPrompt:enabled");
  await page.fill("#replyPrompt", "临时演示提示词");
  await page.click("#saveReplyPrompt");
  await page.waitForSelector("#replyPrompt:enabled");
  assert.match(await page.textContent("#replyPromptFeedback"), /已保存/);
  await page.click("#tab-sound");
  await page.click("#refreshMicrophones");
  await page.waitForSelector("#refreshMicrophones:enabled");
  await page.click("#finishSettings");
  await page.reload();
  await page.click("#openSettings");
  assert.equal(await page.inputValue("#contextMethod"), "mouse");
  assert.ok(await page.evaluate(() => document.documentElement.classList.contains("dark")));
  await page.click("#tab-reply");
  await page.waitForSelector("#replyPrompt:enabled");
  assert.equal(await page.inputValue("#replyPrompt"), "临时演示提示词");
  await page.keyboard.press("Escape");
  await page.click("#openSettings");
  assert.equal(await page.evaluate(() => document.activeElement.id), "tab-reply");
  await page.keyboard.press("Escape");
  console.log("Keyboard, hotkey conflicts, provider independence and saved settings passed.");
}

async function audio(page) {
  const messages = [], requests = [];
  page.on("request", req => {
    if (/api\/(voice|compare)$/.test(req.url())) requests.push(req.url().split("/").pop());
  });
  await page.addInitScript(() => {
    const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (...args) => {
      if (window.pauseMic) await new Promise(resolve => { window.allowMic = resolve; });
      const stream = await get(...args);
      window.audioTrack = stream.getTracks()[0];
      return stream;
    };
  });
  await page.route("**/api/windows", route => route.fulfill({ json: { available: true, canMute: false } }));
  await page.route("**/api/windows/events", route => route.fulfill({ json: { events: messages.splice(0) } }));
  await page.reload();
  await page.waitForSelector("#usageCalendar button");
  await page.click("[data-mode=dictate]");
  const idle = () => page.waitForSelector("#record[data-recording=false]:enabled");
  const recording = () => page.waitForSelector("#record[data-recording=true]");
  const released = async () => assert.equal(await page.evaluate(() => window.audioTrack.readyState), "ended");

  await page.click("#record");
  await recording();
  await page.evaluate(() => window.audioTrack.dispatchEvent(new Event("ended")));
  await idle();
  await released();
  assert.match(await page.innerText("#noticeText"), /中断/);
  assert.deepEqual(requests, []);
  console.log("Disconnected microphone released and controls reset.");

  await page.click("#record");
  await recording();
  await page.keyboard.press("Escape");
  await idle();
  await released();
  assert.deepEqual(requests, []);
  await page.evaluate(() => { window.pauseMic = true; });
  await page.click("#record");
  await page.waitForFunction(() => !!window.allowMic);
  await page.keyboard.press("Escape");
  await idle();
  await page.evaluate(() => {
    window.audioTrack = null;
    window.pauseMic = false;
    window.allowMic();
  });
  await page.waitForFunction(() => window.audioTrack?.readyState === "ended");
  await released();
  await idle();
  assert.deepEqual(requests, []);
  console.log("Esc during capture and late microphone access passed.");

  await page.click("#record");
  await recording();
  await page.waitForTimeout(950);
  await page.click("#record");
  await idle();
  await released();
  await page.waitForSelector("#compare:enabled");
  await page.click("#compare");
  await page.waitForSelector("[data-route=raw] .result-text:not(.empty)");
  await idle();
  await page.click("#openReference");
  await page.fill("#referenceText", "我的对照样本");
  await page.click("#referenceForm [type=submit]");
  const previous = () => page.evaluate(() => [
    document.querySelector("#player").src,
    document.querySelector("[data-route=raw] .result-text").innerText,
    document.querySelector("#referenceText").value,
  ]);
  const before = await previous();
  assert.ok(before[1].length > 1 && before[0].startsWith("blob:"));
  assert.deepEqual(requests, ["compare"]);
  messages.push({ mode: "dictate" });
  await recording();
  await page.waitForTimeout(680);
  messages.push({ mode: "dictate" });
  await page.waitForSelector("#quickResult[open]");
  await checkClipboardFallback(page);
  await idle();
  await released();
  await page.click("#openReference");
  assert.deepEqual(await previous(), before);
  await page.keyboard.press("Escape");
  assert.deepEqual(requests, ["compare", "voice"]);
  console.log("Manual recording and dictation shortcut preserved comparison and reference.");

  await page.locator("label:has(#showChanges)").click();
  await page.route("**/api/compare", route => route.abort(), { times: 1 });
  await page.click("#compare");
  await page.waitForSelector('#resultStatus[data-tone="error"]');
  assert.match(await page.innerText("#resultStatus"), /上次结果/);
  assert.equal(await page.isChecked("#showChanges"), true);
  assert.deepEqual(await previous(), before);
  await page.route("**/api/compare", route => route.fulfill({
    json: { raw: { text: "本轮原文" }, cascade: { error: "本轮失败" }, direct: { error: "本轮失败" } }
  }), { times: 1 });
  await page.click("#compare");
  await page.waitForSelector('[data-route="cascade"][data-state="error"]');
  assert.equal(await page.innerText('[data-route="raw"] .result-text'), "本轮原文");
  assert.equal(await page.innerText('[data-route="cascade"] .result-text'), "本轮失败");
  const submitted = requests.slice();
  console.log("Retries keep the prior comparison on failure and never mix partial results.");
  // Only advance the five-minute limit, preserving the real recorder lifecycle.
  await page.evaluate(() => {
    const timeout = window.setTimeout;
    window.setTimeout = (fn, time, ...args) => timeout(fn, time === 300000 ? 650 : time, ...args);
  });
  await page.click("#record");
  await recording();
  await idle();
  await released();
  assert.notEqual((await previous())[0], before[0]);
  assert.deepEqual(requests, submitted);
  for (const mode of ["translate", "ask"]) {
    await page.click("[data-mode=" + mode + "]");
    await page.click("#compare");
    await page.waitForSelector("#copyVoice:enabled");
    const previousText = await page.textContent("#voiceText");
    assert.ok(previousText.length > 1);
    await page.route("**/api/voice", route => route.fulfill({ status: 503, json: { error: "服务繁忙" } }), { times: 1 });
    await page.click("#compare");
    await page.waitForSelector('#voiceStatus[data-tone="error"]');
    assert.equal(await page.innerText("#voiceText"), previousText);
    assert.equal(await page.innerText("#noticeText"), "服务繁忙");
  }
  await page.click("#clearAudio");
  assert.ok(await page.isDisabled("#compare"));
  await page.unroute("**/api/windows/events");
  await page.unroute("**/api/windows");
  console.log("Accelerated 5-minute timer, voice translation and Q&A passed.");
  await importAudio(page);
}

async function checkClipboardFallback(page) {
  const expected = await page.inputValue("#quickText");
  assert.ok(expected);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: async () => { throw new DOMException("Denied"); } },
    });
    document.execCommand = action => {
      const { value, selectionStart, selectionEnd } = document.activeElement;
      window.fallbackText = value.slice(selectionStart, selectionEnd);
      return action === "copy" && window.acceptCopy;
    };
  });
  await page.click("#quickCopy");
  await page.waitForSelector("#quickFeedback");
  assert.match(await page.innerText("#quickFeedback"), /Ctrl\+C/);
  assert.equal(await page.evaluate(() => document.activeElement.id), "quickText");
  assert.equal(await page.evaluate(() => window.fallbackText), expected);
  await page.evaluate(() => { window.acceptCopy = true; });
  await page.click("#quickCopy");
  await page.waitForSelector("#quickResult[open]", { state: "detached" });
  await page.waitForFunction(() => document.querySelector("#quickText").value === "");
  assert.equal(await page.locator(".clipboard-helper").count(), 0);
  await page.evaluate(() => {
    delete navigator.clipboard;
    delete document.execCommand;
  });
  console.log("Clipboard denial, manual selection and successful retry verified without changing the clipboard.");
}

async function importAudio(page) {
  await page.click("[data-mode=dictate]");
  const wav = Buffer.alloc(44 + 32000);
  wav.write("RIFF");
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(16000, 24);
  wav.writeUInt32LE(32000, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(wav.length - 44, 40);
  for (let i = 0; i < 16000; i++) wav.writeInt16LE(Math.round(Math.sin(i / 8) * 5000), 44 + i * 2);
  const file = { name: "长文件名".repeat(40) + ".wav", mimeType: "audio/wav", buffer: wav };
  await page.setInputFiles("#audioFile", file);
  await page.waitForSelector("#compare:enabled");
  assert.equal(await page.getAttribute("#audioName", "title"), file.name);
  assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth), true);
  await page.selectOption("#comparisonMode", "three");
  await page.click("#compare");
  await page.waitForSelector('[data-route="deepseek"][data-state="ready"]');
  assert.equal(await page.isVisible('[data-route="direct"]'), false);
  const src = await page.getAttribute("#player", "src");
  await page.setInputFiles("#audioFile", { ...file, name: "invalid.wav", buffer: Buffer.from("invalid") });
  await page.waitForSelector('#notice[data-tone="error"]');
  assert.equal(await page.getAttribute("#player", "src"), src);
  assert.equal(await page.isEnabled("#compare"), true);
  assert.equal(await page.isVisible('[data-route="deepseek"][data-state="ready"]'), true);
  const edge = "口述原文".repeat(750);
  const raw = edge + "更正前" + edge;
  const edited = edge + " 改成 Anki " + edge;
  await page.route("**/api/compare", route => route.fulfill({
    json: { raw: { text: raw }, cascade: { text: edited }, deepseek: { text: "完整结果" } }
  }), { times: 1 });
  await page.click("#compare");
  await page.waitForSelector('[data-route="cascade"][data-state="ready"]');
  await page.locator("label:has(#showChanges)").click();
  const changes = page.locator('[data-route="cascade"] .result-text');
  assert.equal(await changes.textContent(), edited);
  assert.equal((await changes.locator("mark").allTextContents()).join(""), "改成 Anki");
  await page.click("#clearAudio");
  assert.equal(await page.getAttribute("#player", "src"), null);
  console.log("Audio import, long names, three-way comparison and invalid files passed.");
}

async function failureRecovery(page) {
  await page.evaluate(() => localStorage.setItem("shenggao-preferences",
    JSON.stringify({shortcuts: {translate:null, context:3, ask:[]}, dictionary:["测试"]})));
  await page.route("**/api/status", route => route.abort(), {times:1});
  await page.reload();
  await page.waitForSelector('#apiStatus[data-state="error"]');
  await page.click("#apiStatus");
  await page.waitForSelector('#apiStatus[data-state="fixture"]');
  await page.waitForSelector("#usageCalendar button");
  await page.click('#openSettings');
  assert.equal(await page.locator("#shortcutsAsk .binding").count(),0);
  assert.equal(await page.locator("#shortcutsTranslate .binding").count(),1);
  await page.keyboard.press("Escape");
  await page.click('[data-mode=dictionary]');
  await page.evaluate(() => {
    window.originalSet = Storage.prototype.setItem;
    Storage.prototype.setItem = () => { throw new DOMException("test", "QuotaExceededError"); };
  });
  await page.fill("#dictionaryWord","未落盘");
  await page.click("#dictionaryAdd");
  assert.match(await page.innerText("#dictionaryFeedback"), /未能保存/);
  assert.deepEqual(await page.locator("#dictionaryList [data-dictionary-term]").allTextContents(), ["测试"]);
  await page.evaluate(() => { Storage.prototype.setItem = window.originalSet; });
  await page.click("#dictionaryAdd");
  assert.equal(await page.locator("#dictionaryList li").count(),2);
  console.log("Service retry, corrupt preferences and storage rollback passed.");
}

async function layout(page) {
  const sizes = [
    [1160, 780], [1440, 900], [1600, 900], [1024, 700], [880, 660],
    [701, 500], [640, 500], [480, 450], [360, 580],
  ];
  const inspect = async label => {
    const issues = await page.evaluate(async () => {
      await document.fonts.ready;
      // Allow ResizeObserver and heatmap sizing to settle after a page change.
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const controls = document.querySelectorAll([
        "body,.sidebar,.mode-nav,.workspace,.inspector,.inspector-heading",
        ".preferences-content,.preference-row,.dialog-footer,.settings-layout,.settings-nav",
        ".usage-card,.usage-sheet,#usageCalendarScroll,.results-grid,.result",
        ".dictionary-sheet,.dictionary-input,.audio-panel,.shortcut-entry,.segmented",
        ".button,.target-list,.binding,.shortcut-combo,.settings-nav .button span",
      ].join(","));
      const problems = [];
      for (const el of controls) {
        if (!el.clientWidth || !el.getClientRects().length) continue;
        const extra = el.scrollWidth - el.clientWidth;
        if (extra > 1) problems.push([el.id || el.className || el.tagName, extra]);
      }
      if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("page overflow");
      return problems;
    });
    assert.deepEqual(issues, [], label);
  };
  const tabs = await page.locator("[data-settings-tab]").evaluateAll(items => items.map(el => el.id));
  const modes = await page.locator("[data-mode]").evaluateAll(items => items.map(el => el.dataset.mode));
  assert.ok(tabs.length >= 8 && modes.length >= 5, "Missing settings tabs or main navigation");
  let checked = 0;
  for (const language of ["zh-CN", "en"]) {
    await page.click("#openSettings");
    await page.click("#tab-language");
    await page.selectOption("#uiLanguage", language);
    await page.click("#finishSettings");
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height });
      const label = language + " " + width + "x" + height + " ";
      for (const mode of modes) {
        await page.click('[data-mode="' + mode + '"]');
        await inspect(label + mode);
        checked++;
      }
      await page.click("#openSettings");
      for (const tab of tabs) {
        await page.click("#" + tab);
        await inspect(label + tab);
        checked++;
      }
      await page.keyboard.press("Escape");
    }
  }
  console.log(checked + " layouts passed in Chinese and English.");
}

launch().catch(error => { console.error(error); process.exitCode = 1; });
