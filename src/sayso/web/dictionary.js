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
                                 dictionaryLearned, dictionaryLearnedWord, dictionaryUndo,
                                 dictionaryCancel, dictionarySearchBox, dictionarySearch,
                                 dictionaryRemoved, dictionaryRemovedWord, dictionaryRestore }) {
  const stored = Array.isArray(prefs.dictionary) ? prefs.dictionary : [];
  const words = uniqueWords(stored.filter(word => typeof word === "string").map(word => word.trim())
    .filter(word => !invalidWord.test(word) && length(word) <= MAX_WORD_LENGTH));
  prefs.dictionary = [];
  let used = 0;
  for (const word of words) {
    const size = length(word) + (used ? 1 : 0);
    if (used + size > MAX_VOCABULARY_LENGTH) continue;
    prefs.dictionary.push(word);
    used += size;
  }
  let editing = null;
  let draft = "";
  let removed = null;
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
    removed = null;
    if (!quiet) feedback("");
    return true;
  }

  function setEditing(word) {
    if (!editing && word) draft = dictionaryWord.value;
    editing = word;
    dictionaryWord.value = word || draft;
    if (!word) draft = "";
    dictionaryAdd.disabled = !dictionaryWord.value.trim();
    feedback("");
    renderEditor();
  }

  function renderEditor() {
    dictionaryCancel.hidden = !editing;
    dictionaryAdd.textContent = t(editing ? "保存" : "添加");
    dictionaryWord.setAttribute("aria-label", t(editing ? "编辑词条" : "词条"));
  }

  function removeWord(word, restorable = true) {
    const key = entryKey(word);
    const words = prefs.dictionary.filter(item => entryKey(item) !== key);
    const automatic = prefs.dictionaryAutoAdded.filter(item => item !== key);
    const undoKey = prefs.dictionaryUndoKey === key ? null : prefs.dictionaryUndoKey;
    const before = { word, words: prefs.dictionary, automatic: prefs.dictionaryAutoAdded, undoKey: prefs.dictionaryUndoKey };
    if (!save(words, automatic, undoKey)) return false;
    if (restorable) removed = before;
    if (editing === word) setEditing(null);
    return true;
  }

  function addWord(value, automatic = false) {
    const word = typeof value === "string" ? value.trim() : "";
    if (!word) return "invalid";
    const key = entryKey(word);
    const previous = automatic ? null : editing;
    const next = previous
      ? prefs.dictionary.map(item => item === previous ? word : item)
      : [...prefs.dictionary, word];
    let error = "", reason = "invalid";
    if (length(word) > MAX_WORD_LENGTH) error = "单个词条最多 64 个字符。";
    else if (invalidWord.test(word)) error = "词条包含无法保存的字符。";
    else if (prefs.dictionary.some(item => item !== previous && entryKey(item) === key)) {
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
    const oldKey = previous && entryKey(previous);
    const sources = automatic ? [...prefs.dictionaryAutoAdded, key]
      : prefs.dictionaryAutoAdded.map(item => item === oldKey ? key : item);
    const undoKey = automatic ? key : oldKey === prefs.dictionaryUndoKey ? null : prefs.dictionaryUndoKey;
    return save(next, sources, undoKey, automatic) ? "saved" : "storage_error";
  }

  function action(label, word, iconName, handler) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button plain icon-button";
    button.title = t(label);
    button.setAttribute("aria-label", t(label) + " " + word);
    const icon = document.createElement("span");
    icon.className = "icon";
    icon.dataset.icon = iconName;
    icon.setAttribute("aria-hidden", "true");
    button.append(icon);
    button.addEventListener("click", handler);
    return button;
  }

  function render() {
    renderEditor();
    dictionarySearchBox.hidden = !prefs.dictionary.length;
    if (dictionarySearchBox.hidden) dictionarySearch.value = "";
    const query = entryKey(dictionarySearch.value.trim());
    dictionaryRemoved.hidden = !removed;
    dictionaryRemovedWord.textContent = removed?.word || "";
    const filter = dictionaryFilter.querySelector(":checked").value;
    const automatic = new Set(prefs.dictionaryAutoAdded);
    const words = prefs.dictionary.filter(word => {
      const key = entryKey(word);
      return key.includes(query) && (filter === "all" || automatic.has(key) === (filter === "automatic"));
    });
    const undoWord = prefs.dictionary.find(word => entryKey(word) === prefs.dictionaryUndoKey);
    dictionaryLearnedWord.textContent = undoWord || "";
    dictionaryLearned.hidden = !undoWord || !!removed;
    dictionaryEmpty.textContent = t(query ? "没有匹配的词条" : {
      all: "还没有词条", manual: "还没有手动添加的词条", automatic: "还没有自动添加的词条",
    }[filter]);
    dictionaryEmpty.hidden = !!words.length;
    dictionaryList.hidden = !words.length;
    dictionaryList.replaceChildren(...words.map((word, index) => {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = word;
      name.dataset.dictionaryTerm = "";
      const edit = action("编辑词条", word, "pencil-simple", () => {
        setEditing(word);
        dictionaryWord.focus();
        dictionaryWord.select();
      });
      const remove = action("移除词条", word, "x", () => {
        if (!removeWord(word)) return;
        render();
        const next = dictionaryList.children[Math.min(index, dictionaryList.childElementCount - 1)];
        (next?.lastElementChild || dictionaryRestore).focus();
      });
      row.append(name);
      if (filter === "all" && automatic.has(entryKey(word))) {
        const source = document.createElement("span");
        source.className = "dictionary-source";
        source.textContent = t("自动添加");
        row.append(source);
      }
      row.append(edit, remove);
      return row;
    }));
  }

  dictionaryFilter.addEventListener("change", render);
  dictionarySearch.addEventListener("input", render);
  document.addEventListener("keydown", event => {
    if (dictionarySection.hidden || event.isComposing || document.querySelector("dialog[open]")) return;
    if (event.ctrlKey && event.key.toLowerCase() === "f" && !dictionarySearchBox.hidden) {
      event.preventDefault();
      dictionarySearch.focus();
      dictionarySearch.select();
    }
    if (event.key === "Escape" && editing && dictionaryForm.contains(event.target)) {
      event.preventDefault();
      dictionaryCancel.click();
    }
  });
  dictionaryCancel.addEventListener("click", () => {
    setEditing(null);
    dictionaryWord.focus();
  });
  dictionaryRestore.addEventListener("click", () => {
    if (!removed || !save(removed.words, removed.automatic, removed.undoKey)) return;
    render();
    dictionaryWord.focus();
  });
  dictionaryUndo.addEventListener("click", () => {
    const word = prefs.dictionary.find(item => entryKey(item) === prefs.dictionaryUndoKey);
    if (!word || !removeWord(word, false)) return;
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
      if (!editing && dictionaryFilter.querySelector(":checked").value === "automatic") {
        dictionaryFilter.querySelector('[value="manual"]').checked = true;
      }
      setEditing(null);
      dictionarySearch.value = "";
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
