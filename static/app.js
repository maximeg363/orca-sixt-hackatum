// UI-Schicht: Inbox (links) und Haupt-Chat (rechts). Daten kommen aus api.js, Aussehen aus styles.css.
import { loadEvents, loadOffer, needsCar, authError } from './api.js';

const $ = (id) => document.getElementById(id);
const fmtDay = new Intl.DateTimeFormat('de-DE', { weekday: 'long', day: 'numeric', month: 'long' });
const fmtShort = new Intl.DateTimeFormat('de-DE', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const fmtTime = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit' });
const eur = new Intl.NumberFormat('de-DE', { style: 'currency', currency: 'EUR' });
const svg = (d, size = 14) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const icon = {
  pin: svg('<path d="M12 21s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12Z"/><circle cx="12" cy="9" r="2.5"/>'),
  cam: svg('<rect x="3" y="6" width="13" height="12" rx="2"/><path d="m16 10.5 5-3v9l-5-3"/>'),
  plane: svg('<path d="M10.5 13.5 3 11l1.5-1.5 7 1 4-4.5c1-1 2.5-1.5 3.5-.5s.5 2.5-.5 3.5l-4.5 4 1 7L13.5 21 11 13.5"/>'),
  home: svg('<path d="M4 11.5 12 5l8 6.5V20a1 1 0 0 1-1 1h-5v-6h-4v6H5a1 1 0 0 1-1-1Z"/>'),
  dot: svg('<circle cx="12" cy="12" r="3"/>'),
  car: svg('<path d="M5 16.5V12l2-5h10l2 5v4.5M3.5 12h17M7 16.5v2M17 16.5v2"/><circle cx="8" cy="14" r=".6"/><circle cx="16" cy="14" r=".6"/>'),
};
const kindIcon = { online: icon.cam, flight: icon.plane, local: icon.home, none: icon.dot };
const errorText = {
  setup: 'Google ist noch nicht eingerichtet: GOOGLE_CLIENT_ID und GOOGLE_CLIENT_SECRET fehlen in der .env. Anleitung im README, danach den Server neu starten.',
};

const state = { events: [], offers: new Map(), selected: null, accepted: new Set() };

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const timeRange = (e) => (e.all_day ? 'Ganztägig' : `${fmtTime.format(new Date(e.start))} – ${fmtTime.format(new Date(e.end))}`);
const city = (loc) => (loc || '').split(',').pop().replace(/\d{5}/, '').trim() || loc;
const chosen = (o) => o.data.picked ?? o.data.suggestion;

// ---------- Inbox ----------

function offerLine(e) {
  const o = state.offers.get(e.id);
  if (!o || o.status === 'loading') return '<span class="offer-line muted"><span class="spinner" aria-hidden="true"></span>Suche passendes Auto …</span>';
  if (o.status === 'error') return '<span class="offer-line warn">Kein Angebot gefunden</span>';
  const s = chosen(o);
  if (!s) return '<span class="offer-line warn">Kein Angebot verfügbar</span>';
  const badge = state.accepted.has(e.id)
    ? '<span class="badge badge-pending">Freigabe angefragt</span>'
    : `<span class="badge ${s.compliant ? 'badge-ok' : 'badge-warn'}">${s.compliant ? 'Im Budget' : 'Über Budget'}</span>`;
  return `<span class="offer-line">${icon.car}<span class="offer-name">${esc(s.title)}</span><span class="offer-price">${eur.format(s.price_day)}/Tag</span></span>${badge}`;
}

function item(e) {
  if (!needsCar(e)) {
    return `<div class="item item-quiet"><div class="item-time">${timeRange(e)}</div><div class="item-main"><div class="item-title">${esc(e.title)}</div><div class="item-meta">${kindIcon[e.trip.kind] || icon.dot}${esc(e.trip.reason)}</div></div></div>`;
  }
  const sel = state.selected === e.id;
  return `<button type="button" class="item item-trip" data-id="${esc(e.id)}" aria-pressed="${sel}">
    <div class="item-time">${timeRange(e)}</div>
    <div class="item-main">
      <div class="item-title">${esc(e.title)}</div>
      <div class="item-meta">${icon.pin}${esc(city(e.location))}</div>
      <div class="item-offer">${offerLine(e)}</div>
    </div>
  </button>`;
}

function renderInbox() {
  const trips = state.events.filter(needsCar).length;
  $('count').textContent = `${trips} ${trips === 1 ? 'Fahrt braucht' : 'Fahrten brauchen'} ein Auto · ${state.events.length} Termine`;
  if (!state.events.length) {
    $('list').innerHTML = '<div class="empty">Keine Termine in den nächsten vier Wochen.</div>';
    return;
  }
  const days = new Map();
  for (const e of state.events) {
    const key = e.start.slice(0, 10);
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(e);
  }
  $('list').innerHTML = [...days].map(([day, list]) =>
    `<div class="day"><h2>${esc(fmtDay.format(new Date(day + 'T00:00:00')))}</h2>${list.map(item).join('')}</div>`
  ).join('');
}

// ---------- Chat ----------

function offerCard(e, o) {
  const d = o.data;
  const s = chosen(o);
  const specs = [s.passengers && `${s.passengers} Sitze`, s.bags && `${s.bags} Koffer`, s.transmission, s.electric && 'Elektro'].filter(Boolean);
  const accepted = state.accepted.has(e.id);
  const alts = [d.suggestion, ...d.alternatives].filter((a) => a && a.id !== s.id).slice(0, 3);
  return `<article class="offer-card">
    <div class="offer-top">
      ${s.image ? `<img src="${esc(s.image)}" alt="${esc(s.title)}" width="240" height="160">` : ''}
      <div class="offer-head">
        <h3>${esc(s.title)}</h3>
        <p class="muted">${esc(s.subtitle || '')}</p>
        <ul class="specs">${specs.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
      </div>
    </div>
    <dl class="offer-facts">
      <div><dt>Abholung</dt><dd>${esc(d.station.title)}<br><span class="muted">${fmtShort.format(new Date(d.pickup))}</span></dd></div>
      <div><dt>Rückgabe</dt><dd>${esc(d.station.title)}<br><span class="muted">${fmtShort.format(new Date(d.return))}</span></dd></div>
      <div><dt>Öffnungszeiten</dt><dd>${esc(d.station.hours || 'unbekannt')}</dd></div>
      <div><dt>Kostenstelle</dt><dd>${esc(d.employee.cost_center)}</dd></div>
    </dl>
    <div class="offer-foot">
      <div class="price"><strong>${eur.format(s.price_total)}</strong><span class="muted">gesamt · ${eur.format(s.price_day)} pro Tag</span></div>
      <span class="badge ${s.compliant ? 'badge-ok' : 'badge-warn'}">${esc(s.reason)}${s.compliant ? ` (max. ${d.guidelines.max_price_per_day} €/Tag)` : ''}</span>
    </div>
    ${accepted ? '' : `<div class="offer-actions">
      <button type="button" class="btn btn-primary" data-action="accept">Angebot annehmen</button>
      ${alts.length ? `<div class="alts"><span class="muted">Oder:</span>${alts.map((a) => `<button type="button" class="chip" data-action="pick" data-offer="${esc(a.id)}">${esc(a.title)} · ${eur.format(a.price_day)}</button>`).join('')}</div>` : ''}
    </div>`}
  </article>`;
}

function renderChat() {
  const e = state.events.find((x) => x.id === state.selected);
  $('chat-empty').hidden = !!e;
  $('chat-body').hidden = !e;
  $('composer').hidden = !e;
  if (!e) return;
  $('chat-context').innerHTML = `<h2>${esc(e.title)}</h2><p class="muted">${esc(fmtDay.format(new Date(e.start)))} · ${timeRange(e)}</p><p class="item-meta">${icon.pin}${esc(e.location)}</p>`;
  const o = state.offers.get(e.id);
  const msgs = [];
  if (!o || o.status === 'loading') {
    msgs.push(`<div class="msg msg-agent"><span class="spinner" aria-hidden="true"></span>Ich suche das passende Auto für deinen Termin …</div>`);
  } else if (o.status === 'error') {
    msgs.push(`<div class="msg msg-agent">Ich konnte gerade kein Angebot laden: ${esc(o.error)}</div>`);
  } else {
    const s = chosen(o);
    msgs.push(`<div class="msg msg-agent">Für <strong>${esc(e.title)}</strong> habe ich dir ein Auto rausgesucht. ${esc(o.data.note)} ${s?.compliant ? 'Das Angebot liegt im Budget deiner Firma.' : 'Achtung: Das Angebot liegt über dem Budget deiner Firma.'}</div>`);
    if (s) msgs.push(offerCard(e, o));
    if (state.accepted.has(e.id)) {
      msgs.push(`<div class="msg msg-user">Angebot annehmen</div>`);
      msgs.push(`<div class="msg msg-agent">Erledigt. Ich habe den ${esc(s.title)} zur Freigabe an ${esc(o.data.employee.approver)} geschickt, Kostenstelle ${esc(o.data.employee.cost_center)}. Du bekommst Bescheid, sobald er freigibt.</div>`);
    }
  }
  $('thread').innerHTML = msgs.join('');
  $('chat-body').scrollTop = $('chat-body').scrollHeight;
}

// ---------- Ablauf ----------

async function fetchOffer(id) {
  state.offers.set(id, { status: 'loading' });
  try {
    state.offers.set(id, { status: 'ok', data: await loadOffer(id) });
  } catch (err) {
    state.offers.set(id, { status: 'error', error: err.message });
  }
  renderInbox();
  if (state.selected === id) renderChat();
}

function select(id) {
  state.selected = id;
  renderInbox();
  renderChat();
  if (matchMedia('(max-width: 900px)').matches) document.querySelector('.chat').scrollIntoView({ behavior: 'smooth' });
}

$('list').addEventListener('click', (ev) => {
  const b = ev.target.closest('.item-trip');
  if (b) select(b.dataset.id);
});

$('thread').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-action]');
  const o = state.offers.get(state.selected);
  if (!b || !o?.data) return;
  if (b.dataset.action === 'accept') state.accepted.add(state.selected);
  if (b.dataset.action === 'pick') o.data.picked = [o.data.suggestion, ...o.data.alternatives].find((a) => a.id === b.dataset.offer);
  renderInbox();
  renderChat();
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
  state.events = data.events;
  const trips = state.events.filter(needsCar);
  trips.forEach((e) => state.offers.set(e.id, { status: 'loading' }));
  renderInbox();
  if (trips[0]) select(trips[0].id);
  // ponytail: Angebote nacheinander laden, um den MCP nicht zu fluten
  for (const e of trips) await fetchOffer(e.id);
}
init();
