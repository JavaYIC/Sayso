import { t } from "/i18n.js";

const $ = id => document.getElementById(id);
const calendar = $("usageCalendar");
let weekOffset = 0;
let columns = 30;
const detailCounts = { dictate: "usageDictate", compare: "usageCompare", translate: "usageTranslate", ask: "usageAsk" };
let data;
let drawn = "";

let selected = "";
let request = 0;
let readError = false;

function iso(date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

function localDate(day) {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d, 12);
}

function sum(row = {}) {
  return Object.values(row).reduce((total, count) => total + count, 0);
}

function level(count) {
  if (!count) return 0;
  if (count < 3) return 1;
  if (count < 6) return 2;
  return count < 10 ? 3 : 4;
}

function showDate(day, focus = false) {
  const previous = calendar.querySelector("[aria-pressed=true]");
  if (previous) {
    previous.setAttribute("aria-pressed", "false");
    previous.tabIndex = -1;
  }
  const button = calendar.querySelector('[data-day="' + day + '"]');
  if (!button) return;
  selected = day;
  button.tabIndex = 0;
  button.setAttribute("aria-pressed", "true");
  if (focus) button.focus();
  const locale = document.documentElement.lang;
  $("usageDayTitle").textContent = localDate(day).toLocaleDateString(locale, {
    year: day.slice(0, 4) !== data.today.slice(0, 4) ? "numeric" : undefined,
    month: "short", day: "numeric", weekday: "short",
  });
  $("usageToday").hidden = selected === data.today;
  for (const [key, id] of Object.entries(detailCounts)) {
    $(id).textContent = (data.days[day]?.[key] || 0).toLocaleString(locale);
  }
}

function label(parent, text, col, row, className) {
  const span = document.createElement("span");
  span.className = className;
  span.textContent = text;
  span.style.gridColumn = col;
  span.style.gridRow = row;
  span.setAttribute("aria-hidden", "true");
  parent.append(span);
}

function renderCalendar() {
  const locale = document.documentElement.lang;
  const chinese = locale.startsWith("zh");
  const dateFormat = new Intl.DateTimeFormat(locale, {year:"numeric", month:"short", day:"numeric", weekday:"short"});
  const monthFormat = new Intl.DateTimeFormat(locale, {month:"short"});
  const last = localDate(data.today);
  last.setDate(last.getDate() + 6 - last.getDay() - weekOffset*7);
  const first = new Date(last);
  first.setDate(first.getDate() - columns*7 + 1);

  const fragment = document.createDocumentFragment();
  const weekdayLabels = chinese ? ["日","一","二","三","四","五","六"] : ["S","M","T","W","T","F","S"];
  weekdayLabels.forEach((name, i) => label(fragment, name, 1, i + 1, "heat-weekday"));
  let offset = 0;
  for (const date = new Date(first); date <= last; date.setDate(date.getDate() + 1), offset++) {
    const col = Math.floor(offset / 7) + 2;
    if (date.getDate() === 1) label(fragment, monthFormat.format(date), col, 8, "heat-month");
    const day = iso(date);
    const count = sum(data.days[day]);
    const future = day > data.today;
    const cell = document.createElement(future ? "span" : "button");
    cell.className = future ? "heat-cell heat-future" : "heat-cell";
    cell.style.gridColumn = col;
    cell.style.gridRow = offset % 7 + 1;
    cell.dataset.level = level(count);
    if (future) {
      cell.setAttribute("aria-hidden", "true");
    } else {
      cell.type = "button";
      cell.tabIndex = -1;
      cell.dataset.day = day;
      cell.setAttribute("aria-pressed", "false");
      if (day === data.today) cell.setAttribute("aria-current", "date");
      const usage = chinese ? count + " 次" : count + (count === 1 ? " use" : " uses");
      cell.title = dateFormat.format(date) + (chinese ? "，" : ", ") + usage;
      cell.setAttribute("aria-label", cell.title);
    }
    fragment.append(cell);
  }
  const hadFocus = calendar.contains(document.activeElement);
  calendar.style.setProperty("--weeks", columns);
  calendar.replaceChildren(fragment);
  const end = weekOffset ? iso(last) : data.today;
  showDate(selected >= iso(first) && selected <= end ? selected : end, hadFocus);
  const scroll = $("usageCalendarScroll");
  const cell = calendar.querySelector('[aria-pressed="true"]');
  if (cell && scroll.clientWidth) {
    const left = cell.getBoundingClientRect().left - scroll.getBoundingClientRect().left;
    if (left < 0 || left + cell.offsetWidth > scroll.clientWidth) scroll.scrollLeft += left - scroll.clientWidth / 2;
  }
  $("newerWeeks").disabled = weekOffset === 0;
  $("olderWeeks").disabled = first.getFullYear() <= 1;
}

// Show speech shorter than a minute without rounding it down to 0 hours.
function showTime(id, seconds, format) {
  const element = $(id);
  const scale = seconds <= 0 || seconds >= 3600 ? 3600 : seconds >= 60 ? 60 : 1;
  element.textContent = format.format(scale === 1 ? Math.max(1, Math.round(seconds)) : seconds / scale);
  element.nextElementSibling.textContent = t(scale === 1 ? "秒" : scale === 60 ? "分钟" : "小时");
}

function stats() {
  const days = Object.keys(data.days).filter(day => day <= data.today && sum(data.days[day]) > 0).sort();
  let run = 0, longest = 0, previous;
  for (const day of days) {
    const prior = localDate(day);
    prior.setDate(prior.getDate() - 1);
    run = iso(prior) === previous ? run + 1 : 1;
    longest = Math.max(longest, run);
    previous = day;
  }
  const yesterday = localDate(data.today);
  yesterday.setDate(yesterday.getDate() - 1);
  $("usageActiveDays").textContent = days.length;
  $("currentRun").textContent = previous === data.today || previous === iso(yesterday) ? run : 0;
  $("longestRun").textContent = longest;
  if (data.speech === null) {
    for (const key of ["dictChars", "dictRate", "dictTime", "dictSaved"]) $(key).textContent = "—";
    return;
  }
  const chars = data.speech?.chars || 0, seconds = data.speech?.seconds || 0;
  const format = new Intl.NumberFormat(document.documentElement.lang, { maximumFractionDigits: 2 });
  $("dictChars").textContent = format.format(chars);
  $("dictRate").textContent = seconds ? format.format(Math.round(chars * 60 / seconds)) : "—";
  showTime("dictSaved", Math.max(0, chars * 60 / 40 - seconds), format);
  showTime("dictTime", seconds, format);
}

export function renderUsage() {
  if ($("usageSection").hidden) return;
  if (data) {
    const key = [columns, weekOffset, document.documentElement.lang].join("/");
    if (drawn !== key) {
      stats();
      renderCalendar();
      drawn = key;
    }
  }
  const message = $("usageMessage");
  const failed = readError || data?.speech === null;
  message.hidden = !failed;
  message.textContent = failed ? t(readError ? "无法读取使用记录。" : "无法读取口述统计。") : "";
  $("usageRetry").hidden = !failed;
}

let lastReport = "";
export async function refreshUsage() {
  const id = ++request;
  try {
    const response = await fetch("/api/usage", {cache:"no-store"});
    if (!response.ok) throw new Error();
    const report = await response.json();
    if (report.error || !report.today || !report.days) throw new Error();
    if (id !== request) return;
    // Follow the date at midnight while preserving an explicitly selected day.
    if (data && selected === data.today && report.today !== data.today) {
      selected = report.today;
      weekOffset = 0;
    }
    const signature = JSON.stringify(report);
    if (signature !== lastReport) {
      data = report;
      lastReport = signature;
      drawn = "";
    }
    readError = false;
  } catch {
    if (id !== request) return;
    readError = true;
  }
  renderUsage();
}

$("olderWeeks").onclick = () => { weekOffset += columns; renderUsage(); };
$("newerWeeks").onclick = () => { weekOffset = Math.max(0, weekOffset - columns); renderUsage(); };
$("usageToday").onclick = () => {
  if (!data) return;
  weekOffset = 0;
  selected = data.today;
  renderUsage();
  showDate(selected, true);
};
new ResizeObserver(([entry]) => {
  if (!entry.contentRect.width) return;
  const next = Math.min(31, Math.max(8, Math.floor((entry.contentRect.width - 24) / 22)));
  if (next !== columns) { columns = next; renderUsage(); }
}).observe($("usageCalendarScroll"));
$("usageRetry").addEventListener("click", refreshUsage);
function refreshDate() {
  if (!document.hidden && !$("usageSection").hidden && data?.today !== iso(new Date())) void refreshUsage();
}
window.addEventListener("focus", refreshDate);
document.addEventListener("visibilitychange", refreshDate);
function watchMidnight() {
  const now = new Date();
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  setTimeout(() => { refreshDate(); watchMidnight(); }, next.getTime() - now.getTime() + 100);
}
watchMidnight();
calendar.addEventListener("click", event => {
  const cell = event.target.closest("button[data-day]");
  if (cell) showDate(cell.dataset.day);
});
calendar.addEventListener("keydown", event => {
  if (!event.target.dataset.day) return;
  const steps = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 };
  const date = localDate(event.target.dataset.day);
  const visible = calendar.querySelectorAll("button[data-day]");
  const start = visible[0].dataset.day;
  const end = visible[visible.length - 1].dataset.day;
  if (Object.hasOwn(steps, event.key)) date.setDate(date.getDate() + steps[event.key]);
  else if (!["Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const day = event.key === "Home" ? start : event.key === "End" ? end : iso(date);
  showDate(day < start ? start : day > end ? end : day, true);
});
