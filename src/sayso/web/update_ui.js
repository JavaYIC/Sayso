import { t } from "/i18n.js";

export function initUpdater(canRestart, showError) {
  const button = document.getElementById("appUpdate");
  const label = document.getElementById("appUpdateLabel");
  if (!button || !label) return;
  window.canRestartForUpdate = canRestart;
  let busy = false;
  let checking = false;
  let offer = null;
  let retryTimer;

  function setLabel(text, detail = "") {
    label.textContent = t(text);
    button.title = label.textContent + detail;
    button.setAttribute("aria-label", button.title);
  }

  function renderOffer() {
    button.hidden = !offer?.version;
    if (button.hidden) return;
    setLabel("升级并重启", " (" + offer.version + ")");
    button.disabled = !canRestart();
  }

  async function refresh() {
    const api = window.pywebview?.api;
    if (!api?.update_offer || checking || busy) return;
    checking = true;
    try {
      const latest = await api.update_offer();
      if (!busy) {
        offer = latest;
        renderOffer();
      }
    } catch {
      if (!busy) {
        offer = null;
        renderOffer();
      }
    } finally {
      checking = false;
    }
  }

  function reset() {
    busy = false;
    button.removeAttribute("aria-busy");
    renderOffer();
    void refresh();
  }

  button.addEventListener("click", async () => {
    if (busy || !offer?.version || !canRestart()) return;
    busy = true;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    setLabel(offer.source === "github" ? "正在下载更新…" : "正在升级…");
    try {
      const result = await window.pywebview.api.apply_update();
      if (!result?.started) {
        showError(t(result?.error || "暂时无法升级，请重试。"));
        reset();
        return;
      }
      setLabel("正在升级…");
      // The helper normally closes the window. Restore the button if the window stays open.
      retryTimer = setTimeout(reset, 8000);
    } catch {
      showError(t("暂时无法升级，请重试。"));
      reset();
    }
  });
  window.addEventListener("pywebviewready", refresh);
  window.addEventListener("focus", refresh);
  const timer = setInterval(refresh, 4000);
  window.addEventListener("pagehide", () => {
    clearInterval(timer);
    clearTimeout(retryTimer);
  }, {once: true});
  void refresh();
}
