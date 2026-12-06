import { t } from "/i18n.js";
import { prefs, remember } from "/preferences.js";

export const MAX_VOCABULARY_LENGTH = 1000;
const MAX_WORD_LENGTH = 64;
const length = text => Array.from(text).length;
const entryKey = word => word.normalize("NFC").toLowerCase();
const invalidWord = /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u;

function uniqueWords(words) {
  const entries = new Map();
  for (const word of words) {
    const key = entryKey(word);
    if (word && !entries.has(key)) entries.set(key, word);
  }
  return [...entries.values()];
}

export function bindDictionary({ dictionarySection, dictionaryForm, dictionaryWord, dictionaryAdd,
                                 dictionaryList, dictionaryEmpty, dictionaryFeedback, dictionaryFilter,
                                 dictionaryLearned, dictionaryLearnedWord, dictionaryUndo }) {
  const stored = Array.isArray(prefs.dictionary) ? prefs.dictionary : [];
  const words = uniqueWords(stored.filter(word => typeof word === "string").map(word => word.trim())
    .filter(word => !invalidWord.test(word) && length(word) <= MAX_WORD_LENGTH));
  prefs.dictionary = [];
  for (const word of words) {
    const next = [...prefs.dictionary, word];
    if (length(next.join("\n")) <= MAX_VOCABULARY_LENGTH) prefs.dictionary = next;
  }
  // Keep the original term array readable by older versions after a rollback.
  const storedAutomatic = new Set(Array.isArray(prefs.dictionaryAutoAdded) ? prefs.dictionaryAutoAdded : []);
  prefs.dictionaryAutoAdded = prefs.dictionary.map(entryKey).filter(key => storedAutomatic.has(key));
  if (!prefs.dictionaryAutoAdded.includes(prefs.dictionaryUndoKey)) prefs.dictionaryUndoKey = null;

  function feedback(message) {
    dictionaryFeedback.textContent = t(message);
    dictionaryWord.setAttribute("aria-invalid", String(!!message));
  }

  function save(words, automatic, undoKey, quiet = false) {
    const previous = {
      dictionary: prefs.dictionary,
      dictionaryAutoAdded: prefs.dictionaryAutoAdded,
      dictionaryUndoKey: prefs.dictionaryUndoKey,
    };
    Object.assign(prefs, { dictionary: words, dictionaryAutoAdded: automatic, dictionaryUndoKey: undoKey });
    if (!remember()) {
      Object.assign(prefs, previous);
      if (!quiet) feedback("词典未能保存。");
      return false;
    }
    if (!quiet) feedback("");
    return true;
  }

  function removeWord(word) {
    const key = entryKey(word);
    const words = prefs.dictionary.filter(item => entryKey(item) !== key);
    const automatic = prefs.dictionaryAutoAdded.filter(item => item !== key);
    const undoKey = prefs.dictionaryUndoKey === key ? null : prefs.dictionaryUndoKey;
    return save(words, automatic, undoKey);
  }

  function addWord(value, automatic = false) {
    const word = typeof value === "string" ? value.trim() : "";
    if (!word) return "invalid";
    const key = entryKey(word);
    const next = [...prefs.dictionary, word];
    let error = "", reason = "invalid";
    if (length(word) > MAX_WORD_LENGTH) error = "单个词条最多 64 个字符。";
    else if (invalidWord.test(word)) error = "词条包含无法保存的字符。";
    else if (prefs.dictionary.some(item => entryKey(item) === key)) {
      error = "这个词条已存在。";
      reason = "duplicate";
    } else if (length(next.join("\n")) > MAX_VOCABULARY_LENGTH) {
      error = "词典最多保存 1000 个字符。";
      reason = "full";
    }
    if (error) {
      if (!automatic) feedback(error);
      return reason;
    }
    const sources = automatic ? [...prefs.dictionaryAutoAdded, key] : prefs.dictionaryAutoAdded;
    return save(next, sources, automatic ? key : prefs.dictionaryUndoKey, automatic) ? "saved" : "storage_error";
  }

  function render() {
    const filter = dictionaryFilter.querySelector(":checked").value;
    const automatic = new Set(prefs.dictionaryAutoAdded);
    const words = prefs.dictionary.filter(word => filter === "all" ||
      automatic.has(entryKey(word)) === (filter === "automatic"));
    const undoWord = prefs.dictionary.find(word => entryKey(word) === prefs.dictionaryUndoKey);
    dictionaryLearnedWord.textContent = undoWord || "";
    dictionaryLearned.hidden = !undoWord;
    dictionaryEmpty.textContent = t({
      all: "还没有词条", manual: "还没有手动添加的词条", automatic: "还没有自动添加的词条",
    }[filter]);
    dictionaryEmpty.hidden = !!words.length;
    dictionaryList.hidden = !words.length;
    dictionaryList.replaceChildren(...words.map((word, index) => {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = word;
      name.dataset.dictionaryTerm = "";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button plain icon-button";
      remove.title = t("移除词条");
      remove.setAttribute("aria-label", t("移除词条") + " " + word);
      const icon = document.createElement("span");
      icon.className = "icon";
      icon.dataset.icon = "x";
      icon.setAttribute("aria-hidden", "true");
      remove.append(icon);
      remove.addEventListener("click", () => {
        if (!removeWord(word)) return;
        render();
        const next = dictionaryList.children[Math.min(index, dictionaryList.childElementCount - 1)];
        (next?.querySelector("button") || dictionaryWord).focus();
      });
      row.append(name);
      if (filter === "all" && automatic.has(entryKey(word))) {
        const source = document.createElement("span");
        source.className = "dictionary-source";
        source.textContent = t("自动添加");
        row.append(source);
      }
      row.append(remove);
      return row;
    }));
  }

  dictionaryFilter.addEventListener("change", render);
  dictionaryUndo.addEventListener("click", () => {
    const word = prefs.dictionary.find(item => entryKey(item) === prefs.dictionaryUndoKey);
    if (!word || !removeWord(word)) return;
    render();
    dictionaryFilter.querySelector(":checked").focus();
  });
  dictionaryWord.addEventListener("input", () => {
    dictionaryAdd.disabled = !dictionaryWord.value.trim();
    feedback("");
  });
  dictionaryForm.addEventListener("submit", event => {
    event.preventDefault();
    if (addWord(dictionaryWord.value) === "saved") {
      dictionaryForm.reset();
      dictionaryAdd.disabled = true;
      if (dictionaryFilter.querySelector(":checked").value === "automatic")
        dictionaryFilter.querySelector('[value="manual"]').checked = true;
      render();
      dictionaryWord.focus();
    }
  });

  return {
    render,
    addCorrection(value, reportStatus = false) {
      const status = addWord(value, true);
      if (status === "saved" && !dictionarySection.hidden) render();
      return reportStatus ? status : status === "saved";
    },
    hints(temporary = "") {
      const extras = temporary.split(/[、，,\r\n]+/).map(word => word.trim());
      return uniqueWords([...prefs.dictionary, ...extras]).join("\n");
    }
  };
}
