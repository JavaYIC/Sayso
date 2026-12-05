import { t } from "/i18n.js";

const $ = id => document.getElementById(id);
const calendar = $("usageCalendar");
let weekOffset = 0;
let columns = 30;
const detailCounts = { dictate: "usageDictate", compare: "usageCompare", translate: "usageTranslate", ask: "usageAsk" };
let data;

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
  $("usageDayTitle").textContent = localDate(day).toLocaleDateString(locale, {month:"long", day:"numeric", weekday:"short"});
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
  const leading = 0;
  const fragment = document.createDocumentFragment();
  const weekdayLabels = chinese ? ["日","一","二","三","四","五","六"] : ["S","M","T","W","T","F","S"];
  weekdayLabels.forEach((name, i) => label(fragment, name, 1, i + 1, "heat-weekday"));
  let offset = leading;
  let total = 0, activeDays = 0, peak = 0;
  let mostRecent = "";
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
      if (count > 0) {
        total += count;
        activeDays++;
        peak = Math.max(peak, count);
        mostRecent = day;
      }
    }
    fragment.append(cell);
  }
  const hadFocus = calendar.contains(document.activeElement);
  calendar.style.setProperty("--weeks", Math.ceil(offset / 7));
  calendar.replaceChildren(fragment);
  const day = selected >= iso(first) && selected <= iso(last) ? selected : iso(last)>data.today ? data.today : iso(last);
  showDate(day, hadFocus);
  const scroll = $("usageCalendarScroll");
  const cell = calendar.querySelector('[aria-pressed="true"]');
  if (cell && scroll.clientWidth) {
    const left = cell.getBoundingClientRect().left - scroll.getBoundingClientRect().left;
    if (left < 0 || left + cell.offsetWidth > scroll.clientWidth) scroll.scrollLeft += left - scroll.clientWidth / 2;
  }
  $("newerWeeks").disabled = weekOffset===0;
}
function stats() {
  const days=Object.keys(data.days).filter(d=>sum(data.days[d])>0).sort();
  let run=0, longest=0, previous;
  for(const day of days){
    const yesterday=localDate(day); yesterday.setDate(yesterday.getDate()-1);
    run=iso(yesterday)===previous ? run+1 : 1;
    longest=Math.max(longest,run); previous=day;
  }
  const yesterday=localDate(data.today); yesterday.setDate(yesterday.getDate()-1);
  $("usageActiveDays").textContent=days.length;
  $("currentRun").textContent=previous===data.today || previous===iso(yesterday) ? run : 0;
  $("longestRun").textContent=longest;
  const chars=data.speech?.chars || 0, sec=data.speech?.seconds || 0;
  const fmt=new Intl.NumberFormat(document.documentElement.lang,{maximumFractionDigits:2});
  $("dictChars").textContent=fmt.format(chars);
  $("dictRate").textContent=sec ? Math.round(chars*60/sec) : "—";
  $("dictSaved").textContent=fmt.format(Math.max(0,chars/40/60-sec/3600));
  $("dictTime").textContent=fmt.format(sec/3600);
}
export function renderUsage() {
  let summary="";
  if(data){stats();renderCalendar();}
  const message = $("usageMessage");
  message.hidden = !(readError || summary);
  message.textContent = t(readError ? "无法读取使用记录。" : summary);
  $("usageRetry").hidden = !readError;
}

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
    data = report;
    readError = false;
  } catch {
    if (id !== request) return;
    readError = true;
  }
  renderUsage();
}

$("olderWeeks").onclick=()=>{weekOffset+=columns;renderUsage();};
$("newerWeeks").onclick=()=>{weekOffset=Math.max(0,weekOffset-columns);renderUsage();};
new ResizeObserver(([entry])=>{
  if(!entry.contentRect.width)return;
  const next=Math.min(31,Math.max(8,Math.floor((entry.contentRect.width-22)/22)));
  if(next!==columns){columns=next;renderUsage();}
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
  const steps = {ArrowLeft:-7, ArrowRight:7, ArrowUp:-1, ArrowDown:1};
  const d = localDate(event.target.dataset.day);
  if (Object.hasOwn(steps, event.key)) d.setDate(d.getDate() + steps[event.key]);
  else if (event.key === "Home") d.setMonth(0,1);
  else if (event.key === "End") d.setMonth(11,31);
  else return;
  event.preventDefault();
  const visible=calendar.querySelectorAll("button[data-day]");
  const start=visible[0].dataset.day;
  const end=visible[visible.length-1].dataset.day;
  const day = iso(d);
  showDate(day < start ? start : day > end ? end : day, true);
});
