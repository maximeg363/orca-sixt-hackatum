// UI-Schicht: rendert, was api.js liefert. Aussehen steht in styles.css.
import { loadEvents, eventKind, authError } from './api.js';

const $ = (id) => document.getElementById(id);
const fmtDay = new Intl.DateTimeFormat('de-DE', { weekday: 'long', day: 'numeric', month: 'long' });
const fmtTime = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit' });
const icon = {
  pin: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 21s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12Z"/><circle cx="12" cy="9" r="2.5"/></svg>',
  cam: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="13" height="12" rx="2"/><path d="m16 10.5 5-3v9l-5-3"/></svg>',
};
const pills = {
  place: '<span class="pill pill-place">Vor Ort</span>',
  online: '<span class="pill pill-online">Online</span>',
  none: '<span class="pill pill-none">Kein Ort</span>',
};
const errorText = {
  setup: 'Google ist noch nicht eingerichtet: GOOGLE_CLIENT_ID und GOOGLE_CLIENT_SECRET fehlen in der .env. Anleitung im README, danach den Server neu starten.',
};

let events = [];
let filter = 'all';

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function row(e) {
  const time = e.all_day ? 'Ganztägig' : `${fmtTime.format(new Date(e.start))} – ${fmtTime.format(new Date(e.end))}`;
  const k = eventKind(e);
  const meta = k === 'place' ? `<div class="meta">${icon.pin}${esc(e.location)}</div>` : k === 'online' ? `<div class="meta">${icon.cam}Videocall</div>` : '';
  const title = e.link ? `<a href="${esc(e.link)}" target="_blank" rel="noopener">${esc(e.title)}</a>` : esc(e.title);
  return `<div class="row"><div class="time">${time}</div><div><div class="title">${title}</div>${meta}</div>${pills[k]}</div>`;
}

function render() {
  const shown = events.filter((e) => filter === 'all' || eventKind(e) === filter);
  $('count').textContent = `${events.length} Termine, ${events.filter((e) => e.location).length} mit Ort`;
  if (!shown.length) {
    $('list').innerHTML = `<div class="empty">${events.length ? 'Keine Termine für diesen Filter.' : 'Keine Termine in den nächsten vier Wochen.'}</div>`;
    return;
  }
  const days = new Map();
  for (const e of shown) {
    const key = e.start.slice(0, 10);
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(e);
  }
  $('list').innerHTML = [...days].map(([day, list]) =>
    `<div class="day"><h2>${esc(fmtDay.format(new Date(day + 'T00:00:00')))} <span>${list.length} ${list.length === 1 ? 'Termin' : 'Termine'}</span></h2><div class="rows">${list.map(row).join('')}</div></div>`
  ).join('');
}

document.querySelector('.tabs').addEventListener('click', (ev) => {
  const b = ev.target.closest('button');
  if (!b) return;
  filter = b.dataset.filter;
  document.querySelectorAll('.tabs button').forEach((x) => x.setAttribute('aria-selected', x === b));
  render();
});

async function init() {
  let data;
  try {
    data = await loadEvents();
  } catch (err) {
    $('connected').hidden = false;
    $('status').hidden = false;
    $('loading').textContent = `${err.message}. Seite neu laden oder Kalender neu verbinden.`;
    return;
  }
  if (!data.connected) {
    $('disconnected').hidden = false;
    const code = authError();
    if (code) {
      $('error').hidden = false;
      $('error').textContent = errorText[code] || `Verbindung abgebrochen (${code}). Bitte erneut verbinden.`;
    }
    return;
  }
  $('connected').hidden = false;
  $('status').hidden = false;
  if (data.source === 'demo') $('source').textContent = 'Demo-Kalender ';
  $('loading').remove();
  events = data.events;
  render();
}
init();
