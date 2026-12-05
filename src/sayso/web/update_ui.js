import { t } from "/i18n.js";

export function initUpdater(canRestart, showError) {
  const button = document.getElementById("appUpdate");
  const label = document.getElementById("appUpdateLabel");
  if (!button || !label) return;
  let busy = false;
  let checking = false;

  async function refresh() {
    const api = window.pywebview?.api;
    if (!api?.update_offer || checking || busy) return;
    checking = true;
    try {
      const offer = await api.update_offer();
      button.hidden = !offer?.version;
      if (!button.hidden) {
        label.textContent = t("升级并重启");
        button.title = t("升级并重启") + " (" + offer.version + ")";
        button.setAttribute("aria-label", button.title);
        button.disabled = !canRestart();
      }
    } catch {
      button.hidden = true;
    } finally {
      checking = false;
    }
  }

  button.addEventListener("click", async () => {
    if (busy || !canRestart()) return;
    busy = true;
    button.disabled = true;
    label.textContent = t("正在升级…");
    try {
      if (!await window.pywebview.api.apply_update()) throw new Error();
    } catch {
      showError(t("暂时无法升级，请重试。"));
    } finally {
      // When successful, the helper closes this window. If the user cancelled
      // closing the app or Windows delayed it, allow another attempt.
      setTimeout(() => { busy = false; void refresh(); }, 8000);
    }
  });
  window.addEventListener("pywebviewready", refresh);
  window.addEventListener("focus", refresh);
  const timer = setInterval(refresh, 4000);
  window.addEventListener("pagehide", () => clearInterval(timer), {once:true});
  void refresh();
}
