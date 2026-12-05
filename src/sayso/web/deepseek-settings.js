import { t } from "/i18n.js";

export function bindDeepSeek(elements, context) {
  const { settings, deepseekKey: key, deepseekModel: model, deepseekTest: test,
    deepseekClear: clear, deepseekFeedback: feedback } = elements;
  const status = { hasKey: false, hasSavedKey: false, keyVerified: false, models: [], credentialError: "" };
  let loaded = false;
  let writing = false;
  let testing = null;
  let issue = "";
  let justVerified = false;
  let revision = 0;

  const busy = () => !!testing || writing;

  function render() {
    const draft = key.value.trim();
    const unavailable = !loaded || context.fixture();
    key.disabled = unavailable || writing;
    key.placeholder = status.hasSavedKey && !status.credentialError ? t("已配置，可输入新密钥替换") : "sk-…";
    model.disabled = !status.models.length || busy();
    test.disabled = unavailable || busy() || !(draft || status.hasKey);
    test.setAttribute("aria-busy", String(!!testing));
    clear.hidden = !status.hasSavedKey;
    clear.disabled = unavailable || busy();

    const error = issue || status.credentialError;
    const verified = status.keyVerified && !draft;
    feedback.dataset.state = writing ? "saving" : testing ? "testing" : error ? "error" : verified ? "success" : "idle";
    feedback.textContent = t(writing ? "正在更新…" : testing ? "正在测试…" : error ||
      (verified ? (justVerified ? "连接成功" : "上次测试成功") : ""));
  }

  function changed() {
    render();
    context.onChange();
  }

  function applyStatus(data) {
    if (!data || ["hasKey", "hasSavedKey", "keyVerified"].some(name => typeof data[name] !== "boolean")) {
      throw new Error("无法读取密钥状态。");
    }
    const models = Array.isArray(data.models) ? data.models.filter(id => typeof id === "string") : [];
    Object.assign(status, {
      hasKey: data.hasKey,
      hasSavedKey: data.hasSavedKey,
      keyVerified: data.keyVerified,
      models,
      credentialError: typeof data.credentialError === "string" ? data.credentialError : ""
    });
    loaded = true;
    if (model.options.length !== models.length || models.some((id, index) => model.options[index].value !== id)) {
      model.replaceChildren(...models.map(id => new Option(id, id)));
    }
    const remembered = context.selectedModel();
    model.value = models.includes(remembered) ? remembered : (models[0] || "");
    changed();
  }

  function validateDraft(draft) {
    if (!draft || /^sk-[A-Za-z0-9_-]{10,509}$/.test(draft)) return true;
    issue = "请输入有效格式的 DeepSeek API 密钥。";
    changed();
    key.focus();
    return false;
  }

  async function request(path, payload, signal) {
    const response = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store",
      body: JSON.stringify(payload), signal
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "无法更新密钥。");
    return data;
  }

  function requestError(error) {
    if (error instanceof TypeError) return "本机服务连接中断，请重试。";
    if (error instanceof SyntaxError) return "无法读取密钥状态。";
    return error.message;
  }

  async function writeCredential(payload) {
    if (!loaded || busy() || context.fixture()) return false;
    writing = true;
    issue = "";
    changed();
    try {
      const data = await request("/api/deepseek/credential", payload);
      applyStatus(data);
      revision++;
      justVerified = payload.action === "confirm";
      key.value = "";
      return true;
    } catch (error) {
      issue = requestError(error);
      return false;
    } finally {
      writing = false;
      changed();
    }
  }

  async function testConnection() {
    if (!settings.open || test.disabled) return;
    const draft = key.value.trim();
    if (!validateDraft(draft)) return;
    const controller = new AbortController();
    testing = controller;
    issue = "";
    changed();
    try {
      const data = await request("/api/deepseek/test-connection", draft ? { key: draft } : {}, controller.signal);
      if (testing !== controller || !settings.open) return;
      if (data.ok !== true || typeof data.proof !== "string" || !data.proof) {
        throw new Error("连接测试失败，请重试。");
      }
      testing = null;
      await writeCredential({ action: "confirm", proof: data.proof });
    } catch (error) {
      if (testing !== controller || !settings.open) return;
      if (!draft) status.keyVerified = false;
      issue = requestError(error);
    } finally {
      if (testing === controller) {
        testing = null;
        changed();
      }
    }
  }

  function cancelTest() {
    testing?.abort();
    testing = null;
    issue = "";
  }

  key.addEventListener("input", () => { cancelTest(); changed(); });
  model.addEventListener("change", () => { context.setSelectedModel(model.value); changed(); });
  test.addEventListener("click", () => void testConnection());
  clear.addEventListener("click", () => { cancelTest(); void writeCredential({ action: "clear" }); });

  return {
    status,
    get busy() { return busy(); },
    get writing() { return writing; },
    get revision() { return revision; },
    applyStatus,
    render,
    close() {
      cancelTest();
      key.value = "";
      changed();
    },
    async saveDraft() {
      const draft = key.value.trim();
      if (!draft) return true;
      return validateDraft(draft) && await writeCredential({ action: "save", key: draft });
    }
  };
}
