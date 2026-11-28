// UI-Schicht: Fahrten (links), Buchungs-Chat (Mitte), Buchung (rechts) und die Freigaben für den Chef.
// Daten kommen aus api.js, Aussehen aus styles.css. Keine fetch-Aufrufe hier.
import { loadCases, loadCase, createCase, deleteCase, devVersion, loadConnectors, disconnectConnector, loadActivity, sendMessage, sendAction, checkout, retryCase, loadApprovals, decide, authError, initialRole,
  loadRules, addRule, addRuleText, deleteRule, uploadRulesPdf } from './api.js';

const $ = (id) => document.getElementById(id);
const fmtDay = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
const fmtShort = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
const fmtDow = new Intl.DateTimeFormat('en-GB', { weekday: 'short' });
const fmtTime = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });
const eur = new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'EUR' });
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const date = (s) => new Date(s.length === 10 ? `${s}T00:00:00` : s);
const when = (s) => `${fmtShort.format(date(s))}, ${fmtTime.format(date(s))}`;
const city = (loc) => (loc || '').split(',').pop().replace(/\d{5}/, '').trim() || loc || '';
const act = (action, label) => `data-act="${esc(JSON.stringify(action))}" data-label="${esc(label)}"`;
const rich = (t) => esc(t).split(/\n{2,}/).map((p) => `<p>${p.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\n/g, '<br>')}</p>`).join('');

const svg = (d, size = 16, sw = 2) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const I = {
  home: (s) => svg('<path d="M4 11.500 12 5l8 6.500V20a1 1 0 0 1-1 1h-5v-6h-4v6H5a1 1 0 0 1-1-1Z"/>', s),
  pin: (s) => svg('<path d="M12 21s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12Z"/><circle cx="12" cy="9" r="2.5"/>', s),
  cal: (s) => svg('<rect x="3" y="4.5" width="18" height="16" rx="2.5"/><path d="M3 9.5h18M8 2.5v4M16 2.5v4"/>', s),
  key: (s) => svg('<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 6l3 3M14.5 8.5l2 2"/>', s),
  back: (s) => svg('<path d="M4 12a8 8 0 1 0 2.6-5.9"/><path d="M4 4v5h5"/>', s),
  shield: (s) => svg('<path d="M12 3 5 6v5.5c0 4.3 2.9 7.6 7 9.5 4.1-1.9 7-5.2 7-9.5V6Z"/>', s),
  tag: (s) => svg('<path d="M3.5 12.5V4.5h8l9 9-8 8Z"/><circle cx="8" cy="9" r="1.4"/>', s),
  user: (s) => svg('<circle cx="12" cy="8" r="3.6"/><path d="M4.5 20.5c.8-4 3.8-6 7.5-6s6.700 2 7.500 6"/>', s),
  check: (s, w) => svg('<path d="m5 12.5 4.5 4.5L19 7.500"/>', s, w ?? 2.6),
  x: (s) => svg('<path d="M6 6l12 12M18 6 6 18"/>', s, 2.6),
  alert: (s) => svg('<path d="M12 4 2.5 20h19Z"/><path d="M12 10v4.500M12 17.500v.01"/>', s),
  bolt: (s) => svg('<path d="M13 2.500 5 13.500h6l-1 8 8-11h-6Z"/>', s),
  plane: (s) => svg('<path d="M10.500 13.500 3 11l1.500-1.500 7 1 4-4.500c1-1 2.500-1.500 3.500-.5s.5 2.500-.5 3.500l-4.500 4 1 7L13.500 21 11 13.500"/>', s),
  train: (s) => svg('<rect x="5" y="3" width="14" height="14" rx="3"/><path d="M5 11h14M9 21l1.500-4M15 21l-1.500-4"/><circle cx="9" cy="14" r=".7"/><circle cx="15" cy="14" r=".7"/>', s),
  car: (s) => svg('<path d="M5 16.500V12l2-5h10l2 5v4.500M3.500 12h17M7 16.500v2M17 16.500v2"/>', s),
  clock: (s) => svg('<circle cx="12" cy="12" r="8.500"/><path d="M12 7.500V12l3 2"/>', s),
};
const stationIcon = (type) => (type === 'airport' ? I.plane(15) : type === 'train_station' ? I.train(15) : I.car(15));
const errorText = {
  setup: 'Google is not set up yet: GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are missing from .env. See the README, then restart the server.',
};

const state = {
  role: initialRole(), cases: [], employee: null, selected: null, detail: null, busy: false,
  seen: new Set(), shown: null, approvalsKey: '',
  rules: null, person: 'company', fresh: new Set(), ruleNote: '',
};

// ---------- Bewegung: Helfer ----------
// Jede Bewegung erklärt eine Veränderung oder bestätigt eine Handlung. Aussehen und Dauer stehen in styles.css ("Bewegung: Ergänzungen"),
// hier steht nur, was gemessen oder gemerkt werden muss. Alles liegt im Objekt fx, damit die Namen nirgends kollidieren.
// Bei reduzierter Bewegung entfällt jeder Ortswechsel und der Endzustand steht sofort, Zählwerk und Ansichtswechsel blenden kurz über.
const fx = {
  spring: 'cubic-bezier(.2, .9, .25, 1)', // wie --spring in styles.css
  // Weite Wege (über 80 px): kritisch gedämpfte Feder aus dem Stand, ohne Überschwingen. Fährt weich an, statt loszuspringen.
  travel: CSS.supports('animation-timing-function', 'linear(0, 1)') ? 'linear(0, .108, .306, .498, .653, .768, .849, .903, .94, .963, .978, .988, .994, .998, 1)' : 'cubic-bezier(.3, .6, .2, 1)',
  ease: (dist) => (dist > 80 ? { duration: 520, easing: fx.travel } : { duration: 380, easing: fx.spring }),
  still: () => matchMedia('(prefers-reduced-motion: reduce)').matches,
  rolling: new WeakMap(),

  // Klasse für eine einmalige Bewegung setzen und danach wieder entfernen, damit nichts hängen bleibt.
  once(el, cls, ms = 700) {
    if (!el) return;
    el.classList.add(cls);
    setTimeout(() => el.classList.remove(cls), ms);
  },

  // Zählwerk: nur die Ziffern, die sich geändert haben, rollen an ihren Platz, der Rest steht still.
  // el zeigt schon den neuen Text, was ist der Text davor. Die alte Ziffer liegt als ::after über der neuen (data-was),
  // der Text des Elements stimmt also jederzeit. Nach der Bewegung steht wieder reiner Text da.
  roll(el, was) {
    const now = el?.textContent;
    if (!el || was == null || was === now || el.childElementCount) return;
    const a = was.split(/(\d+)/);
    const b = now.split(/(\d+)/);
    // Gleicher Aufbau (gleiche Wörter, gleich viele Zahlen): jede Zahl für sich, rechtsbündig. Sonst nur, wenn sich allein Ziffern geändert haben.
    const same = a.length === b.length && b.every((t, i) => i % 2 || t === a[i]);
    const bare = (s) => s.replace(/[\d.,]/g, '');
    if (!same && bare(was) !== bare(now)) return;
    const amount = (s) => parseFloat(s.replace(/,/g, '').replace(/[^\d.-]/g, '')); // en-GB: Komma trennt Tausender
    const dir = amount(now) < amount(was) ? -1 : 1; // mehr rollt nach oben, weniger nach unten
    const cells = [];
    const frag = document.createDocumentFragment();
    (same ? b.map((t, i) => [t, a[i]]) : [[now, was]]).forEach(([t, old]) => {
      let plain = '';
      [...t].forEach((ch, i) => {
        const o = old[i + old.length - t.length] ?? '';
        if (ch === o || !/\d/.test(ch)) {
          plain += ch;
          return;
        }
        if (plain) frag.append(plain);
        plain = '';
        const cell = document.createElement('span');
        cell.className = 'rd';
        cell.dataset.was = /\d/.test(o) ? o : '';
        const digit = document.createElement('span');
        digit.className = 'rd-n';
        digit.textContent = ch;
        cell.append(digit);
        frag.append(cell);
        cells.push(cell);
      });
      if (plain) frag.append(plain);
    });
    if (!cells.length) return;
    // Die hinterste Stelle rollt zuerst, wie bei einem Zählwerk
    cells.reverse().forEach((c, i) => {
      c.style.setProperty('--rd', `${Math.min(i, 3) * 28}ms`);
      c.style.setProperty('--ry', dir);
    });
    el.replaceChildren(frag);
    const token = {};
    fx.rolling.set(el, token);
    setTimeout(() => {
      if (fx.rolling.get(el) !== token) return;
      fx.rolling.delete(el);
      if (el.querySelector('.rd')) el.textContent = now;
    }, 700);
  },
  // Zahlen vor dem Neuzeichnen merken (numbers) und danach nur die geänderten rollen lassen (rollAll).
  numbers(root, sel, key = (n, i) => i) {
    return new Map([...root.querySelectorAll(sel)].map((n, i) => [key(n, i), n.textContent]));
  },
  rollAll(root, sel, was, key = (n, i) => i) {
    root.querySelectorAll(sel).forEach((n, i) => fx.roll(n, was.get(key(n, i))));
  },
  // Text setzen. Hat sich nur eine Zahl darin geändert, rollt sie.
  say(el, text) {
    const was = el.textContent;
    if (was === text) return;
    el.textContent = text;
    if (was && el.offsetParent) fx.roll(el, was);
  },
  // Zähler im Rollenumschalter: erscheint mit einem Pop (styles.css), eine geänderte Zahl rollt.
  badge(n) {
    const el = $('approval-count');
    const shown = !el.hidden;
    el.hidden = !n;
    if (shown && n) fx.say(el, String(n));
    else el.textContent = n;
  },

  // Gleiten: places() merkt sich vor dem Neuzeichnen, wo die Teile stehen, glide() lässt sie danach von dort an ihren neuen Platz gleiten.
  // Additiv (composite: add): ein Druckzustand oder eine zweite Bewegung auf demselben Teil bleibt erhalten.
  // ghost: Teile, die es nach dem Neuzeichnen nicht mehr gibt, blenden an ihrer alten Stelle aus, statt zu verschwinden.
  key: (n) => n.dataset.id || `${n.classList[0]}:${n.matches('.open-item') ? n.textContent : ''}`,
  places(root, sel) {
    return new Map([...root.querySelectorAll(sel)].map((n) => [fx.key(n), { box: n.getBoundingClientRect(), node: n }]));
  },
  glide(root, sel, was, ghost = '') {
    if (fx.still() || !was?.size) return;
    const nodes = [...root.querySelectorAll(sel)];
    const seen = new Set(nodes.map(fx.key));
    const gone = ghost ? [...was.entries()].filter(([k, v]) => !seen.has(k) && v.box.width && v.node.matches(ghost)).map(([, v]) => v) : [];
    // Erst löst sich auf, was wegfällt, dann schließen die übrigen die Lücke: so kreuzt sich nichts
    const delay = gone.length ? 110 : 0;
    nodes.forEach((n) => {
      const a = was.get(fx.key(n))?.box;
      const b = n.getBoundingClientRect();
      if (!a || !a.width || !b.width) return;
      const dx = a.left - b.left;
      const dy = a.top - b.top;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
      n.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'translate(0px, 0px)' }], { ...fx.ease(Math.hypot(dx, dy)), delay, fill: 'backwards', composite: 'add' });
    });
    const base = root.getBoundingClientRect();
    gone.forEach(({ box, node }) => {
      const g = node.cloneNode(true);
      g.classList.add('is-ghost');
      g.setAttribute('aria-hidden', 'true');
      g.tabIndex = -1;
      g.style.setProperty('left', `${box.left - base.left - root.clientLeft}px`);
      g.style.setProperty('top', `${box.top - base.top - root.clientTop}px`);
      root.append(g);
      g.animate([{ opacity: 1, transform: 'scale(1)' }, { opacity: 0, transform: 'scale(.92)' }], { duration: 170, easing: 'cubic-bezier(.4, 0, 1, 1)', fill: 'forwards' })
        .finished.then(() => g.remove(), () => g.remove());
    });
  },

  // Antwort per Chip: die eigene Blase löst sich vom angetippten Chip und gleitet an ihren Platz rechts.
  // Der Klick merkt sich den Chip (from), pending() holt ihn ab. Getippte Nachrichten steigen mit dem Verlauf hinter dem Eingabefeld auf.
  origin: null,
  from(el) {
    fx.origin = el?.matches('.chip') ? { box: el.getBoundingClientRect(), at: performance.now() } : null;
  },
  fly(bubble) {
    const from = fx.origin && performance.now() - fx.origin.at < 250 ? fx.origin.box : null;
    fx.origin = null;
    if (!bubble || !from || fx.still()) return;
    const to = bubble.getBoundingClientRect();
    if (!to.width || !from.width) return;
    bubble.parentElement.classList.add('is-flown');
    const dx = from.left - to.left;
    const dy = from.top + from.height / 2 - (to.top + to.height / 2);
    const frames = [
      { transform: `translate(${dx}px, ${dy}px) scale(.88)`, transformOrigin: '0 50%' },
      { transform: 'translate(0px, 0px) scale(1)', transformOrigin: '0 50%' },
    ];
    fx.flight = { frames, at: performance.now(), how: fx.ease(Math.hypot(dx, dy)) };
    bubble.animate(frames, fx.flight.how);
  },
  // Kommt die Antwort, bevor die Blase gelandet ist, ersetzt renderThread die vorläufige Blase durch die echte: die fliegt von derselben Stelle weiter.
  flight: null,
  land(bubble) {
    const f = fx.flight;
    fx.flight = null;
    if (!f || !bubble || fx.still()) return;
    const gone = performance.now() - f.at;
    if (gone < f.how.duration) bubble.animate(f.frames, f.how).currentTime = gone;
  },

  // Ansichtswechsel (Rolle, Bereich des Chefs): der Inhalt blendet über, statt hart zu schneiden. Die Kopfzeile bleibt dabei stehen (styles.css).
  // Klicks gehen während der Blende durch, ein zweiter Wechsel lenkt einfach um. Ohne View Transitions wechselt die Ansicht sofort.
  swap(change) {
    if (!document.startViewTransition) return void change();
    const t = document.startViewTransition(change);
    [t.ready, t.finished, t.updateCallbackDone].forEach((p) => p.catch(() => {}));
  },

  // Schiene vor dem Neuzeichnen: wo jede Fahrt steht, welchen Preis und welchen Status sie zeigt.
  railBefore(list) {
    const rows = new Map([...list.querySelectorAll('button.case')].map((n) => [n.dataset.id, {
      price: n.querySelector('.case-price')?.textContent,
      line: n.querySelector('.case-line')?.firstElementChild?.textContent,
      alert: !!n.querySelector('.tag-alert'),
    }]));
    return { rows, boxes: fx.places(list, 'button.case') };
  },
  // Schiene nach dem Neuzeichnen: beim ersten Mal erscheinen die Fahrten gestaffelt. Danach bewegt sich nur, was sich geändert hat:
  // eine neue Fahrt steigt ein, die übrigen rücken an ihren Platz, ein geänderter Preis rollt, ein neuer Status rückt ein, eine neue Meldung tönt die Zeile kurz.
  railWas: null,
  railAfter(list) {
    if (!fx.railWas) return;
    const { was, first } = fx.railWas;
    fx.railWas = null;
    list.classList.toggle('is-boot', first);
    if (first) return void setTimeout(() => list.classList.remove('is-boot'), 900);
    fx.glide(list, 'button.case', was.boxes);
    list.querySelectorAll('button.case').forEach((n) => {
      const old = was.rows.get(n.dataset.id);
      if (!old) return fx.once(n, 'is-new', 500);
      fx.roll(n.querySelector('.case-price'), old.price);
      const tag = n.querySelector('.case-line')?.firstElementChild;
      if (tag && tag.textContent !== old.line) fx.once(tag, 'is-shift', 500);
      if (!old.alert && n.querySelector('.tag-alert')) fx.once(n, 'is-alerted', 2000);
    });
  },
};

// ---------- Schiene: Fahrten ----------

const fmtMonth = new Intl.DateTimeFormat('en-GB', { month: 'short' });
const SPIN = '<span class="spinner" aria-hidden="true"></span>';
const rail = { html: '', shown: null }; // zuletzt gezeichnete Liste und zuletzt in Sicht gerollte Fahrt
// Entscheidungs-Stapel (Logik weiter unten): offene Grundfragen aller Fahrten, je eine Karte in der Mitte anstelle des Chats.
const stack = { open: false, data: null, items: [], done: 0, sending: 0, queue: Promise.resolve(), caseId: null, sig: '', card: '', side: '', booked: null, busy: false, error: '', failed: [], shownAt: 0, ready: new Set(), fresh: new Map() };

// Statuszeile einer Fahrt: immer Zeichen plus Text, rechts der Preis.
function caseLine(c) {
  const price = c.price_total != null ? `<span class="case-price">${eur.format(c.price_total)}</span>` : '';
  if (c.done) return c.alert ? `<span class="tag tag-alert"><i></i>Receipt ready</span>${price}` : `<span class="tag tag-closed">${RECEIPT}Returned, receipt in chat</span>${price}`; // Auto zurück, Buchungsbeleg im Chat (keine Abrechnung: die kommt von SIXT)
  if (c.updates?.action) return `<span class="tag tag-alert"><i></i>New info</span>${price}`; // Quelle hat etwas gemeldet, das eine Entscheidung braucht
  if (c.alert) return `<span class="tag tag-alert"><i></i>New update</span>${price}`; // Orca hat sich von selbst gemeldet
  if (c.updates?.unseen && c.id !== state.selected) return `<span class="tag tag-info"><i></i>New info</span>${price}`; // schon übernommen, nur noch nicht gesehen
  if (c.status === 'draft') return '<span class="tag tag-ask"><i></i>Sort out in chat</span>';
  if (c.status === 'preparing') return `<span class="tag tag-prep">${SPIN}Building proposal</span>`;
  if (c.status === 'error') return `<span class="tag tag-no">${I.x(13)}No offer</span>`;
  if (c.status === 'pending') return `<span class="tag tag-wait">${I.clock(13)}Awaiting approval</span>${price}`; // Dauerzustand: Uhr statt Kreisel
  if (c.status === 'approved') return `<span class="tag tag-done">${I.check(13, 3)}Reserved</span>${price}`;
  if (c.status === 'declined') return `<span class="tag tag-no">${I.x(13)}Declined</span>${price}`;
  if (c.open_questions) return `<span class="tag tag-ask"><i></i>${c.open_questions === 1 ? '1 open question' : `${c.open_questions} open questions`}</span>${price}`;
  if (stackReady(c)) return `<span class="tag tag-ready${stackFresh(c.id) ? ' is-new' : ''}" title="${esc(c.car)}">${I.check(13, 3)}Done</span>${price}`; // im Stapel geklärt
  // Vorschlag steht und nichts ist offen: die Liste nennt den nächsten Schritt, das Auto steht rechts in der Buchung (und hier im Tooltip).
  if (c.status === 'open' && c.car) return `<span class="tag tag-ready" title="${esc(c.car)}">${I.check(13, 3)}Ready to book</span>${price}`;
  return `<span class="case-car">${I.car(14)}<span>${esc(c.car || '')}</span></span>${price}`;
}

// Stand auf einen Blick, die ganze Kachel trägt die Farbe (auch in der eingeklappten Schiene): gebucht grün, alles, was noch aussteht, rot, beim Chef neutral.
function caseState(c) {
  if (c.done || c.status === 'approved') return 'booked';
  if (c.status === 'pending') return 'waiting';
  if (c.status === 'preparing') return '';
  return 'todo';
}

// Eine Fahrt. Termine, die über dieselbe Fahrt laufen (status 'linked'), sitzen als Zeile in ihrer Karte.
const TRASH = svg('<path d="M4.500 7h15M10 11v6M14 11v6M6.500 7l.800 11.200A2 2 0 0 0 9.300 20h5.400a2 2 0 0 0 2-1.800L17.500 7M9.500 7V5.500A1.500 1.500 0 0 1 11 4h2a1.500 1.500 0 0 1 1.500 1.500V7"/>', 15);

function caseRow(c) {
  const d = date(c.start);
  const head = c.status === 'draft' ? `<span class="case-date case-new">${svg('<path d="M12 5v14M5 12h14"/>', 20, 2.6)}<span class="case-month">New</span></span>` : `<span class="case-date"><span class="case-dow">${esc(fmtDow.format(d).replace('.', ''))}</span><span class="case-day num">${d.getDate()}</span><span class="case-month">${esc(fmtMonth.format(d).replace('.', ''))}</span></span>`;
  const del = `<button type="button" class="case-del" data-del="${esc(c.id)}" aria-label="Delete entry: ${esc(c.title)}" title="Remove from Orca, your calendar stays unchanged">${TRASH}<span>Delete</span></button>`;
  if (c.status === 'linked') {
    return `<div class="case-item"><div class="case case-linked">${head}<span class="case-body"><span class="case-title">${esc(c.title)}</span><span class="case-place">Covered by the trip before</span></span></div>${del}</div>`;
  }
  // Termine, die über diese Fahrt mitlaufen (zweiter Termin am Tag, durchgemietet), haben keinen eigenen Eintrag: ihr Ort steht als weiteres Ziel in der Ortszeile.
  const also = state.cases.filter((x) => x.status === 'linked' && x.linked_to === c.id);
  const place = c.status === 'draft' ? 'No calendar event' : [c.city || city(c.location), ...also.map((x) => x.city || city(x.location))].filter(Boolean).join(', then ');
  const st = caseState(c);
  return `<div class="case-item"><button type="button" class="case" data-id="${esc(c.id)}"${st ? ` data-state="${st}"` : ''}>
    ${head}
    <span class="case-body"><span class="case-title">${esc(c.title)}</span><span class="case-place"${also.length ? ` title="${esc(`With: ${also.map((x) => x.title).join(', ')}`)}"` : ''}>${esc(place)}</span><span class="case-line">${caseLine(c)}</span></span>
  </button>${del}</div>`;
}

// Zeichnet die Liste nur neu, wenn sich etwas geändert hat: Fokus, Hover und laufende Kreisel bleiben über den 2-Sekunden-Takt erhalten.
// Die Auswahl ist nur ein Attribut, deshalb blendet die weiße Karte per Transition um.
function renderRail() {
  const list = $('list');
  const ids = new Set(state.cases.map((c) => c.id));
  const rows = state.cases.filter((c) => c.status !== 'linked' || !ids.has(c.linked_to));
  const n = state.cases.filter((c) => c.status !== 'linked').length;
  fx.say($('count'), n === 1 ? '1 upcoming' : `${n} upcoming`);
  const html = rows.length ? rows.map(caseRow).join('') : '<p class="rail-loading">No off-site meetings in the next twelve weeks.</p>';
  if (html !== rail.html) {
    const focus = list.contains(document.activeElement) ? document.activeElement.dataset.id : null;
    fx.railWas = { was: fx.railBefore(list), first: !rail.html };
    rail.html = html;
    list.innerHTML = html;
    if (focus) [...list.querySelectorAll('button.case')].find((b) => b.dataset.id === focus)?.focus({ preventScroll: true });
  }
  list.querySelectorAll('button.case').forEach((b) => b.setAttribute('aria-current', b.dataset.id === state.selected));
  markStackRail(list);
  fx.railAfter(list); // erst jetzt messen: die Auswahl ist gesetzt, sonst blendet die gewählte Zeile bei jedem Neuzeichnen um
  if (state.selected !== rail.shown) {
    const cur = list.querySelector('.case[aria-current="true"]');
    if (cur) {
      rail.shown = state.selected;
      cur.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }
  const pending = state.cases.filter((c) => c.status === 'pending').length;
  fx.badge(pending);
}

// ---------- Widgets im Chat ----------

// Orca im Chat: einfarbig, Orange bleibt der Buchung vorbehalten.
const AVATAR = '<img class="avatar" src="/static/orca.svg" alt="" width="32" height="32">';
const agentMsg = (body, cls = '', mid = '') => `<div class="msg msg-agent ${cls}"${mid ? ` data-mid="${esc(mid)}"` : ''}>${AVATAR}<div class="msg-body">${body}</div></div>`;
// Wartezustand: drei Punkte, daneben der aktuelle Schritt aus dem Live-Protokoll, darüber die erledigten (siehe watchActivity).
// Vorschlag wird gebaut (status preparing): dasselbe Protokoll wie beim Warten auf eine Antwort, die Schritte kommen aus loadActivity (watchBuild).
const BUILDING = '<div class="live" role="status" aria-label="Orca is building your proposal"><ol class="live-done"></ol><div class="live-now"><span class="typing" aria-hidden="true"></span><span class="live-text"><span class="live-step">Building your proposal</span></span></div></div>';
const TYPING = '<div class="msg-text say" aria-live="off" hidden></div><div class="live" role="status" aria-label="Orca is working"><ol class="live-done"></ol><div class="live-now"><span class="typing" aria-hidden="true"></span><span class="live-text"><span class="typing-label"><span>Orca is on it</span><span>Just a moment</span></span></span></div></div>';
const chevron = { left: svg('<path d="m15 5-7 7 7 7"/>', 18, 2.4), right: svg('<path d="m9 5 7 7-7 7"/>', 18, 2.4), down: svg('<path d="m5 9 7 7 7-7"/>', 18, 2.4) };
const deltaText = (delta) => (Math.abs(delta) < 0.005 ? 'same price' : `${delta > 0 ? '+' : '−'}${eur.format(Math.abs(delta))}`);
const PICKED = `${I.check(13, 3)}Selected`;

// Fahrzeugkarte im SIXT-Stil: Name in Versalien oben, Auto auf der dunklen Bühne, Preis unten.
function offerCard(o, currentId, allElectric = false) {
  const on = o.id === currentId;
  // "Elektro" nur, wenn es etwas unterscheidet: Sind alle Autos der Auswahl elektrisch, sagt es schon der Titel.
  const flags = [o.electric && !allElectric && '<span class="flag flag-ev">Electric</span>', !o.compliant && '<span class="flag flag-over">Over budget</span>'].filter(Boolean).join('');
  const spec = [o.passengers && `${o.passengers} seats`, o.transmission].filter(Boolean).join(' · ');
  return `<button type="button" class="offer" aria-pressed="${on}" data-offer="${esc(o.id)}" data-total="${Number(o.price_total) || 0}" ${act({ type: 'select_offer', offer_id: o.id }, `Take ${o.title}`)}>
    <span class="offer-head"><span class="offer-name">${esc(o.title)}</span><span class="offer-spec">${esc(spec)}</span>${flags ? `<span class="offer-flag">${flags}</span>` : ''}</span>
    <span class="offer-stage${o.image ? '' : ' is-noimg'}">${o.image ? `<img src="${esc(o.image)}" alt="" decoding="async">` : I.car(44)}</span>
    <span class="offer-foot"><span class="offer-price"><b>${eur.format(o.price_day)}</b><small>per day</small></span><span class="offer-delta">${on ? PICKED : esc(deltaText(o.delta))}</span></span>
  </button>`;
}

// Zeitleiste: Uhrzeit groß, der Tag nur dort, wo er wechselt.
function timeline(items) {
  let lastDay = '';
  return `<ol class="timeline">${items.map((s) => {
    const m = /^(.*?)[\s,]*(\d{1,2}:\d{2})$/.exec(s.time || '');
    const day = m ? m[1] : '';
    const showDay = day && day !== lastDay;
    lastDay = day || lastDay;
    return `<li${showDay ? ' class="has-day"' : ''}><span class="t-time">${showDay ? `<b class="t-date">${esc(day)}</b>` : ''}<b>${esc(m ? m[2] : s.time)}</b></span><span class="t-rail"><span class="t-dot ${s.cls || ''}">${s.icon || ''}</span></span><span class="t-main"><span class="t-label">${esc(s.label)}</span>${s.sub ? `<span class="t-sub">${esc(s.sub)}</span>` : ''}</span></li>`;
  }).join('')}</ol>`;
}

// Streckengrafik: Die Linie wird in der Breite gestreckt (zwei SVGs ohne festes Seitenverhältnis),
// Punkte und Beschriftung sitzen in Prozent darüber und bleiben so bei jeder Breite gleich groß.
function routeSvg(w) {
  const H = 130;
  const total = Math.max(w.distance_km, 1);
  const y = (t) => 66 + 7 * Math.sin(t * Math.PI * 1.6 - 0.4);
  const pct = (t) => `${(t * 100).toFixed(1)}%`;
  const d = Array.from({ length: 41 }, (_, i) => `${i ? 'L' : 'M'}${i * 25} ${y(i / 40).toFixed(1)}`).join('');
  const line = (cls) => `<svg class="${cls}" viewBox="0 0 1000 ${H}" preserveAspectRatio="none" aria-hidden="true"><path d="${d}"/></svg>`;
  const dense = w.stops.length > 3;
  const stops = w.stops.map((s) => {
    const t = Math.min(1, Math.max(0, s.km / total));
    const at = Math.min(9, Math.max(1, Math.round(t * 10)));
    return `<svg x="${pct(t)}" y="${y(t).toFixed(1)}"><g class="route-stop" data-at="${at}"><circle r="13"/><path d="M1.500-7.500-4.500 1.500h4l-1 6 6-9h-4Z"/></g></svg>
      <g class="route-label" data-at="${at}"><text class="route-near" x="${pct(t)}" y="104" text-anchor="middle">${esc(s.near)}</text>${dense ? '' : `<text x="${pct(t)}" y="122" text-anchor="middle">km ${s.km}<tspan class="route-min"> · ${s.minutes} min</tspan></text>`}</g>`;
  }).join('');
  const label = `Route from ${w.from} to ${w.to}, ${w.distance_km} kilometers, ${w.stops.length === 1 ? 'one charging stop' : `${w.stops.length} charging stops`}`;
  return `<div class="route">${line('route-track')}${line('route-ink')}
    <svg class="route-marks" role="img" aria-label="${esc(label)}">
      <text class="route-place" x="0" y="14" dx="-7">${esc(w.from)}</text><text x="0" y="33" dx="-7">Start, fully charged</text>
      <text class="route-place" x="100%" y="14" dx="7" text-anchor="end">${esc(w.to)}</text><text x="100%" y="33" dx="7" text-anchor="end">Arrive after ${w.distance_km} km</text>
      <svg x="0" y="${y(0).toFixed(1)}"><circle class="route-start" r="7"/></svg>
      ${stops}
      <svg x="100%" y="${y(1).toFixed(1)}"><g class="route-end"><circle class="route-ping" r="7"/><circle r="6.500"/></g></svg>
    </svg></div>`;
}

// Kilometer-Check: Inklusiv-Kilometer gegen die geschätzte Strecke, der Überhang steht daneben.
function kmCheck(w) {
  const base = (w.options || []).find((p) => p.included_km != null);
  if (!w.trip_km || !base) return '';
  const incl = base.included_km;
  const over = Math.max(0, w.trip_km - incl);
  const part = Math.round((Math.min(w.trip_km, incl) / Math.max(w.trip_km, incl, 1)) * 1000) / 10;
  const label = over ? `${incl} kilometers included, route about ${w.trip_km} kilometers, ${over} kilometers over` : `Route about ${w.trip_km} kilometers, ${incl} kilometers included`;
  return `<div class="kmc${over ? ' is-over' : ''}">
      <div class="verdict">${esc(w.verdict || `Route about ${w.trip_km} km`)}</div>
      <svg class="kmc-bar" viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="${esc(label)}"><rect class="kmc-in" width="${part}" height="10"/>${over ? `<rect class="kmc-over" x="${part}" width="${100 - part}" height="10"/>` : ''}</svg>
      <div class="kmc-legend">${over
    ? `<span><i class="kmc-dot"></i><b>${incl} km</b> included</span><span><i class="kmc-dot is-over"></i><b>${over} km</b> over, route about ${w.trip_km} km</span>`
    : `<span><i class="kmc-dot"></i><b>About ${w.trip_km} km</b> route</span><span><i class="kmc-dot is-free"></i><b>${incl - w.trip_km} km</b> to spare</span>`}</div>
    </div>`;
}

// Kartenbühne im Chat: OpenStreetMap-Kacheln (über /api/tile, gecacht) im dunklen Ton der Bühne, darauf die Route in Orange, ohne Kartenbibliothek.
// Norden ist immer oben. Die Pillen stehen immer über oder unter ihrem Marker.
// Zwei Ebenen: Kacheln und Route skalieren mit der Breite (viewBox). Marker und Pillen sitzen in Prozent darüber
// und bleiben bei jeder Breite gleich groß (13px Schrift auch auf dem Beamer). Darunter die Kennzahlen in der Display-Schrift.
// m = { line: [[lat, lon], ...], real, points: [{ kind, label, lat, lon, time }], legs: [{ line, real }], stops: [{ lat, lon, near, near_km, km, at }] }
// o = { label (Text für Screenreader), figs: [[Beschriftung, Wert als HTML]], head (HTML über der Karte) }
// Grundlinie der Pillenschrift: Mitte der 26-px-Pille plus halbe Versalhöhe (13 px Helvetica, ca. 0,7 em). dominant-baseline="central"
// erbt Firefox/Zen nicht in den tspan der Uhrzeit, die Zeit rutschte dort tiefer als der Name.
const TAG_BASE = 17.5;
const MAP = {
  w: 640, h: 320, side: 36, edge: 26, tag: 78, // Rand seitlich, Rand oben und unten ohne Pille, Platz für eine Pille über oder unter einem Marker
  // Ton der Kacheln (OpenStreetMap, hell und bunt) als SVG-Filter, in drei Schritten:
  // 1. Aus den Farben wird eine Zahl je Bildpunkt: umgekehrte Helligkeit plus Blau minus Rot. Gewässer und kleine Straßen landen bei 0,
  //    Land bei 0,1, Wald bei 0,29, Bundesstraßen bei 0,49, Autobahnen bei 0,62.
  // 2. Eine Kurve legt diese Zahl in den Ton der Bühne (Stützpunkte: [Zahl, Helligkeit im Bild]): Land dunkelgrau, Gewässer dunkler,
  //    Wald als leichte Tonfläche, das Straßennetz als hellere Linien, mit leicht kühlem Stich.
  // 3. Die Ortsnamen der Kacheln (dunkle Schrift: alles, was dunkler ist als jede Fläche und jede Straße) werden als Maske etwas
  //    verbreitert und im Landton überdeckt. So bleibt die Struktur, aber fast keine fremde Beschriftung: Die wenigen Ortsnamen
  //    setzt die Karte selbst. Sehr dünne, helle Schrift (Namen von Landkreisen und Wäldern) kann als kaum sichtbarer Rest bleiben.
  // Der Filter steht in jeder Karte, gleiche Kennung, gleicher Inhalt.
  land: 0.155,
  curve: [[0, 0.105], [0.05, 0.122], [0.097, 0.155], [0.13, 0.163], [0.166, 0.168], [0.22, 0.187], [0.285, 0.207], [0.485, 0.27], [0.62, 0.33], [1, 0.33]],
  tone() {
    const table = (tint) => Array.from({ length: 101 }, (_, i) => {
      const v = i / 100;
      const k = Math.max(1, MAP.curve.findIndex((p) => p[0] >= v));
      const [a, b] = [MAP.curve[k - 1], MAP.curve[k]];
      return ((a[1] + ((b[1] - a[1]) * (v - a[0])) / (b[0] - a[0])) * tint).toFixed(3);
    }).join(' ');
    const grow = (1.1 / Math.min(2, window.devicePixelRatio || 1)).toFixed(2); // rund 1,5 bis 2 Gerätepixel um jede Schrift
    return `<defs><filter id="map-tone" color-interpolation-filters="sRGB" x="0" y="0" width="100%" height="100%">
    <feColorMatrix in="SourceGraphic" type="matrix" values=".7874 -.7152 -1.0722 0 1  .7874 -.7152 -1.0722 0 1  .7874 -.7152 -1.0722 0 1  0 0 0 1 0"/>
    <feComponentTransfer result="ton"><feFuncR type="table" tableValues="${table(0.96)}"/><feFuncG type="table" tableValues="${table(1)}"/><feFuncB type="table" tableValues="${table(1.1)}"/></feComponentTransfer>
    <feColorMatrix in="SourceGraphic" type="matrix" values="0 0 0 0 ${(MAP.land * 0.96).toFixed(3)}  0 0 0 0 ${MAP.land}  0 0 0 0 ${(MAP.land * 1.1).toFixed(3)}  -4.252 -14.304 -1.444 10.4 0"/>
    <feMorphology operator="dilate" radius="${grow}"/>
    <feComposite in2="ton" operator="over"/>
  </filter></defs>`;
  },
};
const mapDur = (min) => `${min >= 60 ? `${Math.floor(min / 60)}<small>h</small>` : ''}${min >= 60 ? String(min % 60).padStart(2, '0') : min % 60}<small>min</small>`;
const mapText = (() => {
  let ctx;
  return (text, weight) => {
    ctx ??= document.createElement('canvas').getContext('2d');
    ctx.font = `${weight} 13px "Helvetica Neue", Helvetica, Arial, sans-serif`;
    return ctx.measureText(text).width;
  };
})();

// Lage der Pillen bei einer Breite in CSS-Pixeln. marks: [{ x, y, r, lw }] (x, y in Karteneinheiten), samples: die Route als Punkte.
// Die Pille steht immer über oder unter ihrem Marker, nie daneben: waagerecht auf den Marker zentriert und am Rand nur so weit
// verschoben, dass sie ganz im Bild bleibt. Oben oder unten (je auch mit etwas Abstand) entscheidet sich für alle Marker gemeinsam:
// nie abgeschnitten, nie über einem anderen Marker oder einer anderen Pille, und so wenig wie möglich über der Route.
// Liegen zwei Marker dicht beieinander, steht so eine Pille oben und eine unten. Liefert je Marker { dx, dy }: linke obere Ecke ab Markermitte.
function mapPlace(marks, samples, width) {
  const s = width / MAP.w;
  const LH = 26;
  const hit = (ax, ay, aw, ah, bx, by, bw, bh) => ax < bx + bw && bx < ax + aw && ay < by + bh && by < ay + ah;
  const options = marks.map((k) => {
    const dx = Math.min(Math.max(-k.lw / 2, 8 - k.x * s), width - 8 - k.lw - k.x * s);
    const off = k.r + 6;
    return [[-off - LH, 0], [off, 1], [-off - 14 - LH, 5], [off + 14, 6]].map(([dy, base]) => {
      const x = k.x * s + dx;
      const y = k.y * s + dy;
      let cost = base;
      if (y < 6 || y + LH > MAP.h * s - 6) cost += 1e6;
      marks.forEach((q) => { if (q !== k && hit(x - 4, y - 4, k.lw + 8, LH + 8, q.x * s - q.r, q.y * s - q.r, 2 * q.r, 2 * q.r)) cost += 1e4; });
      cost += 3 * samples.filter(([px, py]) => px * s > x - 6 && px * s < x + k.lw + 6 && py * s > y - 6 && py * s < y + LH + 6).length;
      return { x, y, w: k.lw, dx, dy, cost };
    });
  });
  // alle Kombinationen durchgehen (höchstens 4 hoch Anzahl Marker), Zweige über dem bisher besten Ergebnis abbrechen
  let best = { cost: Infinity, pick: options.map((o) => o[0]) };
  const walk = (i, pick, cost) => {
    if (cost >= best.cost) return;
    if (i === options.length) { best = { cost, pick: [...pick] }; return; }
    options[i].forEach((c) => {
      const clash = pick.filter((p) => hit(c.x - 4, c.y - 4, c.w + 8, LH + 8, p.x, p.y, p.w, LH)).length;
      pick.push(c);
      walk(i + 1, pick, cost + c.cost + clash * 1e4);
      pick.pop();
    });
  };
  walk(0, [], 0);
  return best.pick;
}

function mapSvg(m, o = {}) {
  const { w: Wd, h: Hd } = MAP;
  const main = m.line.length > 1 ? m.line : m.points.map((p) => [p.lat, p.lon]);
  const legs = (m.legs || []).filter((g) => g.line?.length > 1);
  const wx = (lon) => (lon + 180) / 360;
  const wy = (lat) => {
    const r = (lat * Math.PI) / 180;
    return (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2;
  };
  // Ausschnitt: Norden ist immer oben, die Karte wird nie gedreht. Angepasst werden nur Ausschnitt und Maßstab (stufenlos):
  // Die ganze Fahrt füllt das Feld. Kurze Strecken höchstens wie Zoomstufe 11.
  const all = [...main, ...legs.flatMap((g) => g.line), ...m.points.map((p) => [p.lat, p.lon])];
  const xs = all.map((p) => wx(p[1]));
  const ys = all.map((p) => wy(p[0]));
  const box = { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
  // Rand oben und unten: Der oberste Marker braucht Platz für eine Pille darüber, der unterste für eine darunter.
  // Liegt die Route selbst höher oder tiefer als die Marker, ist der Platz schon da. Ein paar Durchläufe, weil der Rand den Maßstab ändert.
  const markY = [...m.points, ...(m.stops || [])].map((p) => wy(p.lat));
  const iw = Wd - 2 * MAP.side;
  let top = MAP.edge;
  let bottom = MAP.edge;
  let S = 1;
  for (let i = 0; i < 5; i += 1) {
    S = Math.min(iw / Math.max(box.x1 - box.x0, 1e-9), (Hd - top - bottom) / Math.max(box.y1 - box.y0, 1e-9), 256 * 2 ** 14);
    top = Math.max(MAP.edge, MAP.tag - (Math.min(...markY) - box.y0) * S);
    bottom = Math.max(MAP.edge, MAP.tag - (box.y1 - Math.max(...markY)) * S);
  }
  S = Math.min(S, (Hd - top - bottom) / Math.max(box.y1 - box.y0, 1e-9));
  const ox = ((box.x0 + box.x1) / 2) * S - Wd / 2;
  const oy = ((box.y0 + box.y1) / 2) * S - (top + (Hd - top - bottom) / 2);
  const X = (lon) => wx(lon) * S - ox;
  const Y = (lat) => wy(lat) * S - oy;
  // Kacheln: die Zoomstufe, bei der ein Kachelpixel etwa ein Gerätepixel trifft. So bleibt die Karte auf Retina und auf dem Beamer scharf.
  // Höchstens Stufe 10: Darüber zeichnet OpenStreetMap Gipfelzeichen und Straßen mit dunklem Rand, die der Filter nicht sauber trennt.
  const z = Math.max(3, Math.min(14, Math.round(Math.log2(S / 256) + Math.log2(Math.min(2, window.devicePixelRatio || 1)))));
  const ts = S / 2 ** z;
  let tiles = '';
  for (let tx = Math.max(0, Math.floor(ox / ts)); tx <= Math.min(2 ** z - 1, Math.floor((ox + Wd) / ts)); tx += 1) {
    for (let ty = Math.max(0, Math.floor(oy / ts)); ty <= Math.min(2 ** z - 1, Math.floor((oy + Hd) / ts)); ty += 1) {
      tiles += `<image href="/api/tile/${z}/${tx}/${ty}.png" x="${(tx * ts - ox).toFixed(2)}" y="${(ty * ts - oy).toFixed(2)}" width="${(ts + 0.4).toFixed(2)}" height="${(ts + 0.4).toFixed(2)}"/>`;
    }
  }
  const dOf = (line) => line.map((p, i) => `${i ? 'L' : 'M'}${X(p[1]).toFixed(1)} ${Y(p[0]).toFixed(1)}`).join('');
  const d = dOf(main);
  const line = (cls) => `<path class="map-line ${cls}" d="${d}" pathLength="1"/>`;
  const more = legs.map((g, i) => `<path class="map-leg${i === legs.length - 1 ? ' is-back' : ''}" d="${dOf(g.line)}"/>`).join('');
  // Der weiße Punkt fährt die Fahrt in Dauerschleife ab (Wunsch des Nutzers): hin und auf demselben Weg zurück, bei mehreren Zielen die Runde.
  // Er ist ein Strich der Länge null mit runden Enden auf einer Kopie der Route, darunter zwei weiche orange Höfe. Eigene Ebene,
  // damit beim Fahren nur der Punkt neu gezeichnet wird. In Ruhe steht er kurz hinter dem Start. Ohne echte Route gibt es ihn nicht.
  const dRun = dOf(legs.length ? [...main, ...legs.flatMap((g) => g.line)] : [...main, ...[...main].reverse()]);
  const dot = m.real ? ['is-halo is-wide', 'is-halo', ''].map((cls) => `<path class="map-run ${cls}" d="${dRun}" pathLength="1"/>`).join('') : '';
  // Wenige eigene Ortsnamen statt der vielen aus den Kacheln: orca-map zeigt davon höchstens acht, und nur, wo sie frei stehen.
  const places = (m.places || []).map((p) => `<text class="map-place" x="${((X(p.lon) / Wd) * 100).toFixed(2)}%" y="${((Y(p.lat) / Hd) * 100).toFixed(2)}%" data-x="${X(p.lon).toFixed(1)}" data-y="${Y(p.lat).toFixed(1)}" text-anchor="middle" dominant-baseline="central" visibility="hidden">${esc(p.name)}</text>`).join('');

  // Marker: Start (Haus), Termine (Nadel), Ladestopps (Blitz). Dieselben Zeichen wie in der Zeitleiste darunter.
  const marks = [
    ...m.points.map((p, i) => ({ kind: p.kind === 'pickup' ? 'a' : 'b', x: X(p.lon), y: Y(p.lat), r: 11, name: p.label, extra: p.time || '', when: i === 0 ? '' : i === 1 ? ' is-end' : ' is-late' })),
    ...(m.stops || []).map((s) => ({ kind: 'c', x: X(s.lon), y: Y(s.lat), r: 10, name: s.label || (s.near_km <= 25 ? `Charge near ${s.near}` : 'Charge'), extra: `${s.minutes} min`, at: Math.min(9, Math.max(1, Math.round(s.at * 10))) })),
  ];
  // Pillen: erste Lage für die übliche Breite, orca-map setzt sie für die echte Breite neu (mapPlace).
  const samples = []; // die Route als Punkte in gleichem Abstand (4 Einheiten), damit jedes Stück Strecke gleich viel zählt
  [main, ...legs.map((g) => g.line)].forEach((l) => {
    let t = 0;
    l.slice(1).forEach((p, i) => {
      const [ax, ay, bx, by] = [X(l[i][1]), Y(l[i][0]), X(p[1]), Y(p[0])];
      const len = Math.hypot(bx - ax, by - ay);
      for (; t < len; t += 4) samples.push([ax + ((bx - ax) * t) / len, ay + ((by - ay) * t) / len]);
      t -= len;
    });
  });
  // Ladestopps nur als Symbol, ohne Pille: Details stehen in der Zeitleiste darunter
  marks.forEach((k) => { k.lw = k.kind === 'c' ? 0 : Math.ceil(mapText(k.name, 700) + (k.extra ? 8 + mapText(k.extra, 500) : 0)) + 24; });
  const spots = mapPlace(marks, samples, 592);
  const icon = { a: I.home(13), b: I.pin(13), c: '<svg width="13" height="13" viewBox="-7 -8 14 16" aria-hidden="true"><path class="map-bolt" d="M1.500-7.500-4.500 1.500h4l-1 6 6-9h-4Z"/></svg>' };
  const pins = marks.map((k, i) => `<svg class="map-mark is-${k.kind}${k.when || ''}" x="${((k.x / Wd) * 100).toFixed(2)}%" y="${((k.y / Hd) * 100).toFixed(2)}%" data-x="${k.x.toFixed(1)}" data-y="${k.y.toFixed(1)}" data-r="${k.r}"${k.at ? ` data-at="${k.at}"` : ''}>
      ${k.kind === 'b' ? `<circle class="map-ping" r="${k.r}"/>` : ''}<g class="map-pin"><circle r="${k.r}"/><svg x="-6.500" y="-6.500" width="13" height="13">${icon[k.kind]}</svg></g>
      ${k.kind === 'c' ? `<title>${esc(k.name)}, ${esc(k.extra)}</title>` : `<g class="map-tag"><rect x="${spots[i].dx}" y="${spots[i].dy}" width="${k.lw}" height="26" rx="13"/><text x="${spots[i].dx + 12}" y="${spots[i].dy + TAG_BASE}">${esc(k.name)}${k.extra ? `<tspan dx="8">${esc(k.extra)}</tspan>` : ''}</text></g>`}</svg>`).join('');

  const geo = `viewBox="0 0 ${Wd} ${Hd}" preserveAspectRatio="xMidYMid slice" aria-hidden="true"`;
  const figs = (o.figs || []).map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${value}</dd></div>`).join('');
  return `<orca-map class="w-map${m.real ? '' : ' is-guess'}${legs.length ? ' is-loop' : ''}">${o.head || ''}
    <div class="map-view" role="img" aria-label="${esc(o.label || `Map of the route ${m.points.map((p) => p.label).join(' to ')}`)}">
      <svg class="map-tiles" ${geo}>${MAP.tone()}<g filter="url(#map-tone)">${tiles}</g></svg>
      <svg class="map-geo" ${geo}>${more}${line('is-shadow')}${line('is-glow')}${line('is-ink')}</svg>
      <svg class="map-live" ${geo}>${dot}</svg>
      <svg class="map-marks" aria-hidden="true">${places}${pins}</svg>
    </div>${figs ? `<dl class="map-hud">${figs}</dl>` : ''}</orca-map>`;
}

// Bewegung der Karte: Der Aufbau beginnt, sobald die Karte im Bild ist, läuft einmal und endet bei Klick oder Taste sofort im fertigen Bild.
// Danach fährt der Punkt in Dauerschleife (mapDrive). Das Element setzt außerdem Pillen und Ortsnamen für die echte Breite.
// Der Grundzustand im CSS ist das fertige Bild: so steht es bei reduzierter Bewegung und ohne dieses Element sofort da.
if (!customElements.get('orca-map')) {
  customElements.define('orca-map', class extends HTMLElement {
    // Pillen für die echte Breite setzen: Textbreite messen, dann die beste Lage je Marker wählen
    layout(width) {
      if (!width) return;
      this.samples ??= [...this.querySelectorAll('.map-line.is-ink, .map-leg')].flatMap((p) => Array.from({ length: Math.ceil(p.getTotalLength() / 4) + 1 }, (_, i) => {
        const q = p.getPointAtLength(i * 4);
        return [q.x, q.y];
      }));
      const nodes = [...this.querySelectorAll('.map-mark')];
      const marks = nodes.map((n) => {
        const rect = n.querySelector('.map-tag rect');
        if (!rect) return { x: Number(n.dataset.x), y: Number(n.dataset.y), r: Number(n.dataset.r), lw: 0 }; // Ladestopp: nur Symbol
        // Breite aus den echten Zeichenpositionen (mit dem Abstand zur Uhrzeit): Firefox und Chromium messen text-anchor und getBBox mit tspan dx unterschiedlich
        const t = n.querySelector('.map-tag text');
        const last = t.getNumberOfChars() - 1;
        const tw = last >= 0 ? t.getEndPositionOfChar(last).x - t.getStartPositionOfChar(0).x : 0;
        if (tw) rect.setAttribute('width', Math.ceil(tw) + 24);
        return { x: Number(n.dataset.x), y: Number(n.dataset.y), r: Number(n.dataset.r), lw: Number(rect.getAttribute('width')) };
      });
      const tags = mapPlace(marks, this.samples, width);
      tags.forEach(({ dx, dy }, i) => {
        const rect = nodes[i].querySelector('.map-tag rect');
        const text = nodes[i].querySelector('.map-tag text');
        if (!rect) return;
        rect.setAttribute('x', dx);
        rect.setAttribute('y', dy);
        text.setAttribute('x', dx + 12); // links bündig mit festem Rand, die Breite der Pille passt sich dem Text an
        text.setAttribute('y', dy + TAG_BASE);
      });
      // Eigene Ortsnamen: höchstens acht, die wichtigsten zuerst. Ein Name steht auf seinem Ort oder knapp darüber oder darunter
      // und erscheint nur, wenn er ganz im Bild ist und weder Route, Marker, Pille noch einen anderen Namen berührt.
      const s = width / MAP.w;
      const hit = (ax, ay, aw, ah, bx, by, bw, bh) => ax < bx + bw && bx < ax + aw && ay < by + bh && by < ay + ah;
      const taken = [...tags.map((t) => [t.x - 6, t.y - 6, t.w + 12, 38]), ...marks.map((k) => [k.x * s - k.r - 5, k.y * s - k.r - 5, 2 * k.r + 10, 2 * k.r + 10])];
      let shown = 0;
      this.querySelectorAll('.map-place').forEach((n) => {
        const tw = n.getComputedTextLength() + 10;
        const px = Number(n.dataset.x) * s;
        const py = Number(n.dataset.y) * s;
        const spot = shown < 8 && [0, -15, 15, -26, 26].map((dy) => [px - tw / 2, py + dy - 10, tw, 20]).find(([x, y, w, h]) => x > 8 && y > 8 && x + w < width - 8 && y + h < MAP.h * s - 8
          && !taken.some((t) => hit(x, y, w, h, ...t)) && !this.samples.some(([qx, qy]) => qx * s > x - 5 && qx * s < x + w + 5 && qy * s > y - 5 && qy * s < y + h + 5));
        n.setAttribute('visibility', spot ? 'visible' : 'hidden');
        if (!spot) return;
        n.setAttribute('dy', (spot[1] + 10 - py).toFixed(1));
        taken.push([spot[0] - 14, spot[1] - 10, spot[2] + 28, spot[3] + 20]); // Abstand zum nächsten Namen
        shown += 1;
      });
    }

    connectedCallback() {
      if (!this.dataset.ready) {
        this.dataset.ready = '1';
        const view = this.querySelector('.map-view');
        if (view && 'ResizeObserver' in window) new ResizeObserver(() => this.layout(view.clientWidth)).observe(view);
        document.fonts?.ready.then(() => view && this.layout(view.clientWidth)); // Schrift geladen: Pillen neu messen, sonst stimmt die Breite nicht
        // Kachel lädt nicht (kein Netz): weg damit, dann bleibt das ruhige Raster als Grund statt eines Platzhalters
        this.addEventListener('error', (e) => { if (e.target.localName === 'image') e.target.remove(); }, true);
        // Tempo des Punkts gleichmäßig und zügig: ein Weg dauert rund 3,5 bis 4,5 Sekunden, je nach Länge der Strecke. In Ruhe steht er kurz hinter dem Start.
        const length = this.querySelector('.map-run')?.getTotalLength();
        if (length) {
          this.style.setProperty('--lap', `${Math.min(9, Math.max(7, length / 150)).toFixed(1)}s`);
          this.style.setProperty('--rest', Math.min(0.2, 22 / length).toFixed(4));
        }
        const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!still) this.classList.add('is-wait');
        this.seen = !('IntersectionObserver' in window);
        // Im Bild: Beim ersten Mal beginnt der Aufbau. Danach entscheidet die Sichtbarkeit nur noch, ob das Auto fährt oder pausiert.
        this.io = this.seen ? null : new IntersectionObserver((entries) => {
          this.seen = entries[entries.length - 1].isIntersecting;
          if (this.seen) this.start();
          mapDrive();
        }, { threshold: 0.2 });
        if (this.seen) this.start();
      }
      this.io?.observe(this);
      mapDrive();
    }

    disconnectedCallback() {
      this.io?.disconnect();
      queueMicrotask(mapDrive);
    }

    start() {
      if (!this.classList.contains('is-wait')) return;
      this.classList.replace('is-wait', 'is-run');
      setTimeout(() => this.classList.add('is-done'), 7000);
    }
  });
  ['pointerdown', 'keydown'].forEach((type) => addEventListener(type, () => {
    document.querySelectorAll('orca-map.is-run:not(.is-done)').forEach((n) => n.classList.add('is-done'));
  }, true));
  document.addEventListener('visibilitychange', () => mapDrive());
}

// Nur die neueste Karte im Verlauf fährt, ältere stehen still. Die Schleife pausiert, wenn die Karte nicht im Bild ist
// oder der Tab im Hintergrund liegt, damit bei mehreren Karten im Chat nichts ruckelt.
function mapDrive() {
  const maps = [...document.querySelectorAll('orca-map')];
  maps.forEach((n, i) => {
    n.classList.toggle('is-drive', i === maps.length - 1);
    n.classList.toggle('is-hold', !n.seen || document.hidden);
  });
}

const W = {
  trip: (w) => {
    const m = w.map;
    const km = (n) => `${n}<small>km</small>`;
    const many = m?.legs?.length > 0;
    // Kennzahlen auf der Kartenbühne: Strecke, Fahrzeit, ganze Fahrt. Ohne echte Route nur die geschätzte Strecke.
    const ch = m?.charge;
    const chargeFig = ch?.stops ? (ch.fig ? [ch.fig[0], mapDur(ch.fig[1])] : ['Charging en route', mapDur(ch.minutes)]) : null; // Hin und zurück: nur der Hinweg steht auf der Karte, der Rückweg in der Zeitleiste
    // Weniger ist mehr: einfache Strecke, Fahrzeit und, nur wenn nötig, die Ladezeit. Hin und zurück steht rechts in der Buchung (booking.trip_km).
    // Bei mehreren Zielen zeigt die Karte die ganze Fahrt: map.total_km ist dieselbe Zahl wie booking.trip_km.
    // Mehrere Ziele: Kilometer und Fahrzeit meinen beide die ganze Runde (Hinweg plus alle Abschnitte), sonst beide die einfache Strecke.
    const mins = !many ? m?.minutes : m.minutes && m.legs.every((g) => g.minutes) ? m.minutes + m.legs.reduce((sum, g) => sum + g.minutes, 0) : null;
    const figs = !m ? [] : m.real
      ? [[many ? 'Whole trip' : 'One way', km(many ? m.total_km : m.km)], mins && ['Drive time', mapDur(mins)], chargeFig].filter(Boolean)
      : [['One way, estimated', km(w.distance_km ?? m.km ?? '')], chargeFig].filter(Boolean);
    const label = m ? `Trip map: ${m.points.map((p) => p.label).join(', ')}${m.km ? `. ${m.km} kilometers one way` : ''}` : '';
    const note = (w.note ? `${w.note} ` : '') + (!m ? (w.distance_km ? 'Distance estimated.' : '')
      : (m.real ? '' : 'Distance: straight-line estimate.') + (ch?.stops ? ' Charging stops estimated.' : '')).trim();
    return `<div class="widget w-trip" role="group" aria-label="Day plan">${m ? mapSvg(m, { label, figs }) : ''}${timeline(w.stops.map((s) => ({ time: s.time, label: s.label, sub: s.sub, cls: s.kind === 'meeting' ? 'is-stop' : s.kind === 'charge' ? 'is-charge' : '', icon: s.kind === 'pickup' ? I.home(13) : s.kind === 'return' ? I.back(13) : s.kind === 'charge' ? I.bolt(13) : I.pin(13) })))}${note ? `<p class="w-note">${esc(note)}</p>` : ''}</div>`;
  },
  offers: (w, d) => {
    const n = w.offers.length === 1 ? '1 car' : `${w.offers.length} cars`;
    const allElectric = w.offers.length > 1 && w.offers.every((o) => o.electric);
    return `<div class="w-offers" role="group" aria-label="${esc(w.title)}">
      <div class="w-head"><span class="w-title">${esc(w.title)}</span><span class="w-meta">${n}</span><span class="car-navs">
        <button type="button" class="car-nav car-prev" data-scroll="-1" tabindex="-1" aria-label="Previous cars">${chevron.left}</button>
        <button type="button" class="car-nav car-next" data-scroll="1" tabindex="-1" aria-label="More cars">${chevron.right}</button></span></div>
      <div class="carousel"><div class="offer-row">${w.offers.map((o) => offerCard(o, d.booking?.offer?.id, allElectric)).join('')}</div></div>
      <p class="w-fold">${I.car(15)}${esc(w.title)}: ${n} shown</p>
    </div>`;
  },
  ev: (w) => {
    const stat = (label, value) => `<div><dt>${label}</dt><dd>${value}</dd></div>`;
    // Mit Karte: Urteil, echte Strecke mit den Ladestopps und die Kennzahlen stehen zusammen auf der Kartenbühne.
    if (w.map) {
      const n = w.stops.length;
      const figs = [['Distance', `${w.map.km}<small>km</small>`], [n ? 'Drive time incl. charging' : 'Drive time', mapDur(w.drive_min)], n ? ['Charging stops', `${n}<small>${n === 1 ? 'stop' : 'stops'}</small>`] : ['Battery on arrival', `${w.arrive_pct}<small>%</small>`], ['Range', `${w.range_km}<small>km</small>`]];
      const label = `Map of the route from ${w.from} to ${w.to}, ${w.map.km} kilometers, ${n === 1 ? 'one charging stop' : `${n} charging stops`}`;
      const src = w.map.real ? '' : 'Distance: straight-line estimate.';
      return `<div class="widget w-ev" role="group" aria-label="Electric on this route">
      ${mapSvg(w.map, { label, figs })}
      <p class="w-note">Estimate for ${esc(w.car)}. Range estimated (winter, motorway), chargers from OpenStreetMap, availability not live. ${src}</p>
    </div>`;
    }
    return `<div class="widget w-ev" role="group" aria-label="Electric on this route">
      ${routeSvg(w)}
      <dl class="stats">${stat('Distance', `${w.distance_km}<small>km</small>`)}${stat('Range', `${w.range_km}<small>km</small>`)}${stat('Charging stops', w.stops.length)}${stat('Drive time', `${Math.floor(w.drive_min / 60)}<small>h</small>${String(w.drive_min % 60).padStart(2, '0')}<small>min</small>`)}</dl>
      <p class="w-note">Estimate for ${esc(w.car)}. Range estimated (winter, motorway), chargers from OpenStreetMap, availability not live.</p>
    </div>`;
  },
  stations: (w) => `<div class="widget" role="group" aria-label="Choose a station"><div class="rows">${w.stations.map((s) => `<button type="button" class="row" aria-pressed="${s.id === w.selected}" data-station="${esc(s.id)}" ${act({ type: 'set_station', station_id: s.id }, `Station ${s.title}`)}><span class="row-ico">${stationIcon(s.type)}</span><span class="row-main"><span class="row-title">${esc(s.title)}</span><span class="row-sub">${esc(s.hours_text)}</span></span><span class="row-end"></span><span class="row-pick">${I.check(13, 3)}</span></button>`).join('')}</div></div>`,
  protection: (w) => `<div class="widget" role="group" aria-label="Choose protection"><div class="rows">${w.options.map((p) => {
    const level = p.stars != null ? `<span class="level" role="img" aria-label="Level ${p.stars} of 3">${[1, 2, 3].map((n) => `<i${n <= p.stars ? ' class="on"' : ''}></i>`).join('')}</span>` : '';
    const feats = p.features?.length ? `<span class="row-feats">${p.features.map((f) => `<span>${I.check(12, 3)}<span>${esc(f)}</span></span>`).join('')}</span>` : '';
    return `<button type="button" class="row${feats ? ' is-tall' : ''}" aria-pressed="${p.id === w.selected}" data-protection="${esc(p.id)}" ${act({ type: 'set_protection', id: p.id }, p.title)}><span class="row-ico">${I.shield(15)}</span><span class="row-main"><span class="row-title">${esc(p.title)}${level}</span><span class="row-sub">${esc(p.text)}</span>${feats}</span><span class="row-end">${p.per_day ? `+${eur.format(p.per_day)} per day` : 'included'}</span><span class="row-pick">${I.check(13, 3)}</span></button>`;
  }).join('')}</div>${w.real ? '' : '<p class="w-note">The full protection price is a demo value.</p>'}</div>`,
  // Kilometerpakete: zeigt je Paket, ob die eigene Strecke hineinpasst.
  mileage: (w) => `<div class="widget" role="group" aria-label="Choose a mileage package">${kmCheck(w)}<div class="rows">${w.options.map((p) => {
    const over = w.trip_km && p.included_km != null ? w.trip_km - p.included_km : null;
    const fit = !w.trip_km ? '' : p.included_km == null
      ? `<span class="km${w.best === p.id ? ' is-best' : ''}"><span>${w.best === p.id && w.saving > 0 ? `Covers any distance, saves about ${eur.format(w.saving)}` : 'Covers any distance'}</span></span>`
      : `<span class="km${over > 0 ? ' is-over' : ''}"><span>${over > 0 ? `${over} km over${p.surcharge ? `, about ${eur.format(p.surcharge)} extra charge` : ''}` : over === 0 ? 'Just enough' : `Enough, ${-over} km to spare`}</span></span>`;
    return `<button type="button" class="row${fit ? ' is-tall' : ''}" aria-pressed="${p.id === w.selected}" data-mileage="${esc(p.id)}" ${act({ type: 'set_mileage', id: p.id }, p.title)}><span class="row-ico">${I.pin(15)}</span><span class="row-main"><span class="row-title">${esc(p.title)}</span><span class="row-sub">${esc(p.text)}</span>${fit}</span><span class="row-end">${p.price_total ? `${p.price_total < 0 ? '−' : '+'}${eur.format(Math.abs(p.price_total))} total` : 'included'}</span><span class="row-pick">${I.check(13, 3)}</span></button>`;
  }).join('')}</div>${w.trip_km ? '<p class="w-note">The distance is estimated from the plan (all stops and back). Packages and per-km price come from SIXT.</p>' : ''}</div>`,
  // Extras: Schalter zum An- und Abwählen. Oben stehen die Extras, die zum Termin passen, je mit Grund (w.featured),
  // der Rest liegt hinter "alle zeigen". Ohne Vorschläge zeigen lange Listen erst die ersten fünf.
  extras: (w) => {
    const on = new Set(w.selected || []);
    const why = new Map((w.featured || []).map((f) => [f.id, f.reason]));
    const more = w.options.length - (why.size || 5);
    const head = why.size ? `<div class="w-head"><span class="w-title">A good fit for this meeting</span><span class="w-meta">${why.size} of ${w.options.length} extras</span></div>` : '';
    const moreLabel = why.size ? `Show all ${w.options.length} extras` : `Show ${more === 1 ? '1 more extra' : `${more} more extras`}`;
    return `<div class="widget" role="group" aria-label="Choose extras">${head}<div class="rows${more > 0 ? ' is-short' : ''}${why.size ? ' is-pick' : ''}">${w.options.map((x) => `<button type="button" class="row is-switch${why.has(x.id) ? ' is-tall' : why.size ? ' is-rest' : ''}" role="switch" aria-checked="${on.has(x.id)}" data-extra="${esc(x.id)}" data-title="${esc(x.title)}" ${act({ type: 'set_extra', id: x.id, on: !on.has(x.id) }, `${on.has(x.id) ? 'Remove' : 'Add'} ${x.title}`)}><span class="row-main"><span class="row-title">${esc(x.title)}</span>${why.has(x.id) ? `<span class="row-why">${esc(why.get(x.id))}</span>` : ''}<span class="row-sub">${esc(x.label)}</span></span><span class="switch" aria-hidden="true"></span></button>`).join('')}</div>${more > 0 ? `<button type="button" class="w-more" data-more>${moreLabel}</button>` : ''}${why.size ? '<p class="w-note">Prices from SIXT. Orca suggests the picks based on meeting, place and season.</p>' : ''}</div>`;
  },
  // Sparhebel: bis zu drei echte Varianten von SIXT, jede mit Ersparnis und einem Klick zum Übernehmen.
  savings: (w) => {
    const ico = (l) => (l.kind === 'station' ? stationIcon(l.icon) : l.kind === 'time' ? I.clock(15) : I.car(15));
    const fee = w.fee ? ` The current price includes a ${eur.format(w.fee)} location fee for ${esc(w.station)}.` : '';
    return `<div class="widget" role="group" aria-label="Ways to save">
      <div class="verdict">${esc(w.verdict)}</div>
      <p class="save-lede">${esc(w.car)} costs ${eur.format(w.base)} right now. Tap an option and I will update the booking.</p>
      <div class="rows">${w.levers.map((l) => `<button type="button" class="row is-tall" aria-pressed="false" ${act(l.action, l.label)}><span class="row-ico">${ico(l)}</span><span class="row-main"><span class="row-title">${esc(l.title)}</span><span class="row-sub">${esc(l.sub)}</span></span><span class="row-end save">−${eur.format(l.saving)}</span><span class="row-pick">${I.check(13, 3)}</span></button>`).join('')}</div>
      <p class="w-note">${esc(w.checked)}, real SIXT prices for the same period. Savings apply to the rental price.${fee}</p>
    </div>`;
  },
  // Rückgabe-Retter: bis zu drei echte Auswege von SIXT, wenn die Rückgabe nicht zu den Öffnungszeiten passt.
  // Jede Zeile nennt die Konsequenz und den Aufpreis. Ein Tipp stellt Rückgabezeit bzw. Rückgabestation um (Aktion set_return).
  returns: (w) => {
    const ico = (o) => (o.kind === 'morning' || o.kind === 'same' ? I.clock(15) : stationIcon(o.icon));
    const flat = (o) => Math.abs(o.delta) < 0.005;
    const cost = (o) => `${o.delta < -0.005 ? '−' : '+'}${eur.format(Math.abs(o.delta))}`;
    const note = [w.estimate ? 'Distance is a straight-line estimate.' : w.options.some((o) => o.kind === 'late') ? 'Distance by road (OpenStreetMap).' : '', w.assumed ? 'The return time is assumed. Tell me yours and I will recalculate.' : ''].filter(Boolean).join(' ');
    return `<div class="widget" role="group" aria-label="Return options">
      <div class="verdict">${esc(w.verdict)}</div>
      <p class="save-lede">${esc(w.car)} costs ${eur.format(w.base)} right now. On the right: what each option adds.</p>
      <div class="rows">${w.options.map((o) => `<button type="button" class="row is-tall" aria-pressed="${o.key === w.selected}" data-return="${esc(o.key)}" ${act(o.action, o.label)}><span class="row-ico">${ico(o)}</span><span class="row-main"><span class="row-title">${esc(o.title)}</span><span class="row-why">${esc(o.why)}</span><span class="row-sub">${esc(o.sub)}</span></span><span class="row-end cost${flat(o) ? ' is-flat' : ''}">${cost(o)}</span><span class="row-pick">${I.check(13, 3)}</span></button>`).join('')}</div>
      <p class="w-note">Real SIXT prices for the whole rental with this return. Protection and extras are added per rental day.${note ? ` ${note}` : ''}</p>
    </div>`;
  },
  // Chef-Brief: so kommt die Anfrage beim Chef an, darunter Begründungen zum Antippen.
  brief: (w) => {
    const cell = (label, value, cls = '') => `<div${cls ? ` class="${cls}"` : ''}><dt>${label}</dt><dd>${value}</dd></div>`;
    const why = w.note
      ? `<p class="brief-note"><b>Your reason:</b> ${esc(w.note)}</p>`
      : `<div class="brief-why"><span class="row-sub">Tap a reason</span><div class="brief-reasons">${(w.reasons || []).map((r) => `<button type="button" class="chip" ${act({ type: 'set_note', text: r }, r)}>${esc(r)}</button>`).join('')}</div></div>`;
    return `<div class="widget" role="group" aria-label="Request to ${esc(w.approver)}">
      <div class="w-head"><span class="w-title">What ${esc(w.approver)} will see</span><span class="w-meta">Preview</span></div>
      <p class="brief-line"><b>${esc(w.car)}</b> for ${esc(w.event)}<br>${esc(w.reason)} · ${esc(w.cost_center)}</p>
      <dl class="stats is-fit">${cell('Per day', eur.format(w.price_day))}${w.limit ? cell('Company limit', eur.format(w.limit)) : ''}${w.extra ? cell('Extra cost', `+${eur.format(w.extra)}`, 'is-over') : ''}</dl>
      ${w.extra ? `<p class="brief-alt">Extra cost compared to ${esc(w.alternative)}, the matching car within budget.</p>` : ''}
      ${why}
    </div>`;
  },
  // Durchmieten statt Doppelmiete: oben die zwei Mieten mit der Lücke an der Station, darunter die eine durchgehende Miete,
  // beide auf derselben Zeitachse. Preise sind echte SIXT-Preise (w.two, w.one.price), Positionen in Prozent des Zeitraums.
  chain: (w) => {
    const t0 = date(w.one.pickup).getTime();
    const span = Math.max(date(w.one.return).getTime() - t0, 1);
    const at = (s) => Math.min(100, Math.max(0, ((date(s).getTime() - t0) / span) * 100));
    const bar = (cls, from, to, y) => `<rect class="${cls}" x="${at(from).toFixed(2)}%" y="${y}" width="${Math.max(at(to) - at(from), 1.5).toFixed(2)}%" height="16" rx="8"/>`;
    const short = (s) => (String(s).length > 34 ? `${String(s).slice(0, 33).trimEnd()}…` : String(s));
    const dayLabel = (d) => `${fmtDow.format(d).replace('.', '')} ${d.getDate()}`;
    const days = (n) => (n === 1 ? '1 day' : `${n} days`);
    const mids = [];
    for (let d = new Date(new Date(t0).setHours(24, 0, 0, 0)); d.getTime() < t0 + span; d = new Date(d.getTime() + 864e5)) mids.push(d);
    const ticks = (y1, y2) => mids.map((d) => `<line class="chain-tick" x1="${at(d.toISOString()).toFixed(2)}%" x2="${at(d.toISOString()).toFixed(2)}%" y1="${y1}" y2="${y2}"/>`).join('');
    const step = Math.ceil((mids.length + 1) / 6);
    const axis = [new Date(t0), ...mids].map((d, i) => {
      const x = i ? at(d.toISOString()) : 0;
      const next = i < mids.length ? at(mids[i].toISOString()) : 100;
      return i % step === 0 && next - x >= 9 ? `<text x="${x.toFixed(2)}%" y="14" dx="${i ? 6 : 0}">${esc(dayLabel(d))}</text>` : '';
    }).join('');
    const gapFrom = at(w.first.return);
    const gapTo = at(w.second.pickup);
    const gap = gapTo - gapFrom > 1.5 ? `<line class="chain-gap" x1="${(gapFrom + 0.9).toFixed(2)}%" x2="${(gapTo - 0.9).toFixed(2)}%" y1="52" y2="52"/>` : '';
    const label = `Timeline from ${when(w.one.pickup)} to ${when(w.one.return)}. Two rentals: ${w.first.title} until ${when(w.first.return)}, then ${w.second.title} from ${when(w.second.pickup)}, together ${eur.format(w.two)}. One continuous rental: ${eur.format(w.one.price)}.`;
    return `<div class="widget" role="group" aria-label="One rental instead of two">
      <div class="verdict">${esc(w.verdict)}</div>
      <div class="chain" role="img" aria-label="${esc(label)}">
        <div class="chain-cap"><span>Two rentals, as planned now</span><b class="num">${eur.format(w.two)}</b></div>
        <svg class="chain-lane" height="64" aria-hidden="true">${ticks(40, 64)}
          <text class="chain-label" x="${at(w.first.pickup).toFixed(2)}%" y="13">${esc(short(w.first.title))}</text>
          <text class="chain-label" x="${at(w.second.return).toFixed(2)}%" y="33" text-anchor="end">${esc(short(w.second.title))}</text>
          ${bar('chain-two', w.first.pickup, w.first.return, 44)}${gap}${bar('chain-two', w.second.pickup, w.second.return, 44)}</svg>
        <div class="chain-cap is-one"><span>One continuous rental</span><b class="num">${eur.format(w.one.price)}</b></div>
        <svg class="chain-lane is-one" height="24" aria-hidden="true">${ticks(0, 24)}${bar('chain-one', w.one.pickup, w.one.return, 4)}</svg>
        <svg class="chain-axis" height="20" aria-hidden="true">${axis}</svg>
      </div>
      <ul class="rule-list chain-points">${(w.points || []).map((p) => `<li>${I.check(16)}<span>${esc(p)}</span></li>`).join('')}</ul>
      <p class="w-note">Real SIXT rental prices, without protection and extras: ${esc(w.first.car)} for ${days(w.first.days)} plus ${esc(w.second.car)} for ${days(w.second.days)} versus ${esc(w.one.car)} for ${days(w.one.days)}.</p>
    </div>`;
  },
  rules: (w) => `<div class="widget" role="group" aria-label="Company rules"><div class="w-head"><span class="w-title">${esc(w.company)}</span><span class="w-meta">Company rules</span></div><ul class="rule-list">${w.rules.map((r) => `<li>${I.check(16)}<span>${esc(r)}</span></li>`).join('')}</ul></div>`,
  policy: (w) => `<div class="widget w-policy" role="group" aria-label="Company rules notice">
      <div class="policy-top">${I.alert(20)}<span><b>${esc(w.offer.title)}: ${esc(w.reason)}</b>${esc(w.rule)}</span></div>
      ${w.alternative ? `<div class="policy-alt"><span class="policy-car${w.alternative.image ? '' : ' is-noimg'}">${w.alternative.image ? `<img src="${esc(w.alternative.image)}" alt="">` : I.car(28)}</span><span class="row-main"><span class="row-title">${esc(w.alternative.title)}</span><span class="row-sub">${eur.format(w.alternative.price_total)} total${w.saving > 0 ? `, saves ${eur.format(w.saving)}` : ''}</span></span><button type="button" class="w-action" ${act({ type: 'select_offer', offer_id: w.alternative.id }, `${w.alternative.title} instead`)}>Take this instead</button></div>` : ''}
    </div>`,
  status: (w, d) => {
    // "Freigabe läuft" bekommt kein eigenes Widget: Der Satz darüber und der Verlauf unten rechts sagen es schon.
    const t = { approved: ['Reserved', `Reservation ${w.reservation} (${(w.real ?? d?.approval?.real) === true ? 'test reservation at SIXT, stage' : 'test booking, simulated'})`, I.check(20)], declined: ['Declined', `Decided by ${w.approver}`, I.x(20)] }[w.state];
    if (!t) return '';
    return `<div class="widget w-status is-${w.state}"><span class="status-ico">${t[2]}</span><span class="status-main"><b>${t[0]}</b><span>${esc(t[1])}</span></span></div>`;
  },
};

// Antwortknöpfe zu einer Grundfrage hängen an jeder Antwort, solange die Frage offen ist. Stellt die Nachricht die Frage nicht selbst
// (kein Fragezeichen im Text), sagt ein leises Etikett über den Knöpfen, worauf sie antworten: sonst steht "Passt so" unter einer Stationsliste.
const ASKS = { merge: 'Second meeting', pickup_late: 'Pickup time', return_early: 'Return time', passengers: 'Passengers and luggage', project: 'Project or client', reason: 'Reason for approval', chain: 'One rental or two' };
// Themenwörter, an denen man erkennt, dass die Nachricht das Thema schon nennt (Englisch und, falls noch alte Texte kommen, Deutsch)
const ASK_WORDS = { merge: ['second', 'zweiter'], pickup_late: ['pickup', 'pick-up', 'abholzeit'], return_early: ['return', 'rückgabe'], passengers: ['passenger', 'mitfahrer'], project: ['project', 'projekt'], reason: ['reason', 'begründung'], chain: ['rental', 'durchmieten'] };
function chipsFor(m) {
  const key = m.chips?.find((c) => c.action?.type === 'answer')?.action.key;
  const text = (m.text || m.draft || '').toLowerCase();
  const said = key && ASKS[key] && (text.includes('?') || ASK_WORDS[key].some((w) => text.includes(w))); // die Nachricht fragt selbst oder nennt das Thema schon
  return key && ASKS[key] && !said ? `<span class="chips-for">Still open: ${ASKS[key]}</span>` : '';
}

function messageHtml(m, d) {
  if (m.role === 'user') return `<div class="msg msg-user" data-mid="${esc(m.id)}"><div class="bubble">${esc(m.text)}</div></div>`;
  const chips = m.chips?.length ? `<div class="chips">${chipsFor(m)}${m.chips.map((c) => `<button type="button" class="chip ${c.action?.type === 'checkout' ? 'chip-go' : ''}" ${act(c.action, c.label)}>${esc(c.label)}</button>`).join('')}</div>` : '';
  const widgets = (m.widgets || []).map((w) => (W[w.type] ? W[w.type](w, d) : '')).join('');
  // writing: Das Modell schreibt den Text gerade erst (watchWriting). Der unsichtbare Entwurf hält den Platz frei, damit Widgets und Chips nicht rutschen.
  const text = m.writing ? `<div class="msg-text is-writing" data-writing><div class="msg-ghost" aria-hidden="true">${rich(m.draft || '')}</div><div class="msg-ink"><span class="typing" aria-hidden="true"></span></div></div>`
    : m.text ? `<div class="msg-text">${rich(m.text)}</div>` : '';
  return agentMsg(`${sourceHtml(m.source)}${text}${widgets}${chips}`, '', m.id);
}

// Herkunft einer Nachricht aus der Quellen-Engine: Quelle, Absender und das Zitat, auf dem die Info beruht.
const SOURCE_ICON = {
  gmail: () => svg('<rect x="3" y="5.500" width="18" height="13" rx="2"/><path d="m3.500 7 8.500 6 8.500-6"/>', 14),
  calendar: () => svg('<rect x="3.500" y="5" width="17" height="15" rx="2"/><path d="M3.500 10h17M8 3v4M16 3v4"/>', 14),
  slack: () => svg('<path d="M5 9.500h14M5 14.500h14M9.500 5v14M14.500 5v14"/>', 14),
};
function sourceHtml(s) {
  if (!s) return '';
  const icon = (SOURCE_ICON[s.kind] || SOURCE_ICON.gmail)();
  const who = s.author ? `<span class="msg-source-who">${esc(s.author.replace(/\s*<[^>]+>/, ''))}</span>` : '';
  const demo = s.demo ? '<span class="msg-source-demo">Demo data</span>' : '';
  const quote = s.quote ? `<blockquote class="msg-quote">"${esc(s.quote)}"</blockquote>` : '';
  return `<div class="msg-source">${icon}<b>${esc(s.label)}</b>${who}${demo}</div>${quote}`;
}

// ---------- Chat ----------

const chatEl = $('composer').parentElement;
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

// Ohne Anker ans Ende. Mit Anker (die eigene Frage) so weit, dass der Anfang der neuen Antwort unter dem Kopf steht.
// rolling: bis wann die App gerade selbst rollt (ms), low: tiefste Stelle, seit sie zuletzt gerollt hat. Daran misst der Knopf "zum Ende",
// ob man selbst nach oben gescrollt hat.
const reach = { rolling: 0, low: 0 };
function scrollDown(smooth = true, anchor = null) {
  const el = $('thread-scroll');
  reach.rolling = performance.now() + 900;
  reach.low = 0;
  $('to-end')?.classList.remove('is-on');
  requestAnimationFrame(() => {
    const max = el.scrollHeight - el.clientHeight;
    const want = anchor?.isConnected ? anchor.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - $('chat-head').offsetHeight - 20 : max;
    el.scrollTo({ top: Math.max(0, Math.min(max, want)), behavior: smooth && !reducedMotion() ? 'smooth' : 'instant' });
  });
  if (matchMedia('(max-width: 960px)').matches) requestAnimationFrame(() => $('thread').lastElementChild?.scrollIntoView({ block: 'end' }));
}

// Neue Antwort einblenden: Text wortweise, danach Widgets und Chips gestaffelt. Höchstens rund 600 ms,
// alles ist von Anfang an bedienbar. Das Aussehen der Bewegung steht in styles.css, hier nur die Staffelung.
function reveal(node, shown = null) { // shown: was vom Text schon live dastand ({ n Wörter, born Startzeiten }), blendet nicht noch einmal ein
  node.classList.add('is-live');
  if (reducedMotion()) return;
  let textMs = 0;
  const text = node.querySelector('.msg-text');
  if (text) {
    const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    const words = [];
    texts.forEach((t) => {
      const frag = document.createDocumentFragment();
      t.textContent.split(/(\s+)/).forEach((part) => {
        if (!part.trim()) return frag.append(part);
        const span = document.createElement('span');
        span.className = 'w';
        span.textContent = part;
        words.push(span);
        return frag.append(span);
      });
      t.replaceWith(frag);
    });
    const skip = Math.min(shown?.n || 0, words.length);
    const step = Math.min(40, 700 / Math.max(words.length - skip, 1));
    const now = performance.now();
    // Ein negativer Verzug setzt das Einblenden dort fort, wo es im Live-Text gerade war: nichts blendet doppelt ein
    words.forEach((span, i) => { span.style.animationDelay = `${Math.round(i < skip ? Math.min(0, (shown.born[i] ?? 0) - now) : (i - skip) * step)}ms`; });
    textMs = (words.length - skip) * step;
  }
  const start = Math.min(textMs * 0.6, 400);
  [...node.querySelectorAll('.msg-body > .widget, .msg-body > .w-offers, .msg-body > .chips')].forEach((part, i) => {
    part.style.setProperty('--d', `${Math.round(start + i * 140)}ms`);
  });
  setTimeout(() => node.classList.add('is-done'), 2400);
}

// Unterbrechen: Klick, Taste oder die nächste Nachricht zeigen sofort den fertigen Zustand.
function finishReveal() {
  $('thread').querySelectorAll('.msg.is-live:not(.is-done)').forEach((n) => n.classList.add('is-done'));
}

// Karussell: Pfeile und Kanten-Fade nur dort, wo es weitergeht.
function carouselState(row) {
  const max = row.scrollWidth - row.clientWidth;
  const box = row.closest('.w-offers');
  box.classList.toggle('can-prev', row.scrollLeft > 8);
  box.classList.toggle('can-next', row.scrollLeft < max - 8);
}

// Markierungen folgen immer der aktuellen Buchung, auch in älteren Nachrichten.
// Nur die neueste Autoauswahl bleibt offen (und nur, solange noch gebucht werden kann), ältere klappen ein.
function syncSelection(d = state.detail) {
  const b = d?.booking;
  if (!b) return;
  const thread = $('thread');
  const open = d.status === 'open' || d.status === 'declined';
  const lists = [...thread.querySelectorAll('.w-offers')];
  lists.forEach((n, i) => n.classList.toggle('is-current', open && i === lists.length - 1));
  thread.querySelectorAll('.offer').forEach((n) => {
    const on = n.dataset.offer === b.offer?.id;
    const delta = n.querySelector('.offer-delta');
    const label = on ? PICKED : esc(deltaText(Number(n.dataset.total) - (b.offer?.price_total ?? 0)));
    n.setAttribute('aria-pressed', on);
    if (delta.innerHTML !== label) delta.innerHTML = label;
  });
  // Chef-Brief: steht die Begründung, zeigt jede Vorschau im Verlauf sie statt der Vorschläge zum Antippen
  if (d.note) thread.querySelectorAll('.brief-why').forEach((n) => { n.outerHTML = `<p class="brief-note"><b>Your reason:</b> ${esc(d.note)}</p>`; });
  thread.querySelectorAll('.row[data-station]').forEach((n) => n.setAttribute('aria-pressed', n.dataset.station === b.station?.id));
  thread.querySelectorAll('.row[data-protection]').forEach((n) => n.setAttribute('aria-pressed', n.dataset.protection === b.protection));
  thread.querySelectorAll('.row[data-mileage]').forEach((n) => n.setAttribute('aria-pressed', n.dataset.mileage === b.mileage));
  thread.querySelectorAll('.row[data-return]').forEach((n) => n.setAttribute('aria-pressed', n.dataset.return === `${(b.return_station || b.station)?.id}|${b.return}`));
  thread.querySelectorAll('.row[data-extra]').forEach((n) => {
    const on = (b.extras || []).includes(n.dataset.extra);
    n.setAttribute('aria-checked', on);
    n.dataset.act = JSON.stringify({ type: 'set_extra', id: n.dataset.extra, on: !on });
    n.dataset.label = `${on ? 'Remove' : 'Add'} ${n.dataset.title}`;
  });
  thread.querySelectorAll('.w-offers.is-current .offer-row').forEach((row) => {
    if (!row.dataset.ready) {
      const on = row.querySelector('.offer[aria-pressed="true"]');
      if (on && on.offsetLeft + on.offsetWidth * 0.5 > row.clientWidth) row.scrollTo({ left: on.offsetLeft, behavior: 'instant' });
      row.dataset.ready = '1';
    }
    carouselState(row);
  });
}

// Vorschläge über dem Feld, wenn die letzte Antwort keine eigenen Chips mitbringt.
function renderSuggest(d) {
  const last = d.messages?.[d.messages.length - 1];
  const show = !!d.booking && (d.status === 'open' || d.status === 'declined') && !(last?.role === 'agent' && last.chips?.length);
  const items = !show ? [] : [
    ['Show other cars', { type: 'show', what: 'offers' }],
    d.booking.offer?.electric ? ['Rather a combustion car', { type: 'show', what: 'plain' }] : ['Can it be electric?', { type: 'show', what: 'ev' }],
    ['Show company rules', { type: 'show', what: 'rules' }],
  ];
  const html = items.map(([label, action]) => `<button type="button" class="chip" ${act(action, label)}>${esc(label)}</button>`).join('');
  if ($('suggest').innerHTML !== html) $('suggest').innerHTML = html;
  $('suggest').hidden = !show;
}

function renderThread(full) {
  const d = state.detail;
  const thread = $('thread');
  const echoed = !!thread.querySelector('.msg-user.is-temp');
  const waiting = !!thread.querySelector('.msg-agent.is-temp');
  const temp = thread.querySelector('.msg-agent.is-temp.is-saying'); // die Antwort stand schon als Live-Text da: die fertige Nachricht übernimmt ihn ohne Sprung
  const said = temp ? { text: say.text, n: temp.querySelectorAll('.say .w').length, born: say.born, h: temp.dataset.h } : null;
  if (full) {
    state.seen = new Set();
    thread.innerHTML = '';
  }
  thread.querySelectorAll('.is-temp').forEach((n) => n.remove());
  const fresh = d.messages.filter((m) => !state.seen.has(m.id));
  fresh.forEach((m) => state.seen.add(m.id));
  if (fresh.length) {
    finishReveal();
    thread.insertAdjacentHTML('beforeend', fresh.map((m) => messageHtml(m, d)).join(''));
    const msgs = [...thread.querySelectorAll('.msg')];
    msgs.forEach((n, i) => n.classList.toggle('is-old', i < msgs.length - 1));
    const nodes = msgs.slice(-fresh.length);
    // Live: Antwort auf eine eigene Nachricht oder ein Vorschlag, auf den gerade gewartet wurde. Sonst (Case geöffnet) steht alles sofort da.
    const live = !full || waiting;
    nodes.forEach((n, i) => {
      const mine = n.classList.contains('msg-user');
      const kept = said && !mine && i === nodes.length - 1 && (fresh[i].text || '').startsWith(said.text) ? said : null;
      if (kept?.h) { // gleiche Mindesthöhe wie der Live-Text: am Ende des Chats rutscht nichts
        n.style.setProperty('--h', `${kept.h}px`);
        n.classList.add('is-held');
      }
      if (!live || (mine && echoed)) n.classList.add('is-still');
      else if (!mine) reveal(n, kept);
      if (mine && echoed) fx.land(n.querySelector('.bubble')); // eine Blase, die noch vom Chip herüberfliegt, fliegt weiter
    });
    if (!live) {
      thread.classList.remove('is-swap');
      thread.getBoundingClientRect();
      thread.classList.add('is-swap');
    }
    // Live: die eigene Frage nach oben. Case geöffnet: der Anfang der letzten Orca-Nachricht bleibt unter dem Kopf sichtbar.
    scrollDown(!full, live ? nodes.findLast((n) => n.classList.contains('msg-user')) || nodes[0] : nodes.findLast((n) => n.classList.contains('msg-agent')));
  }
  if (d.status === 'preparing') { // der Vorschlag wird gebaut: das Gespräch davor bleibt stehen, darunter läuft das Live-Protokoll der echten Schritte (watchBuild)
    thread.insertAdjacentHTML('beforeend', agentMsg(BUILDING, 'is-temp is-build'));
    watchBuild(d.id);
    scrollDown(!full);
  }
  if (d.status === 'error') thread.insertAdjacentHTML('beforeend', agentMsg(`<div class="msg-text"><p>I could not get an offer from SIXT for this meeting: ${esc(d.error || 'unknown error')}.</p></div><div class="chips"><button type="button" class="chip" data-retry>Try again</button></div>`, 'is-temp')); // the conversation before stays visible
  syncSelection(d);
  renderSuggest(d);
  watchWriting(); // eine Nachricht, deren Text das Modell gerade erst schreibt, wächst live weiter
  syncPlaceholder(d);
}

// Platzhalter der Eingabe. Die lange Form nur, wenn sie ganz ins Feld passt, sonst die kurze: gemessen wird der Text gegen die Breite des Feldes,
// wie es mit der Buchung rechts steht (applyDetail ruft das nach renderBooking noch einmal auf, vorher ist die rechte Spalte beim ersten Öffnen noch ausgeblendet).
let placeholderCtx;
function syncPlaceholder(d) {
  const el = $('message');
  const cs = getComputedStyle(el);
  const room = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  placeholderCtx ??= document.createElement('canvas').getContext('2d');
  placeholderCtx.font = `${cs.fontSize} ${cs.fontFamily}`;
  const pick = (long, short) => (placeholderCtx.measureText(long).width + 12 <= room ? long : short);
  el.placeholder = d.status === 'preparing' ? 'You can type in a moment' : d.status === 'draft' ? pick('Where and when? For example: Thursday 10:00 to Stuttgart', 'Where and when?') : d.status === 'pending' || d.status === 'approved' ? 'Another question about this trip?' : pick(PLACEHOLDER, 'What should change?');
}

function renderChatHead() {
  const d = state.detail;
  const e = d.event;
  if (d.status === 'draft') {
    $('chat-head').innerHTML = `<h2>${esc(e.title)}</h2><div class="chat-meta"><span>${I.cal(15)}No calendar event: tell Orca where and when</span></div>`;
    return;
  }
  const time = e.all_day ? 'All day' : `${fmtTime.format(date(e.start))} to ${fmtTime.format(date(e.end))}`;
  $('chat-head').innerHTML = `<h2>${esc(e.title)}</h2><div class="chat-meta"><span>${I.cal(15)}${esc(fmtDay.format(date(e.start)))}, ${time}</span><span>${I.pin(15)}${esc(e.location || '')}</span></div>`;
}

// ---------- Buchung (rechts) ----------

const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const ICO = {
  seat: svg('<circle cx="12" cy="7.500" r="3.500"/><path d="M5 20.500c.700-4.200 3.500-6.500 7-6.500s6.300 2.300 7 6.500"/>', 14),
  bag: svg('<rect x="5" y="7.500" width="14" height="12.500" rx="2.500"/><path d="M9 7.500V5.500A1.500 1.500 0 0 1 10.500 4h3A1.500 1.500 0 0 1 15 5.500v2M9.500 11.500v5M14.500 11.500v5"/>', 14),
  road: svg('<path d="M7 20.500 9.500 3.500M17 20.500 14.500 3.500M12 5v2.500M12 10.500V13M12 16v3"/>', 15),
  plus: svg('<circle cx="12" cy="12" r="8.500"/><path d="M12 8.500v7M8.500 12h7"/>', 15),
  lock: svg('<rect x="5" y="10.500" width="14" height="10" rx="2.500"/><path d="M8.500 10.500V8a3.500 3.500 0 0 1 7 0v2.500"/>', 18),
  more: svg('<path d="m6 14.500 6-6 6 6"/>', 14, 2.4),
};

// Preis zählt um. Unterbrechbar: ein neuer Wechsel startet beim gerade angezeigten Betrag, nicht beim alten Ziel.
// Der Tagespreis auf der Bühne zählt im selben Takt mit (eigener Zähler dayCount), damit beide Preise der Buchung wie eine Bewegung wirken.
const count = { raf: 0, now: null };
const dayCount = { raf: 0, now: null };
function tween(el, from, to, c = count) {
  if (!el && c === count) tween(null, null, null, dayCount); // Zurücksetzen gilt für beide Zähler
  cancelAnimationFrame(c.raf);
  const start = c.now ?? from;
  c.now = null;
  if (!el || start == null || start === to || calm()) return;
  const t0 = performance.now();
  el.classList.add('is-counting');
  el.textContent = eur.format(start);
  const step = (t) => {
    const p = Math.min(1, (t - t0) / 640);
    const v = start + (to - start) * (1 - (1 - p) ** 4);
    c.now = p < 1 ? v : null;
    el.textContent = eur.format(p < 1 ? v : to);
    if (p < 1) c.raf = requestAnimationFrame(step);
    else el.classList.remove('is-counting');
  };
  c.raf = requestAnimationFrame(step);
}

// Autowechsel auf der Bühne: das alte Auto fährt nach links ab, das neue kommt von rechts.
// Web Animations statt Keyframes, damit ein zweiter Wechsel mitten in der Bewegung dort ansetzt, wo das Auto gerade steht.
function swapCar(o, animate) {
  const box = $('stage-cars');
  const src = o?.image_large || o?.image || '';
  const cur = box.querySelector('.stage-car:not(.is-leaving)');
  if (cur && cur.dataset.src === src) return;
  const quiet = calm();
  box.querySelectorAll('.is-leaving').forEach((n) => n.remove());
  if (cur && !animate) cur.remove();
  else if (cur) {
    const cs = getComputedStyle(cur);
    const from = { transform: cs.transform === 'none' ? 'translateX(0) scale(1)' : cs.transform, opacity: cs.opacity };
    cur.getAnimations().forEach((a) => a.cancel());
    cur.classList.add('is-leaving');
    cur.classList.remove('is-pending');
    cur.animate([from, quiet ? { opacity: 0 } : { transform: 'translateX(-34%) scale(.95)', opacity: 0 }], { duration: quiet ? 160 : 320, easing: 'cubic-bezier(.4, 0, .9, .6)', fill: 'forwards' })
      .finished.then(() => cur.remove(), () => {});
  }
  $('stage').classList.toggle('is-noimg', !src);
  if (!src) return;
  const img = new Image();
  img.className = 'stage-car is-pending';
  img.alt = o.title;
  img.dataset.src = src;
  box.append(img);
  const show = () => {
    if (!img.isConnected || img.classList.contains('is-leaving')) return;
    img.classList.remove('is-pending');
    if (!animate) return;
    img.animate(quiet ? [{ opacity: 0 }, { opacity: 1 }] : [{ transform: 'translateX(36%) scale(.95)', opacity: 0, filter: 'blur(8px)' }, { transform: 'translateX(0) scale(1)', opacity: 1, filter: 'blur(0)' }],
      { duration: quiet ? 200 : 660, delay: quiet || !cur ? 0 : 110, easing: 'cubic-bezier(.2, .9, .25, 1)', fill: 'backwards' });
  };
  img.src = src;
  img.decode().then(show, show);
}

// Ein Bild, das nicht lädt, verschwindet, statt als kaputtes Symbol auf der Bühne zu stehen.
document.addEventListener('error', (ev) => {
  const img = ev.target;
  const host = img instanceof HTMLImageElement ? img.closest('.stage, .b-peek-car') : null;
  if (!host) return;
  host.classList.add('is-noimg');
  img.remove();
}, true);

const whenHtml = (s) => `<span>${esc(fmtShort.format(date(s)))},</span> <span>${esc(fmtTime.format(date(s)))}</span>`;
const specsHtml = (o) => [
  o.passengers && `<span class="spec" title="${esc(o.passengers)} seats">${ICO.seat}${esc(o.passengers)}<span class="sr-only"> seats</span></span>`,
  o.bags && `<span class="spec" title="${esc(o.bags)} bags">${ICO.bag}${esc(o.bags)}<span class="sr-only"> bags</span></span>`,
  o.transmission && `<span class="spec">${esc(o.transmission)}</span>`,
  o.electric && `<span class="spec spec-ev">${I.bolt(13)}Electric</span>`,
].filter(Boolean).join('');

// Fakten der Buchung, zweispaltig. Für die Buchungsspalte und die Freigabe-Karte des Chefs. changed(...) markiert vom Chat geänderte Zeilen.
function factsHtml(b, changed = () => '') {
  const [kst] = String(b.cost_center || '').split(' ');
  const km = b.mileage_info;
  const over = km?.included_km != null && b.trip_km != null && km.included_km < b.trip_km ? b.trip_km - km.included_km : 0;
  const extras = b.extras_info || [];
  return `<dl class="facts">
    <div class="fact${changed('station', 'pickup')}"><dt>${I.key(15)}Pickup</dt><dd>${whenHtml(b.pickup)}<small title="${esc(b.station.address || '')}">${esc(b.station.title)}</small></dd></div>
    <div class="fact${changed('station', 'return', 'return_station')}"><dt>${I.back(15)}Return</dt><dd>${whenHtml(b.return)}<small${b.return_station ? ` title="${esc(b.return_station.address || '')}"` : ''}>${esc((b.return_station || b.station).title)}${b.return_station ? ' <b class="fact-tag">One-way</b>' : ''}</small></dd></div>
    <div class="fact${changed('protection')}"><dt>${I.shield(15)}Protection</dt><dd>${esc(b.protection_info.title)}<small>${esc(b.protection_info.text || '')}</small></dd></div>
    ${km ? `<div class="fact${changed('mileage')}"><dt>${ICO.road}Mileage</dt><dd>${esc(km.title)}${km.included_km != null ? ' included' : ''}<small>${b.trip_km != null ? `Your route: ${b.trip_round ? 'round trip' : 'whole trip'} about ${esc(b.trip_km)} km` : esc(km.text || '')}${over ? ` <b class="fact-warn">${esc(over)} km over</b>` : ''}</small></dd></div>` : ''}
    ${extras.length ? `<div class="fact${changed('extras')}"><dt>${ICO.plus}Extras</dt><dd>${extras.map((x) => esc(x.title || x.label)).join(', ')}</dd></div>` : ''}
    <div class="fact"><dt>${I.tag(15)}Cost center</dt><dd>${esc(kst)}${b.project ? `<small>${esc(b.project)}</small>` : ''}</dd></div>
  </dl>`;
}

// SIXT liefert den Untertitel als "oder ähnlich | Sedan": die Karosserie ist schon Englisch, nur "oder ähnlich" wird übersetzt.
const subtitle = (o) => String(o?.subtitle || '').replace(/oder ähnlich/gi, 'or similar');
const GHOST = `<span class="stage-ghost">${I.car(84)}</span>`; // Umriss, falls das Fahrzeugbild fehlt

// Woraus sich der Gesamtpreis zusammensetzt, sobald er vom Tagespreis mal Tage abweicht (Kilometer, Schutz, Extras).
function priceParts(b) {
  const o = b.offer;
  if (!o) return '';
  const extras = (b.extras_info || []).reduce((sum, x) => sum + (x.price || 0) * (x.per_day ? b.days : 1), 0);
  const parts = [['Car', o.price_total], ['Mileage', b.mileage_info?.price_total], ['Protection', (b.protection_info?.per_day || 0) * b.days], ['Extras', extras]].filter(([, v], i) => i === 0 || v >= 0.005);
  return parts.length > 1 ? parts.map(([k, v]) => `${k} ${eur.format(v)}`).join(' + ') : '';
}

const checkHtml = (b, text, extra = '') => `<div class="check${b.check.compliant ? '' : ' is-over'}">${b.check.compliant ? I.check(16) : I.alert(16)}<span>${esc(b.check.compliant ? 'Fits the company rules' : text)}</span>${extra}</div>`;

// ---------- Abholpass (rechts, sobald die Fahrt freigegeben ist) ----------
// Die Spalte wechselt vom Konfigurator zur Karte für den Reisetag: wann, wo, welche Nummer, was gilt.
// Alle Zeiten kommen aus dem Plan der Buchung und laufen gegen die Uhr des Geräts. Einen Live-Status vom Fahrzeug gibt es nicht.
const eurFlat = (v) => (Number.isInteger(Number(v)) ? `€${Number(v)}` : eur.format(v));
function until(iso, now) {
  const t = date(iso);
  const min = Math.round((t - now) / 60000);
  if (min < 60) return `in ${Math.max(min, 1)} min`;
  if (min < 48 * 60) { const h = Math.round(min / 60); return `in ${h} ${h === 1 ? 'hour' : 'hours'}`; }
  return `in ${Math.round((new Date(t).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 864e5)} days`;
}
// Vor der Abholung zählt der Pass zur Abholung, unterwegs zur Rückgabe.
function passClock(b, now = new Date(), done = false) {
  if (done) return { what: 'Trip', rest: 'completed', plan: 'Car returned. The booking receipt is in the chat.' }; // zurückgegeben (summary.done): keine Uhr mehr
  if (now < date(b.pickup)) return { what: 'Pickup', rest: until(b.pickup, now), plan: `Planned: ${when(b.pickup)}` };
  if (now < date(b.return)) return { what: 'Return', rest: until(b.return, now), plan: `Planned: ${when(b.return)}` };
  return { what: 'Trip', rest: 'ended', plan: `Planned return: ${when(b.return)}` };
}
// SIXT liefert die Adresse als "Straße, Ort, PLZ, Land": im Pass steht sie als "Straße, PLZ Ort".
function postal(address) {
  const p = String(address || '').split(',').map((x) => x.trim()).filter(Boolean);
  return p.length >= 3 && /^\d{4,5}$/.test(p[2]) ? `${p[0]}, ${p[2]} ${p[1]}` : p.join(', ');
}
// Selbstbeteiligung als Antwort auf "Im Schadensfall zahlst du": aus "Selbstbeteiligung: bis 1.100,00 €" wird "bis 1.100,00 €".
// Text kommt vom Backend: deutsche und englische Fassung werden beide erkannt.
const riskText = (t) => (/keine selbstbeteiligung|no (excess|deductible)/i.test(t || '') ? 'nothing' : String(t || '').replace(/^(Selbstbeteiligung|Excess|Deductible):?\s*/i, ''));
const ROUTE = svg('<path d="M6 19V9a3.500 3.500 0 0 1 3.500-3.500H18"/><path d="m14.500 2 3.500 3.500-3.500 3.500"/><circle cx="6" cy="20" r="1.600"/>', 15, 2.2);
const BRING = svg('<rect x="3" y="5.500" width="18" height="13" rx="2.500"/><circle cx="8.500" cy="11" r="2"/><path d="M5.500 16c.500-1.500 1.600-2.200 3-2.200s2.500.700 3 2.200M14.500 10h4M14.500 13.500h3"/>', 16);

// fresh: die Freigabe kam eben an (der Pass baut sich einmal auf). newAdj: so viele Änderungen am Ende der Liste sind neu und leuchten kurz.
function passHtml(d, fresh = false, newAdj = 0) {
  const b = d.booking;
  const a = d.approval || {};
  const s = b.station || {};
  const done = !!d.done; // Auto zurück: der Pass wird zum Rückblick, ohne Uhr, Route und Mitbringen
  const c = passClock(b, new Date(), done);
  const km = b.mileage_info;
  const prot = b.protection_info || {};
  const risk = riskText(prot.text);
  const days = `${b.days} ${b.days === 1 ? 'day' : 'days'}`;
  const route = Number.isFinite(s.lat) && Number.isFinite(s.lon) ? `https://www.openstreetmap.org/?mlat=${s.lat}&mlon=${s.lon}#map=16/${s.lat}/${s.lon}` : '';
  const row = (icon, label, value) => `<div><dt>${icon}${label}</dt><dd>${value}</dd></div>`;
  const adj = d.adjustments || [];
  // Änderungen nach der Freigabe, die im Spielraum lagen: Text und Betrag, ohne neue Freigabe.
  const within = d.tolerance != null ? `up to ${esc(eurFlat(d.tolerance))}` : '';
  const changes = adj.length ? `<div class="pass-adj">
      <p class="pass-adj-head">${I.check(15, 3)}<b>Changed on the way, within tolerance</b>${within ? `<span class="num">${within}</span>` : ''}</p>
      <ul>${adj.map((x, i) => `<li${i >= adj.length - newAdj ? ' class="is-new"' : ''}><span>${esc(x.text)}</span>${x.delta != null ? `<b class="num">${esc(deltaText(Number(x.delta)))}</b>` : ''}</li>`).join('')}</ul>
    </div>` : '';
  return `<div class="pass${fresh ? ' is-fresh' : ''}">
    <div class="pass-when"><h2 class="pass-count" id="pass-count">${esc(`${c.what} ${c.rest}`)}</h2><p class="pass-plan num" id="pass-plan">${esc(c.plan)}</p></div>
    <div class="pass-station">
      <span class="row-ico">${stationIcon(s.type)}</span>
      <p><b>${esc(s.title || '')}</b>${s.address ? `<span>${esc(postal(s.address))}</span>` : ''}${s.hours_text ? `<span class="num">${esc(s.hours_text)}</span>` : ''}</p>
      ${route && !done ? `<a class="pass-route" href="${esc(route)}" target="_blank" rel="noopener" title="Opens OpenStreetMap in a new tab">${ROUTE}Directions to station</a>` : ''}
    </div>
    <div class="pass-res"><b class="pass-no num">${esc(a.reservation || 'Number to follow')}</b><span>${a.real === true ? 'Test reservation at SIXT (stage)' : a.reservation ? 'Simulated number' : 'Reservation number pending'}</span></div>
    <dl class="pass-rows">
      ${row(I.tag(15), adj.length ? 'Price incl. changes' : 'Agreed price', `${eur.format(b.price_total)}<small>${esc(days)}</small>`)}
      ${km ? row(ICO.road, 'Mileage', `${esc(km.title)}${km.included_km != null && !km.price_total ? '<small>included</small>' : ''}`) : ''}
      ${row(I.back(15), done ? 'Planned return' : 'Return by', `${whenHtml(b.return)}${b.return_station ? `<small class="pass-at" title="${esc(b.return_station.address || '')}">One-way, return at ${esc(b.return_station.title)}</small>` : ''}`)}
      ${risk || prot.title ? row(I.shield(15), 'If damaged, you pay', esc(risk || prot.title)) : ''}
    </dl>
    ${changes}
    ${done ? `<p class="pass-bring">${RECEIPT}<span><b>Booking receipt in the chat.</b> The SIXT invoice confirms the final amount.</span></p>`
    : `<p class="pass-bring">${BRING}<span><b>Bring:</b> driver's license and ID<small>General note, applies to every rental.</small></span></p>`}
  </div>`;
}

// Die Uhr im Pass läuft weiter, auch wenn sich an der Buchung nichts ändert.
setInterval(() => {
  const d = state.detail;
  if (d?.status !== 'approved' || !d.booking || !$('pass-count')) return;
  const c = passClock(d.booking, new Date(), !!d.done);
  const head = `${c.what} ${c.rest}`;
  if ($('pass-count').textContent !== head) $('pass-count').textContent = head;
  if ($('pass-plan').textContent !== c.plan) $('pass-plan').textContent = c.plan;
  const peek = $('pass-peek');
  if (peek && peek.dataset.at !== head) peek.outerHTML = passPeek(c);
}, 20000);
const passPeek = (c) => `<p class="pass-peek" id="pass-peek" data-at="${esc(`${c.what} ${c.rest}`)}"><span>${esc(c.what)}</span><b class="num">${esc(c.rest)}</b></p>`;

// Fuß der Buchung: Regelstatus, offene Punkte, Preis und der Knopf. Nach dem Buchen die Strecke Gebucht, Freigabe, Reserviert.
function bookingFoot(d, prev = null) {
  const b = d.booking;
  const o = b.offer;
  const open = $('booking').classList.contains('is-open');
  const peek = `<button type="button" class="b-peek" data-peek aria-expanded="${open}" aria-controls="b-detail"><span class="b-peek-car">${o?.image ? `<img src="${esc(o.image)}" alt="">` : ''}</span><span class="b-peek-text"><span class="b-peek-name">${esc(o ? o.title : 'No offer')}</span><span class="b-peek-more">Details${ICO.more}</span></span></button>`;
  const diff = prev && Math.abs(prev.total - b.price_total) >= 0.005 ? b.price_total - prev.total : 0;
  const delta = diff ? `<span class="total-delta${diff < 0 ? ' is-less' : ''}">${diff < 0 ? '−' : '+'}${eur.format(Math.abs(diff))}</span>` : '';
  const head = `${peek}${checkHtml(b, b.check.reason)}`;
  const parts = priceParts(b);
  const total = `<div class="total"><span class="total-label">Total for ${b.days} ${b.days === 1 ? 'day' : 'days'}${delta}</span><span class="total-price num" id="total">${eur.format(b.price_total)}</span>${parts ? `<span class="total-parts">${esc(parts)}</span>` : ''}</div>`;
  if (d.status === 'pending' || d.status === 'approved') {
    const ok = d.status === 'approved';
    const fresh = prev && prev.status !== d.status ? (prev.status === 'pending' ? ' is-fresh from-half' : ' is-fresh') : '';
    const isNew = (i) => (fresh && (prev.status === 'pending' ? i > 0 : i === 0) ? ' is-new' : '');
    // Freigegeben: die Spalte ist jetzt der Abholpass (passHtml). Die drei Schritte bleiben als eine kompakte Zeile stehen.
    if (ok) {
      return `${peek}${passPeek(passClock(b, new Date(), !!d.done))}<ol class="steps is-approved is-compact${fresh}" aria-label="Booking status">
      ${['Booked', d.approval?.by === 'orca' ? 'By mandate' : 'Approved', d.done ? 'Returned' : 'Reserved'].map((t, i) => `<li class="is-done${i === 2 ? ' is-goal' : ''}${isNew(i)}"><i>${I.check(11, 3.4)}</i><span>${t}</span></li>`).join('')}
    </ol>`;
    }
    return `${head}${total}<ol class="steps${ok ? ' is-approved' : ''}${fresh}">
      <li class="is-done${isNew(0)}"><i>${I.check(14, 3)}</i><span>Booked</span></li>
      <li class="${ok ? 'is-done' : 'is-now'}${ok ? isNew(1) : ''}"><i>${ok ? I.check(14, 3) : I.clock(14)}</i><span>${ok ? 'Approved' : 'Awaiting approval'}</span></li>
      <li class="is-goal${ok ? ` is-done${isNew(2)}` : ''}"><i>${ok ? I.check(14, 3) : I.key(13)}</i><span>Reserved</span></li>
    </ol>
    <p class="b-fine">${ok ? `Reservation ${esc(d.approval.reservation)} · test booking, simulated` : `The request is with ${esc(b.approver)}. Billed to the company.`}</p>`;
  }
  const n = b.missing.length;
  const declined = d.status === 'declined' ? `<p class="b-note">${I.x(16)}<span>${esc(b.approver)} declined${d.approval?.comment ? `: ${esc(d.approval.comment)}` : '.'}</span></p>` : '';
  // Offene Punkte sperren den Knopf (oranger Punkt). Annahmen (booking.assumed) sperren nichts und stehen leise daneben: so gilt die Buchung gerade.
  // Die Kostenstelle als Annahme steht schon in den Fakten darüber. Ein Klick führt zu den Antwortknöpfen im Chat.
  const soft = []; // Annahmen (booking.assumed) stehen nicht mehr als Chips da, Wunsch des Nutzers
  const asks = n || soft.length ? `<div class="open-list">${b.missing.map((m) => `<button type="button" class="open-item" data-ask="${esc(m.key)}">${esc(m.label)}</button>`).join('')}${soft.map((m) => `<button type="button" class="open-item is-soft" data-ask="${esc(m.key)}" title="Not right? Click and Orca will ask in the chat">${esc(m.label)}</button>`).join('')}</div>` : '';
  // Der Knopf heißt immer nach der Aktion. Gesperrt trägt er ein Schloss, der Grund steht als offene Punkte direkt darüber.
  const label = d.status === 'declined' ? 'Request again' : b.check.compliant ? 'Book now' : 'Book and request approval';
  const why = n === 1 ? 'Locked, 1 question is still open' : `Locked, ${n} questions are still open`;
  // Was nach dem Klick passiert, in einem Satz: mit Vollmacht reserviert Orca selbst (booking.self_approve), sonst entscheidet der Chef.
  const fine = b.can_checkout ? `<p class="b-fine">${b.self_approve ? `Within ${esc(b.approver)}'s booking mandate, Orca reserves right away.` : `${esc(b.approver)} approves next.`} Billed to the company.</p>` : '';
  const ready = prev && !prev.can && b.can_checkout ? ' is-ready' : '';
  return `${head}${declined}${asks}${total}<button type="button" class="cta${ready}" id="cta" ${b.can_checkout ? '' : `disabled${n ? ` title="${why}"` : ''}`}>${b.can_checkout ? '' : ICO.lock}<span>${esc(label)}</span></button>${fine}`;
}

// Langer Fahrzeugname ("Mercedes-AMG SL 63 4MATIC+"): passt er nicht in die erlaubten Zeilen der Bühne, wird er kleiner gesetzt (.is-long in styles.css),
// statt abgeschnitten zu werden. Kurze Namen bleiben unverändert, die Bühne springt nicht.
function fitStageName() {
  const n = $('stage-head')?.querySelector('.stage-name');
  if (!n) return;
  n.classList.remove('is-long');
  n.classList.toggle('is-long', n.scrollHeight > n.clientHeight * 1.25); // eine abgeschnittene Zeile mehr, nicht nur die Unterlängen der engen Zeilenhöhe
}

// Die Spalte bleibt stehen, nur ihr Inhalt wechselt: so kann das Auto wechseln, der Preis umzählen und eine Zeile aufleuchten,
// ohne dass alles neu aufgebaut wird. state.shown merkt sich, was zuletzt zu sehen war.
// Derselbe Stand wird nicht zweimal gezeichnet (zwei Abfragen können gleichzeitig zurückkommen), sonst bricht die laufende Bewegung ab.
function renderBooking(force = false) {
  const d = state.detail;
  const el = $('booking');
  if (!d || !d.booking) {
    const failed = d?.status === 'error';
    const draft = d?.status === 'draft';
    tween(null);
    el.classList.remove('is-open', 'is-pass');
    $('workspace').classList.add('no-booking'); // rechts nichts zeigen, solange es keine Buchung gibt: der Chat bekommt den Platz
    el.innerHTML = `<div class="b-detail"><div class="stage"><div class="stage-empty">${failed || draft ? '' : SPIN}<span>${failed ? 'No offer loaded' : draft ? 'Once destination, day and time are set, Orca builds your booking here' : 'Building your proposal'}</span></div></div><div class="b-scroll"><div class="facts">${'<div class="fact"><div class="skeleton"></div><div class="skeleton"></div></div>'.repeat(4)}</div></div></div>`;
    state.shown = null;
    return;
  }
  $('workspace').classList.remove('no-booking');
  const b = d.booking;
  const o = b.offer;
  const prev = state.shown && state.shown.id === d.id && $('stage-cars') ? state.shown : null;
  const key = JSON.stringify([d.seq, d.status, b, d.approval, d.adjustments, d.tolerance]);
  if (prev && prev.key === key && !force) return;
  const flash = prev && prev.seq !== d.seq ? new Set(b.changed) : new Set();
  const changed = (...keys) => (keys.some((k) => flash.has(k)) ? ' is-changed' : '');
  const swap = Boolean(prev && prev.offer !== o?.id);
  if (!prev) {
    tween(null);
    el.innerHTML = `<div class="b-detail" id="b-detail"><div class="stage" id="stage"><div id="stage-head"></div><div class="stage-carbox">${GHOST}<div class="stage-cars" id="stage-cars"></div></div><div id="stage-foot"></div></div><div class="b-scroll" id="b-body"></div></div><div class="b-foot" id="b-foot"></div>`;
  }
  const fresh = swap ? ' is-in' : '';
  $('stage-head').outerHTML = `<div class="stage-head${fresh}" id="stage-head"><div class="stage-name">${esc(o ? o.title : 'No offer')}</div><div class="stage-sub">${esc(subtitle(o))}</div></div>`;
  $('stage-foot').outerHTML = `<div class="stage-foot${fresh}" id="stage-foot">${o ? `<div class="stage-price"><b>${eur.format(b.price_day)}</b><span>/ day</span></div><div class="stage-specs">${specsHtml(o)}</div>` : ''}</div>`;
  fitStageName();
  swapCar(o, !prev || swap);
  const pass = d.status === 'approved'; // freigegeben: Abholpass statt Konfigurator
  el.classList.toggle('is-pass', pass);
  const adjN = (d.adjustments || []).length;
  $('b-body').innerHTML = pass ? passHtml(d, Boolean(prev && prev.status !== 'approved'), prev?.status === 'approved' ? adjN - prev.adj : 0) : factsHtml(b, changed);
  // Bewegung im Fuß: was bleibt, gleitet an seinen neuen Platz, ein beantworteter Punkt blendet an seiner Stelle aus, ein gewechselter Regelstatus rückt neu ein.
  const foot = $('b-foot');
  const footParts = '.check, .open-item, .total, .cta, .steps, .b-fine, .b-note';
  const moved = prev ? fx.places(foot, footParts) : null;
  foot.innerHTML = bookingFoot(d, prev);
  fx.glide(foot, footParts, moved, '.open-item');
  if (prev && prev.ok !== b.check.compliant) fx.once(foot.querySelector('.check'), 'is-shift');
  if (prev) tween($('total'), prev.total, b.price_total);
  if (prev) tween($('stage-foot').querySelector('.stage-price b'), prev.day, b.price_day, dayCount);
  state.shown = { id: d.id, key, seq: d.seq, offer: o?.id, total: b.price_total, can: b.can_checkout, status: d.status, adj: adjN, day: b.price_day, ok: b.check.compliant };
}

// ---------- Ablauf ----------

const canTalk = () => !!(state.detail?.booking || state.detail?.status === 'draft');

function applyDetail(d, full = false) {
  state.detail = d;
  const i = state.cases.findIndex((c) => c.id === d.id);
  if (i >= 0) state.cases[i] = { ...state.cases[i], ...Object.fromEntries(Object.keys(state.cases[i]).map((k) => [k, d[k]])) };
  renderRail();
  // Der Kopf folgt dem Termin: aus "Neue Buchung" wird der Termin, sobald Ziel und Zeit stehen, auch ohne dass der Verlauf neu aufgebaut wird.
  const headKey = JSON.stringify([d.status === 'draft', d.event?.title, d.event?.start, d.event?.end, d.event?.location]);
  if (full || headKey !== state.headKey) renderChatHead();
  state.headKey = headKey;
  renderThread(full);
  renderBooking();
  syncPlaceholder(d); // erst jetzt steht fest, ob rechts die Buchung Platz nimmt
  renderPrefs(d.preferences); // Wie immer: die Antwort kann eine Gewohnheit gemerkt oder vergessen haben
  const locked = d.status !== 'open' && d.status !== 'declined';
  $('message').disabled = d.status === 'draft' ? false : locked && d.status !== 'pending' && d.status !== 'approved' ? true : !d.booking;
}

async function select(id) {
  if (state.busy) return;
  leaveStack(); // eine Fahrt zu öffnen schließt den Entscheidungs-Stapel
  state.selected = id;
  history.replaceState(null, '', `${location.pathname}${location.search}#${encodeURIComponent(id)}`);
  $('chat-empty').hidden = true;
  ['chat-head', 'thread-scroll', 'composer'].forEach((x) => { $(x).hidden = false; });
  renderRail();
  const d = await loadCase(id).catch(() => null);
  if (!d || state.selected !== id) return; // inzwischen wurde eine andere Fahrt gewählt, oder das Laden schlug fehl
  applyDetail(d, true);
  if (d.updates?.unseen) markSeen(id).catch(() => {}); // neue Infos gelten als gesehen, der Punkt in der Liste geht weg
}

function pending(label) {
  const thread = $('thread');
  finishReveal();
  chatEl.classList.add('is-busy');
  thread.querySelectorAll('.msg').forEach((n) => n.classList.add('is-old'));
  thread.querySelectorAll('.msg.is-held').forEach((n) => n.classList.remove('is-held')); // die Mindesthöhe der letzten Live-Antwort gilt nur, solange sie die letzte ist
  say.text = '';
  say.born = [];
  thread.insertAdjacentHTML('beforeend', `${label ? `<div class="msg msg-user is-temp"><div class="bubble">${esc(label)}</div></div>` : ''}${agentMsg(TYPING, 'is-temp')}`);
  fx.fly(thread.querySelector('.msg-user.is-temp .bubble'));
  scrollDown();
  watchActivity(state.selected);
}

// Live-Protokoll ("Glaskasten"): Solange Orca arbeitet, etwa achtmal pro Sekunde nachfragen, was gerade passiert und was schon geschrieben ist.
// Der aktuelle Schritt steht deutlich neben den Punkten, die letzten drei erledigten klein mit Haken darüber.
let watching = 0;
function watchActivity(id) {
  const token = ++watching;
  const poll = async () => {
    if (token !== watching) return;
    try {
      const a = await loadActivity(id);
      if (token === watching && a.busy) {
        renderActivity(a.steps || []);
        renderSay(a.text || '', !!a.writing);
      }
    } catch {
      // Das Protokoll ist Beiwerk: ohne es bleiben die drei Punkte stehen.
    }
    if (token === watching) setTimeout(poll, 120); // dicht genug, dass der Text der Antwort fließt, während das Modell schreibt
  };
  setTimeout(poll, 120);
}

// Live-Text: Die Antwort wächst an ihrem endgültigen Platz, während das Modell schreibt. Was schon steht, bleibt ruhig,
// nur neue Wörter blenden ein (born merkt sich je Wort den Start, damit ein laufendes Einblenden beim nächsten Abruf weiterläuft).
// Das Protokoll rückt unter den Text und zeigt nur noch den laufenden Schritt, solange nicht geschrieben wird.
const say = { text: '', born: [] };
const openBold = (t) => { // ein noch offenes **Wort steht schon fett da, statt mit Sternchen zu flackern
  const s = t.replace(/\*+$/, '');
  return (s.match(/\*\*/g) || []).length % 2 ? `${s}**` : s;
};
function wordSpans(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode);
  const words = [];
  texts.forEach((t) => {
    const frag = document.createDocumentFragment();
    t.textContent.split(/(\s+)/).forEach((part) => {
      if (!part.trim()) return frag.append(part);
      const span = document.createElement('span');
      span.className = 'w';
      span.textContent = part;
      words.push(span);
      return frag.append(span);
    });
    t.replaceWith(frag);
  });
  return words;
}
function hold(node) { // die Nachricht wird nie niedriger als schon gezeigt: am Ende des Chats verschiebt sich sonst alles darüber
  const h = Math.max(Number(node.dataset.h) || 0, Math.ceil(node.getBoundingClientRect().height));
  node.dataset.h = h;
  node.style.setProperty('--h', `${h}px`);
  node.classList.add('is-held');
}
function renderSay(text, writing) {
  const node = $('thread').querySelector('.msg-agent.is-temp');
  const box = node?.querySelector('.say');
  if (!box) return;
  if (text !== say.text) {
    if (!text.startsWith(say.text)) say.born = []; // Rückfall oder neuer Anlauf: der Text beginnt neu
    const el = $('thread-scroll');
    const atEnd = el.scrollHeight - el.clientHeight - el.scrollTop < 40;
    hold(node);
    say.text = text;
    box.innerHTML = text ? rich(openBold(text)) : '';
    box.hidden = !text;
    const now = performance.now();
    let fresh = 0;
    wordSpans(box).forEach((span, i) => {
      if (say.born[i] == null) say.born[i] = now + fresh++ * 22;
      const age = now - say.born[i];
      if (age >= 260 || reducedMotion()) return;
      span.classList.add('is-new');
      span.style.animationDelay = `${Math.round(-age)}ms`;
    });
    node.classList.toggle('is-saying', !!text);
    hold(node);
    if (atEnd) scrollDown();
  }
  node.querySelector('.live').hidden = !!text && writing;
}

// Nachträglich geschriebener Text (Antwort auf einen Klick, proaktive Meldung): Die Nachricht steht schon mit Widgets und Chips da,
// die Buchung rechts ist längst umgestellt. Ihr Text wächst aus loadActivity().voices und landet am Ende fest in der Nachricht.
const inks = new Map(); // Nachricht-ID auf { text, born, since }
let inkTimer = 0;
function inkWords(box, mid, text, final = false) {
  const st = inks.get(mid) || { text: '', born: [] };
  inks.set(mid, st);
  if (text === st.text && !final) return;
  if (!text.startsWith(st.text)) st.born = [];
  st.text = text;
  const el = $('thread-scroll');
  const atEnd = el.scrollHeight - el.clientHeight - el.scrollTop < 40;
  const ink = box.querySelector('.msg-ink');
  ink.innerHTML = rich(final ? text : openBold(text));
  const now = performance.now();
  let fresh = 0;
  wordSpans(ink).forEach((span, i) => {
    if (st.born[i] == null) st.born[i] = now + fresh++ * 22;
    const age = now - st.born[i];
    if (age >= 260 || reducedMotion()) return;
    span.classList.add('is-new');
    span.style.animationDelay = `${Math.round(-age)}ms`;
  });
  if (final) { // fertig: der Platzhalter geht, die Höhe bleibt, damit unter dem Text nichts springt
    box.style.setProperty('--h', `${Math.ceil(box.getBoundingClientRect().height)}px`);
    box.classList.add('is-held');
    box.querySelector('.msg-ghost')?.remove();
    box.removeAttribute('data-writing');
    inks.delete(mid);
  }
  if (atEnd) scrollDown();
}
function watchWriting() {
  if (inkTimer || !$('thread').querySelector('[data-writing]')) return;
  const id = state.selected;
  const tick = async () => {
    const boxes = [...$('thread').querySelectorAll('[data-writing]')];
    if (!boxes.length || state.selected !== id) return stop();
    const a = await loadActivity(id).catch(() => null);
    if (state.selected !== id) return stop();
    const done = [];
    boxes.forEach((box) => {
      const mid = box.closest('.msg')?.dataset.mid;
      const st = inks.get(mid) || { text: '', born: [], since: Date.now() };
      inks.set(mid, st);
      const text = a?.voices?.[mid];
      if (a && text == null) done.push([box, mid]); // nicht mehr in Arbeit: der fertige Text steht in der Nachricht
      else if (Date.now() - st.since > 15000) inkWords(box, mid, box.querySelector('.msg-ghost')?.textContent || '', true); // Notanker: die Vorlage
      else if (text) inkWords(box, mid, text);
    });
    if (done.length) {
      const d = await loadCase(id).catch(() => null);
      if (d && state.selected === id) {
        done.forEach(([box, mid]) => {
          if (!box.isConnected) return;
          const m = d.messages.find((x) => x.id === mid);
          if (m?.writing) return;
          inkWords(box, mid, m?.text || box.querySelector('.msg-ghost')?.textContent || '', true);
          const mine = state.detail?.id === id && state.detail.messages.find((x) => x.id === mid);
          if (mine && m) Object.assign(mine, { text: m.text, writing: false, draft: '', by: m.by });
        });
      }
    }
    if (state.selected === id && $('thread').querySelector('[data-writing]')) inkTimer = setTimeout(tick, 120);
    else stop();
  };
  const stop = () => {
    inkTimer = 0;
    if (state.selected !== id) watchWriting(); // inzwischen ist eine andere Fahrt offen: dort weiterschauen, falls auch sie gerade geschrieben wird
  };
  inkTimer = setTimeout(tick, 100);
}

// Vorschlag wird gebaut: die Schritte des Servers (Station, Strecke, Angebote, Regeln) laufen mit, bis die Fahrt offen ist.
// Das Bauen dauert länger als eine Antwort, darum bleiben mehr erledigte Schritte stehen. Der Takt der Liste (tick) holt den fertigen Vorschlag.
let building = 0;
function watchBuild(id) {
  const token = ++building;
  const on = () => token === building && state.selected === id && state.detail?.status === 'preparing';
  let n = 0;
  const poll = async () => {
    if (!on()) return;
    const a = await loadActivity(id).catch(() => null);
    if (!on()) return;
    if (a?.steps?.length) renderActivity(a.steps, 6);
    if (++n % 2 === 0) tick(); // schneller als der Zwei-Sekunden-Takt merken, dass der Vorschlag steht
    setTimeout(poll, 350);
  };
  poll();
}

function renderActivity(steps, keep = 3) {
  const live = $('thread').querySelector('.msg-agent.is-temp .live');
  if (!live || !steps.length || Number(live.dataset.n) === steps.length) return;
  const el = $('thread-scroll');
  const atEnd = el.scrollHeight - el.clientHeight - el.scrollTop < 40;
  live.dataset.n = steps.length;
  live.querySelector('.live-done').innerHTML = steps.slice(0, -1).slice(-keep).map((s, i, shown) => `<li${i === shown.length - 1 ? ' class="is-new"' : ''}>${I.check(12, 3)}<span>${esc(s)}</span></li>`).join('');
  live.querySelector('.live-text').innerHTML = `<span class="live-step">${esc(steps[steps.length - 1])}</span>`;
  if (atEnd) scrollDown();
}

// Nach jeder Runde, auch nach einem Fehler: Wartezustand weg, Senden-Knopf und Markierungen stimmen wieder.
function settle() {
  watching += 1;
  chatEl.classList.remove('is-busy');
  syncSend();
  syncSelection();
}

let failed = null; // die letzte Aktion oder Nachricht, die nicht durchging: "Noch einmal" unter der Fehlermeldung schickt genau sie erneut
async function run(label, call) {
  if (state.busy || !canTalk()) return;
  state.busy = true;
  $('composer').querySelector('.send').disabled = true;
  pending(label);
  try {
    applyDetail(await call());
    failed = null;
    return true;
  } catch (err) {
    failed = { id: state.selected, label, call };
    $('thread').querySelectorAll('.is-temp').forEach((n) => n.remove());
    $('thread').insertAdjacentHTML('beforeend', agentMsg(`<div class="msg-text"><p>That did not work: ${esc(err.message)}. Please try again.</p></div><div class="chips"><button type="button" class="chip" data-again>Try again</button></div>`, 'is-temp'));
    scrollDown();
    return false; // der Aufrufer kann den Rückweg anbieten (die getippte Nachricht steht wieder im Feld)
  } finally {
    state.busy = false;
    settle();
  }
}

$('list').addEventListener('click', (ev) => {
  const b = ev.target.closest('button.case');
  if (b?.matches('[data-stack]')) openStack();
  else if (b) select(b.dataset.id);
});

$('thread').addEventListener('click', (ev) => {
  if (ev.target.closest('[data-retry]')) {
    retryCase(state.selected).then(() => select(state.selected));
    return;
  }
  if (ev.target.closest('[data-again]')) { // "Noch einmal" unter einer Fehlermeldung: dieselbe Aktion oder Nachricht geht erneut raus
    const f = failed;
    if (!f || f.id !== state.selected) return;
    if (f.label && input.value.trim() === f.label) { // die getippte Nachricht stand wieder im Feld: sie geht jetzt raus, das Feld wird frei
      input.value = '';
      grow();
      syncSend();
    }
    run(f.label, f.call);
    return;
  }
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const action = JSON.parse(el.dataset.act);
  const id = state.selected;
  fx.from(el); // Antwort-Chip: die eigene Blase kommt von dort
  if (action.type === 'checkout') run('', () => checkout(id));
  else run(el.dataset.label, () => sendAction(id, action, el.dataset.label, true)); // true: die Aktion wirkt sofort, den Antworttext schreibt das Modell danach
});

// Auf schmalen Schirmen ist die Buchung eine Leiste: Tipp auf das Auto klappt die Details auf, Tipp daneben oder Escape schließt sie.
function peekBooking(open) {
  const el = $('booking');
  el.classList.toggle('is-open', open);
  el.querySelector('[data-peek]')?.setAttribute('aria-expanded', open);
}

$('booking').addEventListener('click', (ev) => {
  const el = $('booking');
  if (ev.target === el) return peekBooking(false);
  if (ev.target.closest('[data-peek]')) return peekBooking(!el.classList.contains('is-open'));
  const ask = ev.target.closest('[data-ask]');
  if (ask) {
    peekBooking(false);
    // Die Antwortknöpfe zur Frage hängen an der letzten Nachricht, oft unter einer Karte außerhalb des Bilds: dorthin rollen und sie kurz betonen.
    // Eine Annahme, deren Knöpfe gerade nicht im Chat stehen, stellt Orca auf den Klick hin als Frage (Aktion ask): von selbst fragt Orca sie nur einmal je Fahrt.
    const chips = $('thread').querySelector('.msg:last-child .chips');
    const mine = chips && [...chips.querySelectorAll('[data-act]')].some((c) => JSON.parse(c.dataset.act).key === ask.dataset.ask);
    if (chips && (mine || !ask.matches('.is-soft'))) {
      chips.scrollIntoView({ block: 'center', behavior: reducedMotion() ? 'instant' : 'smooth' });
      fx.once(chips, 'is-nudge', 900);
    } else if (ask.matches('.is-soft')) {
      const id = state.selected;
      run('', () => sendAction(id, { type: 'ask', key: ask.dataset.ask }, ''));
      return;
    }
    $('message').focus({ preventScroll: true });
    return;
  }
  const cta = ev.target.closest('#cta');
  if (!cta || cta.disabled || state.busy) return;
  // Sofortige Rückmeldung: der Knopf zeigt, dass gebucht wird, bis die Antwort da ist. Bei einem Fehler kommt er zurück.
  cta.classList.add('is-busy');
  cta.setAttribute('aria-busy', 'true');
  cta.innerHTML = `${SPIN}<span>Booking</span>`;
  run('', () => checkout(state.selected)).finally(() => {
    if ($('cta')?.classList.contains('is-busy')) renderBooking(true);
  });
});
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape' && $('booking').classList.contains('is-open')) peekBooking(false);
});

// ---------- Eingabe und Bedienung im Chat ----------

const input = $('message');
const sendBtn = $('composer').querySelector('.send');
const PLACEHOLDER = input.placeholder;
$('composer').insertAdjacentHTML('afterbegin', `<div class="suggest" id="suggest" role="group" aria-label="Suggestions" hidden></div><button type="button" class="to-end" id="to-end" tabindex="-1" aria-label="Jump to end of chat">${chevron.down}</button>`);
$('chat-empty').insertAdjacentHTML('afterbegin', AVATAR);

function grow() {
  input.style.height = 'auto';
  input.style.height = `${Math.min(input.scrollHeight + 2, 168)}px`;
}
// Senden nur mit Text und nur, wenn Orca nicht gerade arbeitet.
function syncSend() {
  sendBtn.disabled = state.busy || input.disabled || !input.value.trim();
}
syncSend();
input.addEventListener('input', () => {
  grow();
  syncSend();
});
input.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault();
    $('composer').requestSubmit();
  }
});
$('composer').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const text = input.value.trim();
  if (!text || state.busy || !canTalk()) return;
  input.value = '';
  grow();
  const id = state.selected;
  run(text, () => sendMessage(id, text)).then((ok) => {
    if (ok !== false || input.value || state.selected !== id) return;
    input.value = text; // nicht angekommen: die Nachricht steht wieder im Feld, Enter schickt sie noch einmal
    grow();
    syncSend();
  });
});
$('suggest').addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const id = state.selected;
  run(el.dataset.label, () => sendAction(id, JSON.parse(el.dataset.act), el.dataset.label, true));
});

// Der Abstand über der ersten Nachricht folgt der echten Höhe des Kopfes.
new ResizeObserver(() => {
  const h = $('chat-head').offsetHeight;
  if (!h) return;
  const el = $('thread-scroll');
  const before = el.scrollHeight;
  const atEnd = before - el.clientHeight - el.scrollTop < 8;
  chatEl.style.setProperty('--chat-head-h', `${h}px`);
  // Der Verlauf wächst oben mit dem Kopf: Position halten, damit nichts unter den Kopf rutscht.
  el.scrollTo({ top: atEnd ? el.scrollHeight : el.scrollTop + el.scrollHeight - before, behavior: 'instant' });
}).observe($('chat-head'));

// Knopf "zum Ende": nur, wenn man selbst im Verlauf nach oben gescrollt hat (mindestens 120px über die tiefste Stelle) und das Ende nicht schon im Bild ist.
// Rollt die App selbst (scrollDown: Fahrt geöffnet, neue Antwort), bleibt er aus. Einmal sichtbar, bleibt er, bis man wieder unten ist.
$('thread-scroll').addEventListener('scroll', (ev) => {
  const el = ev.currentTarget;
  const btn = $('to-end');
  reach.low = performance.now() < reach.rolling ? el.scrollTop : Math.max(reach.low, el.scrollTop);
  btn.classList.toggle('is-on', el.scrollHeight - el.clientHeight - el.scrollTop > 160 && el.scrollTop < reach.low - (btn.classList.contains('is-on') ? 8 : 120));
}, { passive: true });
['wheel', 'touchmove', 'keydown'].forEach((type) => $('thread-scroll').addEventListener(type, () => { reach.rolling = 0; }, { passive: true })); // eigene Eingabe: ab jetzt zählt, wohin man selbst scrollt
addEventListener('resize', () => {
  if (state.detail) syncPlaceholder(state.detail);
  fitStageName();
});
$('to-end').addEventListener('click', () => scrollDown());

// Jede Eingabe im Chat beendet eine laufende Einblendung sofort.
chatEl.addEventListener('pointerdown', finishReveal, true);
chatEl.addEventListener('keydown', finishReveal, true);

// Karussell: Pfeilknöpfe blättern, die Auswahl springt beim Klick sofort um (die Antwort vom Server bestätigt sie).
$('thread').addEventListener('click', (ev) => {
  const nav = ev.target.closest('[data-scroll]');
  if (nav) {
    const row = nav.closest('.w-offers').querySelector('.offer-row');
    row.scrollBy({ left: Number(nav.dataset.scroll) * Math.max(252, row.clientWidth - 120), behavior: reducedMotion() ? 'instant' : 'smooth' });
    return;
  }
  const more = ev.target.closest('[data-more]');
  if (more) {
    more.previousElementSibling.classList.remove('is-short');
    more.previousElementSibling.querySelector('.row:nth-child(6)')?.focus();
    more.remove();
    return;
  }
  const pick = ev.target.closest('.offer, .row');
  if (!pick || state.busy || !canTalk()) return;
  if (pick.matches('.is-switch')) pick.setAttribute('aria-checked', pick.getAttribute('aria-checked') !== 'true');
  else [...pick.parentElement.children].forEach((n) => n.matches('.offer, .row') && n.setAttribute('aria-pressed', n === pick));
  if (pick.matches('.offer')) pick.querySelector('.offer-delta').innerHTML = PICKED;
}, true);
$('thread').addEventListener('scroll', (ev) => {
  if (ev.target.classList?.contains('offer-row')) carouselState(ev.target);
}, true);
addEventListener('resize', () => $('thread').querySelectorAll('.w-offers.is-current .offer-row').forEach(carouselState));

// Pfeiltasten wandern durch Autos und Listenzeilen, Pos1 und Ende springen an den Rand.
$('thread').addEventListener('keydown', (ev) => {
  const el = ev.target.closest?.('.offer, .row');
  if (!el) return;
  const items = [...el.parentElement.children].filter((n) => n.matches('.offer, .row') && n.offsetParent);
  const car = el.matches('.offer');
  const step = { [car ? 'ArrowRight' : 'ArrowDown']: 1, [car ? 'ArrowLeft' : 'ArrowUp']: -1 }[ev.key];
  const next = step ? items[items.indexOf(el) + step] : ev.key === 'Home' ? items[0] : ev.key === 'End' ? items[items.length - 1] : null;
  if (!next) return;
  ev.preventDefault();
  next.focus();
});

// Kaputtes Fahrzeugbild: nie ein Bildsymbol zeigen, die Bühne bekommt stattdessen ein Auto-Icon.
$('thread').addEventListener('error', (ev) => {
  const stage = ev.target.tagName === 'IMG' && ev.target.closest('.offer-stage, .policy-car');
  if (!stage) return;
  stage.classList.add('is-noimg');
  stage.closest('.policy-alt')?.classList.add('is-noimg');
  stage.innerHTML = I.car(stage.matches('.policy-car') ? 28 : 44);
}, true);

// ---------- Freigaben (Chef) ----------

const known = new Map(); // Freigaben, die schon zu sehen waren (id und Status): nur Neues bewegt sich
const knownAdj = new Map(); // je Fahrt: wie viele Änderungen im Spielraum schon zu sehen waren

// Spielraum: Änderungen nach der Freigabe, die unter der Grenze blieben (d.adjustments, Grenze d.tolerance in Euro).
// Reine Auskunft für den Chef, ohne Knopf. Die letzten newAdj Zeilen sind eben erst dazugekommen und fallen kurz auf.
function adjustLines(d, newAdj = 0) {
  const list = d.adjustments || [];
  const first = esc(d.employee.name.split(' ')[0]);
  const room = d.tolerance != null ? `within the ${esc(eurFlat(d.tolerance))} tolerance` : 'within tolerance';
  return list.map((x, i) => {
    const v = Number(x.delta) || 0;
    const cost = Math.abs(v) < 0.005 ? 'no extra cost' : `${v > 0 ? 'plus' : 'minus'} ${eur.format(Math.abs(v))}`;
    const isNew = i >= list.length - newAdj;
    return `<p class="approval-adj${isNew ? ' is-new' : ''}">${isNew ? '<i class="adj-live" aria-hidden="true"></i><span class="sr-only">New: </span>' : I.clock(16)}<span><b>${first} changed on the way:</b> ${esc(x.text)}, <span class="num">${cost}</span>, ${room}. <small>No approval needed.</small></span></p>`;
  }).join('');
}

// ---------- Gegenvorschlag (Chef) ----------
// Statt nur Ja oder Nein: ein Tipp gibt das Auto im Budget frei, das die erkennbaren Anforderungen der Fahrt erfüllt (approval.counter).
// Freigeben bleibt die verbindliche Aktion in Orange, der Gegenvorschlag ist die zweite Wahl und steht als Linie darunter.
// Ohne passenden Vorschlag vom Server gibt es keinen Knopf.
const approvalNote = new Map(); // je Fahrt: Meldung, wenn eine Entscheidung nicht durchging

// Unterschiede zum gewünschten Auto in einer Zeile: Sitze, Koffer, Antrieb, Getriebe.
function counterDiff(from, to) {
  const count = (a, b, word) => (b == null ? '' : a == null || a === b ? `${b} ${word}` : `${b} instead of ${a} ${word}`);
  const drive = (x) => (x.electric ? 'Electric' : 'Combustion');
  const gear = (x) => (x.automatic ? 'Automatic' : 'Manual');
  const word = (a, b) => (a === b ? b : `${b} instead of ${a}`);
  return [count(from.passengers, to.passengers, 'seats'), count(from.bags, to.bags, 'bags'), word(drive(from), drive(to)), word(gear(from), gear(to))].filter(Boolean).join(' · ');
}

function counterButton(o, k) {
  if (!k?.offer) return '';
  return `<button type="button" class="btn btn-line approval-go approval-counter" data-decide="counter">
          <span class="counter-main"><span class="counter-title">Approve ${esc(k.offer.title)} instead</span><span class="counter-diff">${esc(counterDiff(o, k.offer))}</span></span>
          <span class="counter-price"><b class="num">${eur.format(k.price_total)}</b><small class="num">${eur.format(k.saving)} less</small></span>
        </button>`;
}

// Was "passend" heißt: die Anforderungen, die Orca aus Fahrt, Vorlieben und Begründung erkannt hat.
function counterNeeds(k) {
  const n = k?.needs;
  const parts = n ? [n.seats && `at least ${n.seats} seats`, n.bags && `${n.bags} ${n.bags === 1 ? 'bag' : 'bags'}`, n.automatic && 'automatic'].filter(Boolean) : [];
  return parts.length ? ` Needs: ${esc(parts.join(', '))}.` : '';
}
// Woher die Anforderungen stammen (Antworten zur Fahrt, gemerkte Vorlieben, Begründung): steht als Hinweis beim Überfahren, damit die Karte kurz bleibt.
const counterFrom = (k) => (k?.needs?.from?.length ? ` title="Detected from: ${esc(k.needs.from.join(', '))}"` : '');

// Entschieden per Gegenvorschlag: was statt des Wunsches freigegeben wurde.
const counteredLine = (k) => (k ? `<p class="approval-adj">${I.car(16)}<span><b>Your counter-offer:</b> ${esc(k.to)} instead of ${esc(k.from)}, <span class="num">${eur.format(k.saving)}</span> less than requested.</span></p>` : '');

// Zeitraum der Buchung in einer Zeile. Abholung und Rückgabe am selben Tag: das Datum nur einmal, dazu die Uhrzeiten.
const spanText = (b) => (String(b.pickup).slice(0, 10) === String(b.return).slice(0, 10)
  ? `${fmtShort.format(date(b.pickup))}, ${fmtTime.format(date(b.pickup))} to ${fmtTime.format(date(b.return))}`
  : `${fmtShort.format(date(b.pickup))} to ${fmtShort.format(date(b.return))}`);

// Eine Anfrage. Lesereihenfolge: wofür und wer, der Preis als führende Zahl, Regelstatus, Begründung, Fakten, dann die Entscheidung.
// limit: Tagesbudget aus den Firmenregeln, was: 'new' (eben eingetroffen) oder 'fresh' (eben entschieden).
function approvalCard(d, limit, was = '', newAdj = 0) {
  const b = d.booking;
  const o = b.offer;
  const a = d.approval;
  const open = d.status === 'pending';
  const first = esc(d.employee.name.split(' ')[0]);
  const days = `${b.days} ${b.days === 1 ? 'day' : 'days'}`;
  const src = o.image_large || o.image;
  const parts = open ? priceParts(b) : '';
  const stage = `<div class="stage approval-stage${src ? '' : ' is-noimg'}"><div class="stage-head"><div class="stage-name">${esc(o.title)}</div><div class="stage-sub">${esc(subtitle(o))}</div></div><div class="stage-carbox">${GHOST}<div class="stage-cars">${src ? `<img class="stage-car" src="${esc(src)}" alt="${esc(o.title)}">` : ''}</div></div><div class="stage-foot"><div class="stage-specs">${specsHtml(o)}</div></div></div>`;
  const top = `<div class="approval-top">
      <div><h2 class="approval-title">${esc(d.event.title)}</h2><p class="approval-who"><b>${esc(d.employee.name)}</b> · ${esc(spanText(b))} · ${days}</p></div>
      <div class="approval-price"><span class="approval-total">${eur.format(b.price_total)}</span>${open ? `<span class="approval-day">${eur.format(b.price_day)} per day${limit ? `, limit €${esc(limit)}` : ''}</span>` : ''}${parts ? `<span class="approval-day">${esc(parts)}</span>` : ''}</div>
    </div>`;
  if (!open) {
    const result = a.decision === 'approved'
      ? `<div class="approval-result">${I.check(18)}<span>${a.by === 'orca' ? 'Booked by Orca under your booking mandate' : 'Approved'} · Reservation ${esc(a.reservation)}</span></div>`
      : `<div class="approval-result is-no">${I.x(18)}<span>Declined${a.comment ? `: ${esc(a.comment)}` : ''}</span></div>`;
    return `<article class="approval is-done${was === 'fresh' ? ' is-fresh' : ''}" data-id="${esc(d.id)}">${stage}<div class="approval-main">${top}${result}${a.decision === 'approved' ? `${counteredLine(a.countered)}${adjustLines(d, newAdj)}` : ruleAsk(d)}</div></article>`;
  }
  return `<article class="approval${was === 'new' ? ' is-new' : ''}" data-id="${esc(d.id)}">
    ${stage}
    <div class="approval-main">
      ${top}
      ${checkHtml(b, b.check.notes.join('. ') || b.check.reason)}
      ${a.alternative ? `<p class="approval-note"${counterFrom(a.counter)}><b>${eur.format(a.alternative.extra)} extra</b> compared to the cheapest matching car within budget (${esc(a.alternative.title)}, ${eur.format(a.alternative.price_total)}).${counterNeeds(a.counter)}</p>` : ''}
      ${d.note ? `<p class="approval-note"><b>${first}'s reason:</b> ${esc(d.note)}</p>` : ''}
      ${factsHtml(b)}
      <div class="approval-actions">
        <button type="button" class="btn btn-primary approval-go" data-decide="approve">${I.check(18, 3)}<span>Approve</span></button>
        <button type="button" class="btn btn-line approval-go" data-decline>Decline</button>
        ${counterButton(o, a.counter)}
        <div class="approval-decline">
          <input type="text" placeholder="Reason for ${first}, if you like" aria-label="Reason for declining">
          <button type="button" class="btn btn-dark" data-decide="decline"><span>Send decline</span></button>
          <button type="button" class="btn btn-text" data-decline-back>Back</button>
        </div>
      </div>
      ${approvalNote.has(d.id) ? `<p class="approval-error" role="alert">${I.alert(16)}<span>${esc(approvalNote.get(d.id))}</span></p>` : ''}
    </div>
  </article>`;
}

function renderApprovals(data) {
  const max = data.guidelines.max_price_per_day;
  // Das Limit gehört zum Schlüssel: es steht auf jeder offenen Karte und ändert sich bei den Firmenregeln, ohne dass sich eine Anfrage ändert
  const key = `${max ?? ''}#${data.approvals.map((d) => `${d.id}:${d.status}:${d.seq}:${(d.adjustments || []).length}`).join('|')}`;
  protectTick();
  mandateTick();
  state.approvalsData = data; // für Antworten an einer Karte ("Künftig gelten lassen?"), die keinen Abruf brauchen
  paintStanding(); // Deine Vorgaben: das Budget kommt mit den Freigaben, Schutz und Vollmacht aus ihrem eigenen Takt
  if (key === state.approvalsKey) return;
  state.approvalsKey = key;
  const open = data.approvals.filter((d) => d.status === 'pending');
  const done = data.approvals.filter((d) => d.status !== 'pending');
  fx.say($('approvals-lede'), open.length ? `${open.length === 1 ? '1 booking is' : `${open.length} bookings are`} waiting for you.` : 'Nothing is waiting for you right now.');
  const first = !known.size;
  const was = (d) => (!known.has(d.id) ? (first ? '' : 'new') : known.get(d.id) !== d.status ? 'fresh' : '');
  const grew = (d) => (knownAdj.has(d.id) ? Math.max(0, (d.adjustments || []).length - knownAdj.get(d.id)) : 0);
  const card = (d) => approvalCard(d, max, was(d), grew(d));
  // Bewegung: eine entschiedene Karte gleitet von ihrem alten Platz unter "Entschieden", die übrigen rücken nach
  // Die Liste ist eine Arbeitsliste: erst, was auf eine Entscheidung wartet, dann "Entschieden". Stehende Vorgaben (Schutz, Vollmacht, Budget)
  // liegen bei den Firmenregeln, hier steht nur ihr Stand in der Zeile "Deine Vorgaben".
  const moved = fx.places($('approval-list'), '.approval, .approvals-sub');
  $('approval-list').innerHTML = (open.length || done.length)
    ? `${open.map(card).join('')}${done.length ? `<h2 class="approvals-sub">Decided</h2>${done.map(card).join('')}` : ''}`
    : `<div class="approvals-empty"><span class="approvals-empty-ico">${I.car(20)}</span><p>When someone on the team books, the request shows up here. You approve, decline or suggest a car within budget.</p></div>`;
  fx.glide($('approval-list'), '.approval, .approvals-sub', moved);
  refreshProtect(); // eine Entscheidung ändert, wie viele anstehende Fahrten ohne Schutz sind
  data.approvals.forEach((d) => {
    known.set(d.id, d.status);
    knownAdj.set(d.id, (d.adjustments || []).length);
  });
  fx.badge(open.length);
}

// Freigeben ist ein Klick. Ablehnen öffnet erst das Kommentarfeld, gesendet wird im zweiten Schritt.
$('approval-list').addEventListener('click', async (ev) => {
  const card = ev.target.closest('.approval');
  if (!card) return;
  if (ev.target.closest('[data-decline]')) {
    card.classList.add('is-declining');
    card.querySelector('.approval-decline input').focus();
    return;
  }
  if (ev.target.closest('[data-decline-back]')) {
    card.classList.remove('is-declining');
    card.querySelector('[data-decline]').focus();
    return;
  }
  const btn = ev.target.closest('[data-decide]');
  if (!btn || btn.disabled) return;
  card.querySelectorAll('button, input').forEach((n) => { n.disabled = true; });
  btn.classList.add('is-busy');
  btn.innerHTML = `${SPIN}<span>${btn.dataset.decide === 'approve' ? 'Approving' : btn.dataset.decide === 'counter' ? 'Approving counter-offer' : 'Declining'}</span>`;
  try {
    await decide(card.dataset.id, btn.dataset.decide, card.querySelector('input')?.value.trim());
    approvalNote.delete(card.dataset.id);
  } catch (err) {
    console.error(err);
    approvalNote.set(card.dataset.id, `That did not work: ${err.message}`);
  }
  state.approvalsKey = '';
  renderApprovals(await loadApprovals());
});
$('approval-list').addEventListener('keydown', (ev) => {
  const card = ev.target.closest('.approval.is-declining');
  if (!card || !ev.target.matches('input')) return;
  if (ev.key === 'Enter') card.querySelector('[data-decide="decline"]').click();
  if (ev.key === 'Escape') card.querySelector('[data-decline-back]').click();
});

// ---------- Einmal sagen reicht (Chef) ----------
// Ein Ablehnungsgrund wird auf Wunsch zur Regel: unter der abgelehnten Karte steht die Frage, für wen der Satz künftig gilt.
// "Für alle" und "Nur für <Vorname>" legen die Regel über das Regel-API an, der Server prüft offene Fahrten danach neu.
// Was daraus wurde, steht danach an der Karte, auch wenn der Satz keine prüfbare Regel ergibt.
// Die Antwort gehört zu genau dieser Ablehnung (Fahrt und Zeitpunkt) und bleibt im Browser gemerkt, damit die Frage nicht wiederkommt.
import { ruleFromComment } from './api.js';
const ruleAnswers = new Map();
const RULE_STORE = 'orca-rule-answers';
try {
  Object.entries(JSON.parse(localStorage.getItem(RULE_STORE) || '{}')).forEach(([k, v]) => ruleAnswers.set(k, v));
} catch {
  // ohne Speicher im Browser gilt die Antwort nur bis zum Neuladen
}
const ruleKey = (d) => `${d.id}:${d.approval.decided_at}`;

function ruleAsk(d) {
  const a = d.approval;
  if (a.decision !== 'declined' || !a.comment) return '';
  const first = esc(d.employee.name.split(' ')[0]);
  const r = ruleAnswers.get(ruleKey(d));
  if (!r) {
    return `<div class="rule-ask" role="group" aria-label="Turn decline reason into a rule"><span class="rule-ask-q">Turn “${esc(a.comment)}” into a rule?</span>
      <button type="button" class="chip" data-rule-scope="company">For everyone</button>
      <button type="button" class="chip" data-rule-scope="${esc(d.employee.id)}">Only for ${first}</button>
      <button type="button" class="chip" data-rule-scope="once">Just this once</button></div>`;
  }
  if (r.state === 'busy') return `<p class="rule-told" role="status">${SPIN}<span>Creating rule</span></p>`;
  if (r.state === 'once') return '<p class="rule-told is-quiet"><span>Applies to this booking only.</span></p>';
  const who = r.scope === 'company' ? 'for everyone' : `only for ${first}`;
  const link = '<button type="button" class="rule-told-link" data-open-rules>View company rules</button>';
  if (r.state === 'rule') return `<p class="rule-told is-ok" role="status">${I.check(16)}<span><b>Rule created ${who}:</b> ${esc(r.texts.join(', '))}. Open trips have been rechecked. ${link}</span></p>`;
  if (r.state === 'exists') return `<p class="rule-told" role="status">${I.check(16)}<span><b>This already applies ${who}.</b> No new rule was created. ${link}</span></p>`;
  if (r.state === 'note') return `<p class="rule-told" role="status">${I.alert(16)}<span><b>I cannot turn this into a checkable rule yet.</b> The sentence is saved ${who} as a note for Orca, but it is not checked automatically. ${link}</span></p>`;
  if (r.state === 'none') return `<p class="rule-told" role="status">${I.alert(16)}<span><b>I cannot turn this into a checkable rule yet.</b> Nothing was created. Right now I can check a daily budget, electric cars and vehicle groups. ${link}</span></p>`;
  return `<p class="rule-told" role="alert">${I.alert(16)}<span><b>That did not work:</b> ${esc(r.error || '')} <button type="button" class="rule-told-link" data-rule-retry>Ask again</button></span></p>`;
}

$('approval-list').addEventListener('click', async (ev) => {
  const card = ev.target.closest('.approval');
  if (!card) return;
  if (ev.target.closest('[data-open-rules]')) {
    state.person = 'company';
    showSettings('rules', { push: true });
    return;
  }
  const data = state.approvalsData?.approvals.find((x) => x.id === card.dataset.id);
  const pick = ev.target.closest('[data-rule-scope]');
  const retry = ev.target.closest('[data-rule-retry]');
  if (!data || (!pick && !retry)) return;
  const key = ruleKey(data);
  const redraw = () => {
    state.approvalsKey = '';
    renderApprovals(state.approvalsData);
  };
  const keep = () => {
    try {
      localStorage.setItem(RULE_STORE, JSON.stringify(Object.fromEntries([...ruleAnswers].filter(([, v]) => v.state !== 'busy' && v.state !== 'error'))));
    } catch {
      // siehe oben
    }
  };
  if (retry) {
    ruleAnswers.delete(key);
    redraw();
    return;
  }
  const scope = pick.dataset.ruleScope;
  if (scope === 'once') {
    ruleAnswers.set(key, { state: 'once' });
    keep();
    redraw();
    return;
  }
  ruleAnswers.set(key, { state: 'busy', scope });
  redraw();
  try {
    ruleAnswers.set(key, { ...(await ruleFromComment(scope, data.approval.comment)), scope });
    keep();
  } catch (err) {
    ruleAnswers.set(key, { state: 'error', scope, error: err.message });
  }
  state.approvalsKey = '';
  renderApprovals(await loadApprovals()); // das Limit im Kopf und die Karten zeigen den neuen Stand
});

// ---------- Firmenregeln (Chef) ----------

const KIND_ICON = { max_price_per_day: () => I.tag(16), electric: () => I.bolt(16), exclude_group: () => I.car(16), note: () => I.alert(16) };
const SOURCE = { pdf: 'From PDF', text: 'From sentence', manual: 'Manual', start: 'Default' };
const QUICK = [
  ['electric', 'forbid', 'No electric cars'], ['electric', 'only', 'Electric only'], ['electric', 'allow', 'Electric allowed'],
  ['exclude_group', 'SUV', 'No SUVs'], ['exclude_group', 'CONVERTIBLE', 'No convertibles'], ['exclude_group', 'COUPE', 'No coupes'], ['exclude_group', 'VAN', 'No vans'],
];
const RULE_PDF = svg('<path d="M7 3.500h7l4 4V20.500H7Z"/><path d="M14 3.500v4h4M10 12.500h5M10 16h5"/>', 16);
// Kopf eines Abschnitts in den Einstellungen: Bereichstitel links, der Stand rechts. Regeln, Schutz-Standard und Vollmacht tragen denselben Kopf,
// darunter liegt je genau eine Karte. Der Titel ist Sprungziel (tabindex -1), damit der Fokus nach einem Sprung dort sitzen kann.
const secHead = (id, title, meta = '', metaId = '') => `<div class="sec-head"><h3 id="${id}" tabindex="-1">${title}</h3><span class="sec-meta num"${metaId ? ` id="${metaId}"` : ''}>${meta}</span></div>`;

function renderPeople() {
  const d = state.rules;
  $('people').innerHTML = d.people.map((p) => `<button type="button" class="person" data-person="${esc(p.id)}" aria-current="${p.id === state.person}">
      <span class="person-ico">${p.id === 'company' ? I.tag(16) : esc(p.name.split(' ').map((w) => w[0]).join(''))}</span>
      <span><span class="row-title">${esc(p.name)}</span><br><span class="row-sub">${esc(p.role)}</span></span>
      ${p.count ? `<span class="person-count num">${p.count} ${p.id === 'company' ? '' : 'own '}${p.count === 1 ? 'rule' : 'rules'}</span>` : ''}
    </button>`).join('');
}

function renderRulesMain() {
  const d = state.rules;
  const p = d.people.find((x) => x.id === state.person);
  const own = d.rules.filter((r) => r.scope === state.person);
  const isCompany = state.person === 'company';
  const boss = state.role === 'markus'; // nur der Chef ändert Regeln, die Reisende sieht sie nur
  const budget = own.find((r) => r.kind === 'max_price_per_day');
  const base = d.rules.find((r) => r.scope === 'company' && r.kind === 'max_price_per_day'); // ohne eigenes Budget gilt das der Firma
  const rows = boss ? own.filter((r) => r.kind !== 'max_price_per_day') : own; // beim Chef steht das Budget nur am Regler darunter
  const list = rows.length
    ? `<ul class="rule-rows">${rows.map((r) => `<li class="rule-row${state.fresh.has(r.id) ? ' is-changed' : ''}"><span class="row-ico">${KIND_ICON[r.kind]()}</span><span><span class="rule-text">${esc(r.text)}</span>${r.kind === 'note' ? '<br><span class="row-sub">Note for Orca, not checked automatically</span>' : ''}</span><span class="rule-source">${esc(SOURCE[r.source] || '')}</span>${boss ? `<button type="button" class="rule-del" data-del="${esc(r.id)}" aria-label="Remove rule: ${esc(r.text)}">${I.x(14)}</button>` : ''}</li>`).join('')}</ul>`
    : own.length ? '' : `<p class="rules-empty">${isCompany ? 'No company rules yet. Upload your travel policy or add the first rule.' : `Only the company rules apply to ${esc(p.name.split(' ')[0])}. Set here what is different for ${esc(p.name.split(' ')[0])}.`}</p>`;
  const eff = isCompany ? '' : `<section class="rules-sec" aria-labelledby="h-effective">${secHead('h-effective', 'What applies overall')}<div class="widget rules-card"><ul class="rule-list">${d.effective[state.person].map((l) => `<li>${I.check(16)}<span>${esc(l)}</span></li>`).join('')}</ul><p class="w-note">Company rules plus personal rules. Personal rules take priority.</p></div></section>`;
  // Reihenfolge für die ganze Firma: Regeln (Liste und Hinzufügen in einer Karte), Schutz-Standard, Vollmacht. Für eine Person: ihre Regeln, dann was insgesamt gilt.
  // Jeder Abschnitt hat denselben Kopf (secHead) über genau einer Karte, die Fußnote steht immer als letzte Zeile der Karte.
  $('rules-main').innerHTML = `
    <header class="rules-head"><h2>${esc(p.name)}<span class="row-sub"> · ${esc(isCompany ? d.company : p.role)}</span></h2></header>
    <section class="rules-sec" id="rules-list" aria-labelledby="h-rules-list">
      ${secHead('h-rules-list', isCompany ? 'Rules' : 'Personal rules', own.length ? `${own.length} active` : '')}
      <div class="widget rules-card">
        ${list}
        ${boss ? `        <div class="w-body add-rule">
          <form class="budget-form" id="budget-form">
            <span class="budget-top"><label for="budget">Budget per day</label><output class="budget-val num" id="budget-val" for="budget">${budget ? esc(money(budget.value)) : base && !isCompany ? `${esc(money(base.value))} <small>company</small>` : 'No limit'}</output></span>
            <input id="budget" type="range" min="20" max="${Math.max(300, budget?.value || 0)}" step="5" value="${esc((budget || base)?.value ?? 90)}" aria-describedby="limit-mirror">
            ${LIMIT_MIRROR}
            <p class="limit-foot" id="limit-foot"></p>
          </form>
          <div class="quick-rules" role="group" aria-labelledby="quick-label"><span class="add-label" id="quick-label">Common rules</span>
            <div class="chips">${QUICK.map(([k, v, label]) => `<button type="button" class="chip" data-quick="${k}|${v}">${label}</button>`).join('')}</div></div>
          <form class="rule-text-form" id="rule-text-form">
            <label for="rule-text">In your own words</label>
            <textarea id="rule-text" rows="2" placeholder="For example: At most €70 per day, no SUVs, station wagons only for trade fairs"></textarea>
            <button type="submit" class="btn btn-line">Add</button>
          </form>
        </div>
        <label class="drop" id="drop" for="pdf">
          <span class="row-ico">${RULE_PDF}</span>
          <span><b>Upload travel policy as PDF</b><br><span class="row-sub">Orca picks up the rental car rules from it. Drag the file here or click.</span></span>
          <input id="pdf" type="file" accept="application/pdf,.pdf" class="sr-only">
        </label>
` : `<p class="w-note">Set by ${esc(d.approver)}. Only ${esc(d.approver.split(' ')[0])} can change these rules.</p>`}
        <p class="rule-feedback" id="rule-feedback" role="status">${esc(state.ruleNote)}</p>
      </div>
    </section>
    ${eff}
    ${isCompany && boss ? `${PROTECT_SLOT}${MANDATE_SLOT}` : ''}`;
  // Bewegung: mehrere neue Regeln (etwa aus dem PDF) erscheinen nacheinander statt alle auf einmal
  $('rules-main').querySelectorAll('.rule-row.is-changed').forEach((n, i) => n.style.setProperty('--k', Math.min(i, 8)));
  renderProtect(); // Schutz-Standard und Vollmacht: sofort aus dem letzten Stand, die Zahlen kommen frisch nach (geänderte Regeln ändern, was ohne Chef läuft)
  renderMandate();
  if (isCompany && boss) {
    refreshProtect();
    refreshMandate();
  }
  if (boss) askLimit(budget ? $('budget').value : '', 0); // Limit-Spiegel: für das gesetzte Budget, sonst für das heutige Firmenlimit
}

function renderRules() {
  if (!state.rules) return;
  $('rules-lede').textContent = `Orca checks every booking against these rules. Exceptions go to ${state.rules.approver} for approval.`;
  renderPeople();
  renderRulesMain();
}

async function ruleAction(call, describe) {
  const fb = $('rule-feedback');
  if (fb) fb.textContent = 'Saving…';
  try {
    const before = new Set(state.rules.rules.map((r) => r.id));
    const res = await call();
    state.rules = res;
    state.fresh = new Set(res.rules.filter((r) => !before.has(r.id)).map((r) => r.id));
    state.ruleNote = describe(res);
  } catch (err) {
    state.ruleNote = `That did not work: ${err.message}`;
  }
  renderRules();
}

const addedText = (res, from) => {
  const n = res.added?.length || 0;
  if (!n) return `I found no new rental car rule in ${from}.`;
  return `${n === 1 ? '1 rule' : `${n} rules`} added from ${from}${res.how === 'llm' ? ', recognized by Orca' : ''}. Open trips are rechecked right away.`;
};

$('people').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-person]');
  if (!b) return;
  state.person = b.dataset.person;
  state.fresh = new Set();
  state.ruleNote = '';
  renderRules();
});

$('rules-main').addEventListener('click', (ev) => {
  const del = ev.target.closest('[data-del]');
  if (del) return ruleAction(() => deleteRule(del.dataset.del), () => 'Rule removed.');
  const q = ev.target.closest('[data-quick]');
  if (q) {
    const [kind, value] = q.dataset.quick.split('|');
    ruleAction(() => addRule(state.person, kind, value), () => `${q.textContent} now applies.`);
  }
});

$('rules-main').addEventListener('submit', (ev) => {
  ev.preventDefault();
  if (ev.target.id === 'rule-text-form') {
    const t = $('rule-text').value.trim();
    if (t) ruleAction(() => addRuleText(state.person, t), (res) => addedText(res, 'your sentence'));
  }
});

function uploadPdf(file) {
  if (!file) return;
  ruleAction(() => uploadRulesPdf(state.person, file), (res) => addedText(res, file.name));
}
$('rules-main').addEventListener('change', (ev) => {
  if (ev.target.id === 'pdf') uploadPdf(ev.target.files[0]);
});
$('rules-main').addEventListener('dragover', (ev) => {
  if (!ev.target.closest('#drop')) return;
  ev.preventDefault();
  $('drop').classList.add('is-over');
});
$('rules-main').addEventListener('dragleave', (ev) => {
  if (ev.target.closest('#drop')) $('drop').classList.remove('is-over');
});
$('rules-main').addEventListener('drop', (ev) => {
  if (!ev.target.closest('#drop')) return;
  ev.preventDefault();
  uploadPdf(ev.dataTransfer.files[0]);
});

// ---------- Schutz-Standard (Einstellungen: Firmenregeln der ganzen Firma, zwischen Regeln und Vollmacht) ----------
// Eine stehende Firmenvorgabe, keine Entscheidung zu einer einzelnen Buchung: darum steht sie bei den Firmenregeln und nicht in der Arbeitsliste des Chefs.
// Eine Aussage als Satz (wie viele anstehende Fahrten ohne Schutz), darunter die Pakete nebeneinander, alle gleich gewichtet.
// Ein Klick setzt den Firmenstandard und gilt für alle offenen Fahrten. In der Chef-Ansicht steht nur der Stand als Pille (paintStanding).
// Der Platz dafür (PROTECT_SLOT) wird von renderRulesMain mitgezeichnet und hier gefüllt.
import { loadProtection, setProtection } from './api.js';
const protect = { data: null, current: null, tried: false, busy: '', set: '', note: '' };
const PROTECT_SLOT = '<section class="rules-sec protect-slot" id="protect" aria-labelledby="h-protect"></section>';

function protectHtml(p) {
  const n = (v, one, many) => `${v} ${v === 1 ? one : many}`;
  const cur = p.options.find((o) => o.key === p.current);
  const none = p.options.find((o) => o.key === 'none');
  const scope = `${n(p.trips, 'trip', 'trips')}, ${n(p.days, 'rental day', 'rental days')}`;
  const all = p.trips === 1 ? '' : 'all ';
  const claim = !p.trips ? 'No trips coming up right now'
    : p.uncovered >= p.trips ? `${scope}, ${all}without protection`
      : p.uncovered > 0 ? `${scope}, ${p.uncovered} of them without protection` : `${scope}, ${all}with protection`;
  // Text kommt vom Backend: deutsche und englische Fassung werden beide erkannt.
  const risk = riskText(none?.text).replace(/^(bis (zum )?Fahrzeugwert|up to (the |full )?vehicle value)$/i, 'up to the vehicle value');
  const lede = !p.trips ? 'The company default applies to every new trip.'
    : p.uncovered > 0 ? `If there is damage, the driver is liable${risk && risk !== 'nothing' ? ` ${risk}` : ' personally'}.`
      : cur ? `Company default is ${cur.title}. ${cur.text || ''}`.trim() : '';
  const opt = (o) => {
    const on = o.key === p.current;
    const busy = o.key === protect.busy;
    const pick = busy ? `${SPIN}Setting` : on ? `${I.check(13, 3)}Company default` : 'Make default';
    const sum = Number(o.total) > 0.005
      ? `<b class="num">${eur.format(o.total)}</b><small class="num">${eur.format(o.per_day)} per day</small>`
      : `<b class="num">${eur.format(0)}</b><small>no surcharge</small>`;
    return `<button type="button" class="protect-opt${o.key === protect.set ? ' is-set' : ''}" data-protect="${esc(o.key)}" aria-pressed="${on}"${busy ? ' aria-busy="true"' : ''}>
      <span class="protect-name">${esc(o.title)}</span><span class="protect-text">${esc(o.text || '')}</span><span class="protect-sum">${sum}</span><span class="protect-pick">${pick}</span>
    </button>`;
  };
  const source = p.real === true
    ? 'Real prices from the SIXT test server, not market prices.'
    : 'Prices are demo values, not SIXT prices.';
  return `${protectHead(cur?.title || 'No default')}
  <div class="widget rules-card protect">
    <div class="sec-lead"><p class="sec-claim num">${esc(claim)}.</p>${lede ? `<p class="sec-rest">${esc(lede)}</p>` : ''}</div>
    <div class="protect-opts" role="group" aria-label="Choose the company default for protection">${p.options.map(opt).join('')}</div>
    <p class="protect-note" role="status">${esc(protect.note)}</p>
    <p class="w-note">${source} Applies right away to all open trips.</p>
  </div>`;
}
// Kopf des Abschnitts: Titel links, der Stand rechts. Gleich gebaut wie bei Regeln und Vollmacht (secHead).
const protectHead = (meta) => secHead('h-protect', 'Default protection', esc(meta));

function renderProtect() {
  const slot = $('protect');
  if (!slot) return;
  const focus = slot.contains(document.activeElement) ? document.activeElement.dataset.protect : null;
  // Ohne Pakete (noch keine Fahrt mit Angebot oder SIXT antwortet nicht) bleibt der Abschnitt stehen und sagt, wann er sich füllt
  slot.innerHTML = protect.data ? protectHtml(protect.data)
    : `${protectHead(PROTECT_NAME[protect.current] || '')}<div class="widget rules-card"><p class="rules-empty">${protect.tried
      ? 'Once a trip with an offer comes up, the protection packages with real prices show up here.'
      : 'Loading protection packages'}</p></div>`;
  if (focus) slot.querySelector(`[data-protect="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
}

async function refreshProtect() {
  if (protect.busy) return; // gerade wird gesetzt: die Antwort darauf bringt den neuen Stand mit
  try {
    const p = await loadProtection();
    if (protect.busy) return;
    const next = Array.isArray(p?.options) && p.options.length ? p : null; // null: Endpunkt fehlt (404) oder noch keine Pakete, keine Karte
    const same = protect.tried && JSON.stringify(next) === JSON.stringify(protect.data);
    protect.data = next;
    protect.current = p?.current ?? null;
    protect.tried = true;
    paintStanding();
    if (same && $('protect')?.firstChild) return; // nichts Neues: Hover und Fokus bleiben, wie sie sind
  } catch {
    // Der Schutz-Standard ist ein Zusatz: ohne Antwort bleibt der letzte Stand stehen, oder die Karte fehlt.
    protect.tried = true;
    paintStanding();
  }
  renderProtect();
}
// Die Zahlen ändern sich mit den Fahrten des Teams: bei jedem fünften Takt der Chef-Ansicht (rund zehn Sekunden) nachfragen.
function protectTick() {
  protect.n = ((protect.n || 0) + 1) % 5;
  if (!protect.n) refreshProtect();
}

$('rules-main').addEventListener('click', async (ev) => {
  const b = ev.target.closest('[data-protect]');
  if (!b || protect.busy || b.getAttribute('aria-pressed') === 'true') return;
  const level = b.dataset.protect;
  protect.busy = level;
  protect.set = '';
  protect.note = '';
  renderProtect();
  try {
    const p = await setProtection(level);
    if (Array.isArray(p?.options)) protect.data = p;
    const now = protect.data.options.find((o) => o.key === protect.data.current);
    protect.set = protect.current = protect.data.current;
    protect.note = now ? `${now.title} is now the company default and applies to all open trips.` : '';
  } catch (err) {
    protect.note = `That did not work: ${err.message}. The company default is unchanged.`;
  }
  protect.busy = '';
  renderProtect();
  paintStanding();
  protect.set = '';
});

// ---------- Limit-Spiegel (Einstellungen, am Budgetfeld der Firmenregeln) ----------
// Kennzahlen unter dem Budget-Regler: was das Limit an echten SIXT-Angeboten der anstehenden Fahrten erlaubt, dazu der Vergleich mit heute.
// Rechnet beim Ziehen neu (entprellt), gespeichert wird beim Loslassen. Das Budget steht nur am Regler, nicht zusätzlich als Regelzeile.
import { loadLimitPreview } from './api.js';
const limitMirror = { view: null, note: '', scope: '', loading: false, timer: 0, seq: 0 };
const LIMIT_MIRROR = '<p class="limit-mirror num" id="limit-mirror" role="status"></p>'; // die Fußnote dazu (#limit-foot) ist die letzte Zeile der Regelkarte

function paintLimit() {
  const el = $('limit-mirror');
  if (!el) return;
  const v = limitMirror.view;
  el.classList.toggle('is-loading', limitMirror.loading);
  if (limitMirror.note) {
    el.textContent = limitMirror.note;
  } else if (v) {
    const isToday = v.today_max != null && Math.abs(v.today_max - v.max) < 0.005;
    const then = isToday ? '' : v.today ? `Today at ${money(v.today.max)}: ${v.today.top ? `${v.today.top.title} (${eur.format(v.today.top.price_day)})` : 'no matching offer'}.` : v.today_max == null ? 'No limit applies today.' : '';
    const fig = (n, label) => `<span class="lm-fig"><b>${n}</b>${label}</span>`;
    el.innerHTML = (v.trips
      ? fig(`${v.trips - v.none} / ${v.trips}`, 'trips bookable') + fig(v.switch, v.switch === 1 ? 'needs another car' : 'need another car')
      : fig('0', 'upcoming trips affected'))
      + (v.top ? fig(esc(eur.format(v.top.price_day)), `top car: ${esc(v.top.title)}`) : fig('none', 'no loaded offer fits'))
      + (then ? `<span class="limit-then">${esc(then)}</span>` : '');
  } else {
    el.textContent = '';
  }
  $('limit-foot').textContent = v && !limitMirror.note
    ? `Real prices from the SIXT test server, not market prices.${v.complete ? '' : ' For some trips only the cheapest offers are loaded so far.'}`
    : '';
}

// raw: der Inhalt des Budgetfelds. Leer: das heutige Firmenlimit, damit die Zeile nie leer bleibt.
function askLimit(raw, delay = 250) {
  clearTimeout(limitMirror.timer);
  const scope = state.person;
  if (limitMirror.scope !== scope) limitMirror.view = null;
  limitMirror.scope = scope;
  const seq = ++limitMirror.seq;
  const text = String(raw ?? '').trim();
  const v = text === '' ? state.rules?.rules.find((r) => r.scope === 'company' && r.kind === 'max_price_per_day')?.value : Number(text);
  const stop = (note) => {
    limitMirror.loading = false;
    limitMirror.note = note;
    paintLimit();
  };
  if (v == null) return stop('Type a budget and Orca uses the real offers for upcoming trips to show what it allows.');
  if (!(v >= 10 && v <= 2000)) return stop('Please enter a budget between €10 and €2,000 per day.');
  limitMirror.loading = true;
  limitMirror.note = '';
  paintLimit();
  limitMirror.timer = setTimeout(async () => {
    try {
      const res = await loadLimitPreview(v, scope);
      if (seq !== limitMirror.seq) return; // inzwischen wurde weitergetippt
      limitMirror.view = res;
    } catch (err) {
      if (seq !== limitMirror.seq) return;
      limitMirror.note = `Could not calculate the limit right now: ${err.message}`;
    }
    limitMirror.loading = false;
    paintLimit();
  }, delay);
  return undefined;
}
// Regler: beim Ziehen rechnet der Spiegel mit, beim Loslassen wird gespeichert (kein eigener Knopf)
$('rules-main').addEventListener('input', (ev) => {
  if (ev.target.id !== 'budget') return;
  $('budget-val').textContent = money(ev.target.value);
  askLimit(ev.target.value);
});
$('rules-main').addEventListener('change', (ev) => {
  if (ev.target.id !== 'budget') return;
  const v = Number(ev.target.value);
  ruleAction(() => addRule(state.person, 'max_price_per_day', v), () => `Budget set to ${money(v)} per day.`)
    .then(() => $('budget')?.focus({ preventScroll: true })); // die Liste wird neu gezeichnet, mit Pfeiltasten geht es danach weiter
});

// ---------- Vollmacht mit Deckel (Chef) ----------
// Sitzt bei den Firmenregeln der ganzen Firma (Einstellungen): eine stehende Regel, keine Entscheidung zu einer einzelnen Buchung.
// In der Chef-Ansicht steht nur ihr Stand als Pille im Kopf, ein Klick führt hierher. Schalter und Beträge speichern sofort,
// der Server rechnet die Wirkung auf die anstehenden Fahrten neu. Der Pegel zählt ab dem Start, eine Historie gibt es nicht.
import { loadMandate, setMandate } from './api.js';
const mandate = { data: null, note: '', timer: 0, n: 0 };
const MANDATE_SLOT = '<div class="mandate-slot" id="mandate-slot"></div>';
const euro0 = new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
const money = (v) => (Number.isInteger(Number(v)) ? euro0.format(v) : eur.format(v));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// Die Wirkung in zwei Sätzen: wie viele anstehende Fahrten ohne den Chef laufen, und warum die übrigen weiter zu ihm kommen.
// Solange die Vollmacht aus ist, steht der erste Satz in der Möglichkeitsform.
function mandateEffect(m) {
  if (!m.open) return ['No trips coming up right now.', 'The booking mandate applies to every new trip.'];
  const sum = m.covered ? `, ${eur.format(m.covered_total)}${m.covered > 1 ? ' in total' : ''}` : '';
  const verb = (one) => (m.on ? (one ? 'runs' : 'run') : 'would run');
  let lead;
  if (m.open === 1) lead = m.covered ? `The upcoming trip ${verb(true)} without you${sum}.` : `The upcoming trip ${m.on ? 'still comes' : 'would still come'} to you.`;
  else if (!m.covered) lead = `None of the ${m.open} upcoming trips ${verb(false)} without you.`;
  else if (m.covered === m.open) lead = `All ${m.open} upcoming trips ${verb(false)} without you${sum}.`;
  else lead = `${m.covered} of ${m.open} upcoming trips ${verb(m.covered === 1)} without you${sum}.`;
  const why = [m.exceptions && `${m.exceptions} over the company rules`, m.over_trip && `${m.over_trip} over ${money(m.per_trip)} per trip`,
    m.over_month && `${m.over_month} over what is left of the monthly amount`].filter(Boolean);
  const rest = `${why.length ? `Still coming to you: ${why.join(', ')}. ` : ''}${m.on ? 'You are notified about every booking Orca makes.' : 'While the booking mandate is off, every booking comes to you.'}`;
  return [lead, rest];
}

function mandateHtml(m) {
  const cap = (id, key, label, max, step) => `<label class="mandate-cap" for="${id}"><span>${label}</span><span class="budget-input"><input id="${id}" type="number" min="1" max="${max}" step="${step}" inputmode="numeric" value="${esc(m[key])}" data-cap="${key}"><span>€</span></span></label>`;
  return `<section class="rules-sec mandate" id="mandate" aria-labelledby="h-mandate">
    ${secHead('h-mandate', 'Booking mandate', '', 'mandate-state')}
    <div class="widget rules-card">
    <button type="button" class="mandate-switch" id="mandate-on" role="switch" aria-checked="${m.on === true}">
      <span><span class="row-title">Orca may book on its own within limits</span><span class="row-sub">Anything that fits the company rules and stays under both amounts, Orca reserves right away. Exceptions still come to you.</span></span>
      <span class="switch" aria-hidden="true"></span>
    </button>
    <div class="mandate-caps">${cap('mandate-trip', 'per_trip', 'Per trip up to', 5000, 10)}${cap('mandate-month', 'per_month', 'Per month up to', 100000, 50)}</div>
    <div class="mandate-live">
      <p class="mandate-effect num" id="mandate-effect"></p>
      <p class="mandate-rest num" id="mandate-rest"></p>
      <div class="mandate-level">
        <div class="mandate-level-head"><span class="mandate-level-label">Mandate this month</span><span class="mandate-level-num num" id="mandate-num"></span></div>
        <div class="meter" id="mandate-meter" role="meter" aria-label="Mandate used this month" aria-valuemin="0"><i></i></div>
        <p class="mandate-level-sub" id="mandate-sub"></p>
      </div>
      <p class="mandate-note" id="mandate-note" role="status"></p>
    </div>
    <p class="w-note">Real prices from the SIXT test server, not market prices. The meter counts from launch. Orca does not know your company's booking history yet.</p>
    </div>
  </section>`;
}

// Schreibt den Stand in die stehende Karte: Schalter, Wirkung, Pegel. Die Betragsfelder bleiben unberührt, solange jemand darin tippt.
function paintMandate() {
  const m = mandate.data;
  if (!m || !$('mandate')) return;
  const [lead, rest] = mandateEffect(m);
  $('mandate').classList.toggle('is-on', m.on === true);
  $('mandate-on').setAttribute('aria-checked', m.on === true);
  $('mandate-state').innerHTML = m.on ? '<i class="live-dot" aria-hidden="true"></i>On' : 'Off';
  $('mandate-effect').textContent = lead;
  $('mandate-rest').textContent = rest;
  $('mandate-num').innerHTML = `<b>${esc(money(m.used))}</b> of ${esc(money(m.per_month))}`;
  const meter = $('mandate-meter');
  meter.setAttribute('aria-valuemax', m.per_month);
  meter.setAttribute('aria-valuenow', m.used);
  meter.setAttribute('aria-valuetext', `${money(m.used)} of ${money(m.per_month)}`);
  meter.style.setProperty('--fill', m.per_month > 0 ? Math.min(1, m.used / m.per_month).toFixed(4) : 0);
  $('mandate-sub').textContent = m.booked_by_orca
    ? `Orca booked ${plural(m.booked_by_orca, 'trip', 'trips')} under the booking mandate.`
    : 'No trips booked under the mandate yet.';
  $('mandate-note').textContent = mandate.note;
  document.querySelectorAll('#mandate [data-cap]').forEach((n) => {
    if (n !== document.activeElement) n.value = m[n.dataset.cap];
  });
}

function renderMandate() {
  const slot = $('mandate-slot');
  if (!slot) return;
  if (mandate.data && !slot.firstChild) slot.innerHTML = mandateHtml(mandate.data);
  paintMandate();
}

// ---------- Deine Vorgaben (Chef-Ansicht, Kopf) ----------
// Die drei stehenden Stellgrößen des Chefs als ruhige Zeile über der Arbeitsliste: Budget, Schutz, Vollmacht, je mit aktuellem Wert.
// Eingestellt wird bei den Firmenregeln (Einstellungen), jede Pille springt dort an ihre Stelle (JUMP). Die Zeile erscheint erst,
// wenn alle drei Stände da sind, und zeichnet nur bei Änderung neu, damit Hover und Fokus den Zwei-Sekunden-Takt überstehen.
const standing = { html: '', from: '' };
const STANDING_GO = svg('<path d="m9 5 7 7-7 7"/>', 12, 2.6);
const PROTECT_NAME = { none: 'No extra protection', basic: 'Basic protection', smart: 'Smart protection', all: 'All Inclusive protection' }; // nur solange keine Fahrt mit Paketen ansteht

function paintStanding() {
  const el = $('standing');
  const g = state.approvalsData?.guidelines;
  if (!el || !g || !mandate.tried || !protect.tried) return;
  const item = (key, label, value) => `<button type="button" class="standing-item" data-goto="${key}" title="Change in company rules"><span class="standing-key">${label}</span>${value}${STANDING_GO}</button>`;
  const p = protect.data;
  const m = mandate.data;
  const level = p?.options.find((o) => o.key === p.current)?.title || PROTECT_NAME[protect.current] || 'no default';
  // Leiser Hinweis, kein Alarm: solange anstehende Fahrten ohne Schutz sind, steht die Zahl an der Pille
  const bare = p?.uncovered > 0 ? `<small class="num">${plural(p.uncovered, 'trip', 'trips')} without protection</small>` : '';
  const html = `<h2 id="standing-title">Your settings</h2>
    ${item('budget', 'Budget', `<b class="num">${g.max_price_per_day ? `${esc(money(g.max_price_per_day))} per day` : 'no limit'}</b>`)}
    ${item('protect', 'Protection', `<b>${esc(level)}</b>${bare}`)}
    ${m ? item('mandate', 'Mandate', m.on ? `<i class="live-dot" aria-hidden="true"></i><b class="num">${esc(money(m.used))} of ${esc(money(m.per_month))}</b>` : '<b>off</b>') : ''}`;
  if (html === standing.html) return;
  const key = (n) => n.parentElement.dataset.goto;
  const focus = el.contains(document.activeElement) ? document.activeElement.dataset.goto : null;
  const was = fx.numbers(el, 'b', key);
  standing.html = html;
  el.innerHTML = html;
  el.hidden = false;
  fx.rollAll(el, 'b', was, key); // ein geänderter Betrag rollt
  if (focus) el.querySelector(`[data-goto="${focus}"]`)?.focus({ preventScroll: true });
}

async function refreshMandate() {
  try {
    mandate.data = await loadMandate();
  } catch {
    mandate.tried = true;
    paintStanding();
    return; // die Vollmacht ist ein Zusatz: ohne Antwort bleibt der letzte Stand stehen
  }
  mandate.tried = true;
  renderMandate();
  paintStanding();
}
// Chef-Ansicht: beim ersten Takt und danach bei jedem fünften (rund zehn Sekunden) nachfragen.
function mandateTick() {
  if (!mandate.n) refreshMandate();
  mandate.n = (mandate.n + 1) % 5;
}

async function saveMandate(change, note) {
  try {
    mandate.data = await setMandate(change);
    mandate.note = note ? note(mandate.data) : '';
  } catch (err) {
    mandate.note = `That did not work: ${err.message}`;
  }
  paintMandate();
  paintStanding();
}

$('rules-main').addEventListener('click', (ev) => {
  const sw = ev.target.closest('#mandate-on');
  if (!sw) return;
  const on = sw.getAttribute('aria-checked') !== 'true';
  sw.setAttribute('aria-checked', on); // sofort umlegen, die Zahlen kommen mit der Antwort
  saveMandate({ on }, (m) => (m.on ? 'Booking mandate on. From the next booking, Orca reserves on its own within limits.' : 'Booking mandate off. Every booking comes to you again.'));
});
// Beträge: beim Tippen neu rechnen, kurz entprellt. Gespeichert wird der Betrag, sobald er gültig ist.
$('rules-main').addEventListener('input', (ev) => {
  const key = ev.target.dataset?.cap;
  if (!key) return;
  clearTimeout(mandate.timer);
  const v = Number(ev.target.value);
  const max = Number(ev.target.max);
  if (!(v >= 1 && v <= max)) {
    mandate.timer = 0;
    mandate.note = ev.target.value === '' ? '' : `Please enter an amount between €1 and ${money(max)}.`;
    if ($('mandate-note')) $('mandate-note').textContent = mandate.note;
    return;
  }
  mandate.timer = setTimeout(() => {
    mandate.timer = 0;
    saveMandate({ [key]: v });
  }, 300);
});
$('standing').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-goto]');
  if (!b) return;
  state.person = 'company';
  state.fresh = new Set();
  state.ruleNote = '';
  standing.from = b.dataset.goto; // der Rückweg setzt den Fokus wieder auf diese Pille
  showSettings('rules', { push: true, at: b.dataset.goto });
});
// Solange die Karte offen ist, ändern sich die Zahlen mit den Fahrten des Teams: alle vier Sekunden nachfragen.
setInterval(() => {
  if (!$('settings').hidden && $('mandate') && !mandate.timer) refreshMandate();
  if (!$('settings').hidden && $('protect')) refreshProtect();
  if (!$('settings').hidden && !$('sec-habits').hidden) refreshHabits();
}, 4000);

// Chef-Ansicht: nur Freigaben. Firmenregeln liegen in den Einstellungen.
// Die Liste bleibt beim Zurückkommen stehen, wie sie war (ein begonnener Ablehnungsgrund, die Scrollposition): neu gezeichnet wird nur,
// wenn sich etwas geändert hat. Der Schlüssel der Liste ist nie leer, darum zeichnet auch eine leere Liste beim ersten Mal.
function setBossView() {
  tick();
}

// ---------- Wege: Adresse, Zurück-Taste, Sprünge ----------
// Jeder Ort hat eine Adresse: ?role=markus (Rolle), ?settings=connectors|habits|rules (Einstellungen) und &at=budget|protect|mandate (Sprungziel
// bei den Firmenregeln). Ein Wechsel per Klick legt einen Eintrag im Verlauf an, die Zurück-Taste des Browsers führt also wirklich zurück (popstate).
// Der Start und alles, was die Seite von selbst nachzieht, ersetzt nur die Adresse. Die Einstellungen gehören zur Rolle, aus der sie geöffnet wurden:
// sie bleibt im Umschalter markiert, und der Rückweg führt in ihre Ansicht.
const SECTIONS = ['connectors', 'habits', 'rules'];
const SETTINGS_HOME = { markus: 'rules' }; // wo die Einstellungen für eine Rolle aufgehen, alle anderen: Konnektoren
const BACK_LABEL = { lena: 'Back to trips', markus: 'Back to approvals' };

function viewUrl(role, section = '', at = '') {
  const q = new URLSearchParams();
  if (role !== 'lena') q.set('role', role);
  if (section) q.set('settings', section);
  if (section && at) q.set('at', at);
  const s = q.toString();
  return `${location.pathname}${s ? `?${s}` : ''}${location.hash}`;
}
function go(url, push) {
  const here = `${location.pathname}${location.search}${location.hash}`;
  if (push && url !== here && !$('roles').hidden) history.pushState(null, '', url);
  else history.replaceState(null, '', url);
}

// Sprungziele bei den Firmenregeln: [Abschnitt, was kurz getönt wird, wo der Fokus sitzt, Ausrichtung beim Scrollen].
const JUMP = {
  budget: ['rules-list', '.budget-form', 'budget', 'center'],
  protect: ['protect', '.widget', 'h-protect', 'start'],
  mandate: ['mandate', '.widget', 'mandate-on', 'start'],
};
// Der Sprung steht sofort an seiner Stelle (er kommt mit der Überblendung der Ansicht an), die Stelle ist kurz getönt wie eine geänderte Zeile.
// byHand: der Sprung kommt von einem Klick, dann sitzt der Fokus danach am Ziel. Beim Start aus der Adresse bleibt er, wo er ist.
function jump(at, byHand = false) {
  const [sec, mark, focus, block] = JUMP[at] || [];
  const target = sec && $(sec);
  if (!target) return;
  const lit = target.querySelector(mark) || target;
  // Nur die Einstellungen scrollen (kein scrollIntoView: das würde auch die Seite unter der Kopfzeile verschieben)
  const pane = $('settings');
  const box = (block === 'center' ? lit : target).getBoundingClientRect();
  const top = box.top - pane.getBoundingClientRect().top + pane.scrollTop;
  pane.scrollTop = block === 'center' ? top - (pane.clientHeight - box.height) / 2 : top - 24;
  lit.classList.remove('is-landed');
  requestAnimationFrame(() => fx.once(lit, 'is-landed', 2400));
  if (byHand) $(focus)?.focus({ preventScroll: true });
}

// Einstellungen mit Überblendung öffnen. Die Blende wartet nur auf die Firmenregeln (lokal und schnell: so steht ein Sprung schon an seiner Stelle),
// und auch dort höchstens eine halbe Sekunde. Alles andere lädt nach, während die Seite schon steht.
function showSettings(section, opts) {
  fx.swap(() => {
    const done = openSettings(section, opts);
    return state.settingsSection === 'rules' ? Promise.race([done, new Promise((ok) => { setTimeout(ok, 500); })]) : undefined;
  });
}

// Rückweg aus den Einstellungen: zurück in die Ansicht der Rolle, aus der sie geöffnet wurden.
function leaveSettings() {
  if ($('settings').hidden) return;
  if (state.offline) {
    closeSettings();
    history.replaceState(null, '', location.pathname);
    return;
  }
  fx.swap(() => setRole(state.role, true));
}
$('settings-back').addEventListener('click', leaveSettings);
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape' && !$('settings').hidden && !ev.defaultPrevented && !ev.target.closest?.('input, textarea, select')) leaveSettings();
});
// Zurück und Vor im Browser: die Adresse sagt, wo man ist.
window.addEventListener('popstate', () => {
  if ($('roles').hidden) return; // Startbildschirm ohne Kalender: dort gibt es keinen Verlauf in der App
  const q = new URLSearchParams(location.search);
  const role = q.get('role') === 'markus' ? 'markus' : 'lena';
  const sec = q.get('settings');
  if (!SECTIONS.includes(sec)) return void fx.swap(() => setRole(role));
  state.role = role;
  showSettings(sec, { at: q.get('at') || '' });
});

// ---------- Einstellungen: Meine Gewohnheiten ----------
// Der Ort für das, was Orca sich für alle Fahrten gemerkt hat ("Wie immer"): je Zeile die Gewohnheit, woher sie stammt (Fahrt und Zeitpunkt),
// was sie bewirkt, und ein Kreuz zum Vergessen. Gelernt wird im Chat, hier wird gezeigt und vergessen.
import { loadPreferences } from './api.js';
const habits = { list: null, key: '', note: '', busy: new Set() };
const HABIT_EFFECT = { automatic: 'Affects car choice', min_bags: 'Affects car choice', min_seats: 'Affects car choice', no_evening_pickup: 'Affects pickup time', note: 'Note for Orca' };
const habitWhen = (sec) => (sec ? `${fmtShort.format(new Date(sec * 1000))}, ${fmtTime.format(new Date(sec * 1000))}` : '');

function renderHabits() {
  const el = $('habits');
  const list = habits.list;
  const note = `<p class="rule-feedback" role="status">${esc(habits.note)}</p>`;
  if (!list) {
    el.innerHTML = `<div class="widget rules-card"><p class="rules-empty">Loading habits</p>${note}</div>`;
    return;
  }
  if (!list.length) {
    // Leer: ein Satz, wie man Orca etwas beibringt, und der Weg dorthin
    el.innerHTML = `<div class="widget rules-card"><div class="habits-empty"><span class="row-ico">${MEMO}</span>
        <div><p class="sec-claim">Nothing remembered yet.</p>
        <p class="sec-rest">Just say it once in the chat, for example "I only drive automatic" or "We always bring the trade fair case". Orca remembers and plans every trip around it.</p>
        <button type="button" class="btn btn-line" data-to-chat>Go to my trips</button></div></div>${note}</div>`;
    return;
  }
  const row = (p) => {
    const from = [p.from && `Said on "${p.from}"`, habitWhen(p.at), p.why && `Reason: ${p.why}`].filter(Boolean).join(' · ');
    const gone = habits.busy.has(p.id);
    return `<li class="rule-row${gone ? ' is-leaving' : ''}"><span class="row-ico">${MEMO}</span><span><span class="rule-text">${esc(cap(p.text))}</span><br><span class="row-sub num">${esc(from)}</span></span><span class="rule-source">${esc(HABIT_EFFECT[p.kind] || '')}</span><button type="button" class="rule-del" data-forget="${esc(p.id)}" aria-label="Forget: ${esc(p.text)}"${gone ? ' disabled' : ''}>${I.x(14)}</button></li>`;
  };
  const focus = el.contains(document.activeElement) ? document.activeElement.dataset.forget : null;
  el.innerHTML = `<div class="widget rules-card"><ul class="rule-rows">${list.map(row).join('')}</ul>${note}<p class="w-note">Applies to every trip. Company rules take priority. Forgetting a habit returns trips that followed it to their earlier proposal.</p></div>`;
  if (focus) el.querySelector(`[data-forget="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
}

// Lädt die Liste und zeichnet nur bei Änderung neu, damit Hover und Fokus stehen bleiben.
async function refreshHabits() {
  if (habits.busy.size) return;
  let list;
  try {
    list = (await loadPreferences()).preferences;
  } catch (err) {
    if (habits.list) return; // der letzte Stand bleibt stehen
    habits.note = `Could not load habits: ${err.message}`;
    list = [];
  }
  const key = JSON.stringify(list);
  if (habits.busy.size || (habits.list && key === habits.key)) return;
  habits.key = key;
  habits.list = list;
  renderHabits();
}

$('habits').addEventListener('click', async (ev) => {
  if (ev.target.closest('[data-to-chat]')) return void fx.swap(() => setRole('lena', true));
  const b = ev.target.closest('[data-forget]');
  if (!b || b.disabled) return;
  const id = b.dataset.forget;
  const what = cap(habits.list.find((x) => x.id === id)?.text || '');
  habits.busy.add(id);
  habits.note = '';
  renderHabits();
  try {
    habits.list = (await deletePreference(id)).preferences;
    habits.key = JSON.stringify(habits.list);
    habits.note = `"${what}" is forgotten.`;
  } catch (err) {
    habits.note = `That did not work: ${err.message}`;
  }
  habits.busy.delete(id);
  renderHabits();
  tick(); // Fahrten, die an der Gewohnheit hingen, sind neu gewählt
});

// ---------- Rollen und Start ----------

// Der weiße Schieber im Rollenumschalter folgt dem gewählten Knopf (Position und Breite als CSS-Variablen).
// Als Transition, damit ein schneller zweiter Klick die Bewegung einfach umlenkt.
function moveThumb() {
  const roles = $('roles');
  const on = roles.querySelector('[aria-selected="true"]');
  if (!on?.offsetWidth) return;
  roles.style.setProperty('--thumb-x', `${on.offsetLeft}px`);
  roles.style.setProperty('--thumb-w', `${on.offsetWidth}px`);
  if (roles.classList.contains('has-thumb')) return;
  roles.classList.add('has-thumb');
  requestAnimationFrame(() => requestAnimationFrame(() => roles.classList.add('is-live')));
}
const thumbWatch = new ResizeObserver(moveThumb); // Zähler erscheint, Namen laden, Fenster wird schmaler
document.querySelectorAll('#roles button').forEach((b) => thumbWatch.observe(b));

// push: der Wechsel kommt von einem Klick und bekommt einen Eintrag im Verlauf (siehe "Wege").
function setRole(role, push = false) {
  const back = !$('settings').hidden; // Rückweg aus den Einstellungen
  const lost = back && $('settings').contains(document.activeElement); // der Fokus saß dort und braucht einen neuen Platz
  closeSettings();
  if (role !== state.role) state.settingsSection = null; // jede Rolle öffnet die Einstellungen an ihrem Platz (SETTINGS_HOME)
  state.role = role;
  document.querySelectorAll('#roles button').forEach((b) => b.setAttribute('aria-selected', b.dataset.role === role));
  moveThumb();
  $('workspace').hidden = role !== 'lena';
  $('approvals').hidden = role !== 'markus';
  go(viewUrl(role), push);
  if (role === 'markus') setBossView();
  else {
    state.stale = true; // zurück bei den Fahrten: die offene Fahrt frisch holen (Vollmacht, Regeln oder Gewohnheiten können sich inzwischen geändert haben)
    tick();
  }
  if (state.pendingSettings) return void openSettings();
  if (!back) return;
  // Zurück aus den Einstellungen: die Chef-Ansicht steht, wo sie war, und der Fokus sitzt wieder auf der Vorgabe, die dorthin geführt hat
  if (role === 'markus') $('approvals').scrollTop = state.bossScroll || 0;
  const from = role === 'markus' && standing.from ? $('standing').querySelector(`[data-goto="${standing.from}"]`) : null;
  standing.from = '';
  if (lost) (from || $('settings-btn')).focus({ preventScroll: true });
}
$('roles').addEventListener('click', (ev) => {
  const b = ev.target.closest('button');
  if (b && (b.dataset.role !== state.role || !$('settings').hidden)) fx.swap(() => setRole(b.dataset.role, true)); // die Ansichten blenden über
  else if (b) setRole(b.dataset.role, true);
});

let ticking = false;
async function tick() {
  if (ticking) return; // langsame Antworten dürfen sich nicht stapeln
  ticking = true;
  try {
    if (state.role === 'markus') {
      renderApprovals(await loadApprovals());
      return;
    }
    const data = await loadCases();
    if (!data.connected) return;
    state.cases = data.cases;
    renderRail();
    renderPrefs(data.preferences);
    const cur = state.cases.find((c) => c.id === state.selected);
    if (cur && !state.detail && !state.busy) {
      select(cur.id); // erstes Laden war fehlgeschlagen: nachholen
    } else if (cur && state.detail && !state.busy && (cur.seq !== state.detail.seq || cur.status !== state.detail.status || state.stale)) {
      const fresh = await loadCase(cur.id);
      if (state.busy || state.selected !== fresh.id) return; // inzwischen läuft eine Nachricht oder die Fahrt wurde gewechselt
      state.stale = false;
      const was = state.detail.status;
      // Nach einem Gespräch (Buchung erstellen) wächst der Verlauf weiter, statt neu aufzubauen: der Vorschlag kommt als nächste Nachricht.
      applyDetail(fresh, was === 'error' || (was === 'preparing' && !state.seen.size));
      if (fresh.updates?.unseen) markSeen(fresh.id).catch(() => {}); // Info kam rein, während die Fahrt offen ist: steht schon im Chat
    }
    await syncStack(); // Entscheidungs-Stapel: offene Grundfragen nachladen, beim Start steht er in der Mitte
    if (!state.selected && !state.busy && !stackHolds()) {
      const first = state.cases.find((c) => c.status === 'open' && !c.open_questions) || state.cases.find((c) => c.status !== 'linked');
      const wanted = decodeURIComponent(location.hash.slice(1));
      const pick = state.cases.find((c) => c.id === wanted && c.status !== 'linked') || first;
      if (pick && (pick.status !== 'preparing' || wanted)) select(pick.id);
    }
  } catch (err) {
    console.error(err);
  } finally {
    ticking = false;
  }
}

async function init() {
  const linked = new URLSearchParams(location.search); // Link mit ?case=demo-3: dieselbe Fahrt wie #demo-3
  if (linked.get('case')) {
    const id = linked.get('case');
    linked.delete('case');
    history.replaceState(null, '', `${location.pathname}${linked.toString() ? `?${linked}` : ''}#${encodeURIComponent(id)}`);
  }
  let data;
  try {
    data = await loadCases();
  } catch (err) {
    $('workspace').hidden = false;
    $('loading').textContent = `${err.message}. Reload the page or reconnect your calendar.`;
    return;
  }
  if (!data.connected) {
    $('disconnected').hidden = false;
    const code = authError();
    if (code) {
      $('error').hidden = false;
      $('error').textContent = errorText[code] || `Connection interrupted (${code}). Please connect again.`;
    }
    return;
  }
  state.employee = data.employee;
  $('role-lena').textContent = data.employee.name;
  $('role-markus').textContent = data.employee.approver;
  $('roles').hidden = false;
  $('loading').remove();
  state.cases = data.cases;
  setRole(state.role);
  setInterval(tick, 2000);
}

// ---------- Wie immer: Gedächtnis für Gewohnheiten ----------
// Sagt die Reisende einmal, was für sie immer gilt, merkt Orca es sich für alle Fahrten. Unter der Antwort steht die Vorliebe
// mit "Nur diesmal" (dann gilt sie nur für diese Fahrt), im Fuß der Schiene stehen alle gemerkten Vorlieben zum Vergessen.
import { deletePreference } from './api.js';

const cap = (s) => String(s || '').replace(/^./u, (c) => c.toUpperCase());
const MEMO = svg('<path d="M7 3.500h10a1 1 0 0 1 1 1V20.500l-6-4.200-6 4.200V4.500a1 1 0 0 1 1-1Z"/>', 15);
const memory = { list: [], key: null, known: null };

W.memory = (w) => {
  const trips = (w.trips || []).map((t) => `<li><button type="button" class="memo-trip" data-open="${esc(t.id)}"><span class="row-main"><span class="row-title">${esc(t.title)}</span><span class="row-sub">${esc(cap(t.text))}</span></span>${chevron.right}</button></li>`).join('');
  return `<div class="widget w-memo" role="group" aria-label="Remembered for all trips" data-pref="${esc(w.id)}">
      <div class="memo-main"><span class="row-ico">${MEMO}</span><span class="row-main"><span class="row-title">${esc(cap(w.text))}</span><span class="row-sub"><span class="memo-on">Remembered for all trips</span><span class="memo-off">No longer applies to all trips</span>${w.why ? ` · Reason: ${esc(w.why)}` : ''}</span></span>
      <button type="button" class="chip memo-once" ${act({ type: 'pref_once', id: w.id }, 'Just this once')}>Just this once</button></div>
      ${trips ? `<p class="memo-also">${w.trips.length === 1 ? '1 more trip' : `${w.trips.length} more trips`} updated too</p><ul class="memo-trips">${trips}</ul>` : ''}
    </div>`;
};

// Eine Vorliebe, die es nicht mehr gibt (vergessen oder "nur diesmal"), verliert im Verlauf ihren Knopf.
function syncMemory() {
  const ids = new Set(memory.list.map((p) => p.id));
  $('thread').querySelectorAll('.w-memo[data-pref]').forEach((n) => n.classList.toggle('is-gone', !ids.has(n.dataset.pref)));
}

// Fuß der Schiene. Zeichnet nur bei Änderung neu, damit Fokus und Hover den Zwei-Sekunden-Takt überstehen. Nur neue Pillen bewegen sich.
function renderPrefs(list) {
  if (!Array.isArray(list)) return;
  if (!$('prefs')) { // die Liste im Fuß der Schiene ist ausgebaut (sie lebt in den Einstellungen): nur das Gedächtnis-Widget im Chat folgt dem Stand
    memory.list = list;
    memory.known = new Set(list.map((p) => p.id));
    return void syncMemory();
  }
  const fresh = new Set(memory.known ? list.filter((p) => !memory.known.has(p.id)).map((p) => p.id) : []);
  memory.list = list;
  memory.known = new Set(list.map((p) => p.id));
  const key = JSON.stringify(list.map((p) => [p.id, p.text, p.why]));
  if (key !== memory.key) {
    memory.key = key;
    const el = $('prefs');
    const n = list.length;
    el.innerHTML = `<div class="prefs-head"><h2>As always</h2>${n ? `<span class="rail-count">${n} remembered</span>` : ''}</div>${n
      ? `<ul class="prefs-list">${list.map((p) => `<li class="pref${fresh.has(p.id) ? ' is-new' : ''}" title="${esc([p.from && `Said on: ${p.from}`, p.why && `Reason: ${p.why}`].filter(Boolean).join('. '))}"><span>${esc(cap(p.text))}</span><button type="button" class="pref-del" data-forget="${esc(p.id)}" aria-label="Forget: ${esc(p.text)}">${I.x(12)}</button></li>`).join('')}</ul>`
      : '<p class="prefs-empty">Tell Orca once what always applies to you. It shows up here and applies to every trip.</p>'}`;
    el.hidden = !n;
  }
  syncMemory();
}

$('prefs')?.addEventListener('click', async (ev) => {
  const b = ev.target.closest('[data-forget]');
  if (!b || b.disabled) return;
  b.disabled = true;
  b.closest('.pref').classList.add('is-leaving');
  try {
    renderPrefs((await deletePreference(b.dataset.forget)).preferences);
  } catch (err) {
    console.warn(`Preference not deleted: ${err.message}`);
    memory.key = null; // Liste beim nächsten Takt neu zeichnen
  }
  tick(); // Fahrten, die an der Vorliebe hingen, sind neu gewählt
});
// Im Gedächtnis-Widget: Sprung zu einer Fahrt, die gleich mit angepasst wurde.
$('thread').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-open]');
  if (b && !state.busy) select(b.dataset.open);
});

// ---------- Fahrtbeleg von selbst ----------
// Nach der Rückgabe (Strg+Umschalt+R als Demo-Auslöser oder der Satz "Auto ist zurück") meldet sich Orca mit dem Buchungsbeleg.
// Der Beleg ist ehrlich benannt: keine Rechnung von SIXT. Endbetrag, gefahrene Kilometer und Rückgabezeit kennt die App nicht.
import { demoReturned } from './api.js';

const RECEIPT = svg('<path d="M6.500 3.500h11v17l-2.200-1.500-1.800 1.500-1.500-1.500-1.500 1.500-1.800-1.500-2.200 1.500Z"/><path d="M9.500 8.500h5M9.500 12.500h5"/>', 14);
const SAVE = svg('<path d="M12 4v11M7.500 10.500 12 15l4.500-4.500M5 19.500h14"/>', 16, 2.2);
const fmtYear = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
const stamp = (sec) => `${fmtYear.format(new Date(sec * 1000))}, ${fmtTime.format(new Date(sec * 1000))}`;

W.receipt = (w) => {
  const [kst, ...kstName] = String(w.cost_center || '').split(' ');
  const oneDay = w.pickup.slice(0, 10) === w.return.slice(0, 10);
  const period = oneDay ? `${fmtShort.format(date(w.pickup))}, ${fmtTime.format(date(w.pickup))} to ${fmtTime.format(date(w.return))}` : `${when(w.pickup)} to ${when(w.return)}`;
  let group = '';
  const lines = (w.lines || []).map((l) => {
    const head = l.group && l.group !== group ? `<tr class="rc-group"><th scope="rowgroup" colspan="2">${esc(l.group)}</th></tr>` : '';
    group = l.group || group;
    return `${head}<tr><th scope="row">${esc(l.label)}</th><td>${eur.format(l.amount)}</td></tr>`;
  }).join('');
  const a = w.approval || {};
  const ok = a.by === 'orca' ? `Booked under ${esc(a.who)}'s booking mandate` : `Approved by ${esc(a.who)}`;
  const adj = w.adjustments || [];
  const changes = adj.length
    ? `${adj.map((x) => `<span class="rc-adj"><span>${esc(x.text)}</span>${x.delta != null ? `<b>${esc(deltaText(Number(x.delta)))}</b>` : ''}</span>`).join('')}<small>No new approval needed, ${esc(a.who)} was notified (tolerance ${esc(eurFlat(w.tolerance))}).</small>`
    : 'Nothing changed since approval';
  const over = w.trip_km != null && w.included_km != null ? w.trip_km - w.included_km : 0;
  const route = `${w.trip_km != null ? `Planned about ${esc(w.trip_km)} km` : 'Distance unknown'}${w.included_km != null ? `, ${esc(w.included_km)} km included` : w.mileage ? `, ${esc(w.mileage)}` : ''}${over > 0 ? ` <b class="fact-warn">${esc(over)} km over</b>` : ''}<small>Estimate from the plan. The kilometers driven appear on the SIXT invoice.</small>`;
  const row = (icon, label, value) => `<div>${icon}<dt>${label}</dt><dd>${value}</dd></div>`;
  return `<div class="widget w-receipt" role="group" aria-label="Booking receipt">
      <div class="w-head"><span class="w-title">Booking receipt, not a SIXT invoice</span><span class="w-meta">Issued ${esc(fmtYear.format(new Date(w.issued_at * 1000)))}</span></div>
      <p class="rc-what"><b>${esc(w.event)}</b><span>${esc(w.traveler)} · ${esc(w.company)}</span><span>${esc(w.car)} · ${esc(period)} · ${esc(w.station)}</span></p>
      <dl class="stats is-fit rc-keys">
        <div><dt>Cost center</dt><dd>${esc(kst)}</dd><dd class="rc-sub">${esc(kstName.join(' '))}${w.project ? ` · ${esc(w.project)}` : ''}</dd></div>
        <div><dt>Reservation</dt><dd>${esc(w.reservation || 'pending')}</dd><dd class="rc-sub">${w.real ? 'Real test reservation, SIXT stage' : 'Simulated number'}</dd></div>
        <div><dt>Agreed</dt><dd>${eur.format(w.total)}</dd><dd class="rc-sub">${esc(w.days)} ${w.days === 1 ? 'day' : 'days'}, billed to the company</dd></div>
      </dl>
      <table class="rc-lines"><caption class="sr-only">Price lines</caption><tbody>${lines}</tbody><tfoot><tr><th scope="row">Agreed price</th><td>${eur.format(w.total)}</td></tr></tfoot></table>
      <dl class="rc-trail">
        ${row(I.check(15, 2.6), 'Approval', `${ok}${a.at ? `<small>${esc(stamp(a.at))}</small>` : ''}${a.comment ? `<small>Comment: "${esc(a.comment)}"</small>` : ''}${a.note ? `<small>Reason: ${esc(a.note)}</small>` : ''}${w.approved_total != null ? `<small>${eur.format(w.approved_total)} was approved, SIXT confirmed ${eur.format(w.total)}.</small>` : ''}`)}
        ${row(I.back(15), 'After approval', changes)}
        ${row(ICO.road, 'Distance', route)}
      </dl>
      <div class="rc-foot"><button type="button" class="chip rc-print" data-print>${SAVE}Save as PDF</button></div>
      <p class="w-note">The final amount, kilometers driven and return time only appear on the SIXT invoice. ${w.lines_real ? 'The price lines are the SIXT price breakdown for this booking.' : 'The price lines are calculated from the booking items.'}${w.real ? ' Test reservation: nothing is charged.' : ''}</p>
    </div>`;
};

// "Als PDF": die Druckansicht des Browsers zeigt nur den Beleg (Kopie in #print-root, alles andere blendet styles.css beim Drucken aus).
$('thread').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-print]');
  if (!b) return;
  let root = $('print-root');
  if (!root) {
    root = document.createElement('div');
    root.id = 'print-root';
    document.body.append(root);
  }
  root.replaceChildren(b.closest('.widget').cloneNode(true));
  window.print();
});
window.addEventListener('afterprint', () => $('print-root')?.replaceChildren());

// Strg+Umschalt+R: das Auto ist zurück (Demo). Gilt für die offene Fahrt, wenn sie reserviert ist, sonst für die nächste reservierte.
document.addEventListener('keydown', (ev) => {
  if (ev.ctrlKey && ev.shiftKey && ev.key.toLowerCase() === 'r') {
    ev.preventDefault();
    demoReturned(state.selected).then(tick).catch((err) => console.warn(`Return not triggered: ${err.message}`));
  }
});

// ---------- Schalter-Check ----------
// Am Schalter wird ein anderes Auto oder ein Aufpreis angeboten: oben das Urteil (aus Code-Regeln, nie vom Modell) und ein Satz zum Vorlesen,
// darunter gebucht gegen angeboten in zwei Spalten. Was am angebotenen Auto schlechter ist, trägt den Warnton, was besser ist, Grün.
W.compare = (w) => {
  const head = (x, label) => `<th scope="col"><span class="cmp-col">${esc(label)}</span><span class="policy-car${x.image ? '' : ' is-noimg'}">${x.image ? `<img src="${esc(x.image)}" alt="">` : I.car(28)}</span><span class="cmp-name">${esc(x.title)}</span>${x.sub ? `<span class="cmp-sub">${esc(x.sub)}</span>` : ''}</th>`;
  const mark = { worse: I.alert(14), better: I.check(14, 3) };
  const rows = (w.rows || []).map((r) => `<tr><th scope="row">${esc(r.label)}</th><td>${esc(r.booked)}</td><td${r.flag ? ` class="is-${esc(r.flag)}"` : ''}><span class="cmp-val">${mark[r.flag] || ''}<span>${esc(r.offered)}</span></span>${r.hint ? `<small>${esc(r.hint)}</small>` : ''}</td></tr>`).join('');
  // Die empfohlene Antwort steht vorn und ist schwarz, die andere bleibt als ruhige Pille daneben.
  const button = (x, lead) => `<button type="button" class="${lead ? 'w-action' : 'chip'}" ${act(x.action, x.label)}>${esc(x.label)}</button>`;
  const acts = w.ok ? `${button(w.take, true)}${button(w.keep, false)}` : `${button(w.keep, true)}${button(w.take, false)}`;
  return `<div class="widget w-compare is-${w.ok ? 'ok' : 'no'}" role="group" aria-label="Counter check">
      <div class="cmp-top"><span class="status-ico">${w.ok ? I.check(20) : I.x(20)}</span><p class="verdict">${esc(w.verdict)}</p></div>
      <div class="cmp-say"><span class="row-sub">Read this out at the counter</span><p>"${esc(w.say)}"</p></div>
      <div class="cmp-acts">${acts}</div>
      ${(w.notes || []).map((n) => `<p class="cmp-hint">${I.alert(16)}<span>${esc(n)}</span></p>`).join('')}
      <table class="cmp"><caption class="sr-only">${esc(w.booked_label)} versus offered</caption>
        <thead><tr><td></td>${head(w.booked, w.booked_label)}${head(w.offered, 'Offered')}</tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="w-note">${w.in_slot === false ? 'The offered car\'s data comes from real SIXT offers for a different day.' : `The offered car's data comes from SIXT offers at ${esc(w.station)} for your period.`} The car at the counter may differ in equipment. The verdict follows fixed rules: your needs, the company rules, the price.</p>
    </div>`;
};

// ---------- Versteckte Demo-Steuerung und Sprungmarken ----------
// Strg+Umschalt+F: Flug fällt aus. Der Agent plant die betroffene Fahrt um und meldet sich von selbst im Chat.
import { demoFlightCancelled, demoNextSignal, markSeen } from './api.js';
document.addEventListener('keydown', (ev) => {
  if (ev.ctrlKey && ev.shiftKey && ev.key.toLowerCase() === 'f') {
    ev.preventDefault();
    demoFlightCancelled().then(tick).catch((err) => console.warn(`Flight cancellation not triggered: ${err.message}`));
  }
  // Strg+Umschalt+M: das nächste Demo-Signal (Mail, Slack) kommt herein, die Engine ordnet es einer Fahrt zu
  if (ev.ctrlKey && ev.shiftKey && ev.key.toLowerCase() === 'm') {
    ev.preventDefault();
    demoNextSignal().then((s) => console.info(`Signal: ${s.source} ${s.title}`)).catch((err) => console.warn(`No demo signal: ${err.message}`));
  }
});
// #case-id in der Adresse öffnet die Fahrt, auch ohne Neuladen
window.addEventListener('hashchange', () => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id && id !== state.selected && state.cases.some((c) => c.id === id && c.status !== 'linked')) select(id);
});

init();

// ---------- Ad-hoc: Buchung ohne Termin ----------
$('new-case').addEventListener('click', async () => {
  if (state.busy) return;
  const d = await createCase();
  state.cases = [summaryOf(d), ...state.cases];
  await select(d.id);
  $('message').focus();
});
const summaryOf = (d) => Object.fromEntries(Object.entries(d).filter(([k]) => !['event', 'booking', 'messages', 'approval', 'employee'].includes(k)));

// ---------- Entscheidungs-Stapel ----------
// Statt jede Fahrt einzeln zu öffnen: ein Stapel mit genau den Fragen, die Orca nicht selbst entscheiden darf, quer über alle Fahrten.
// Eine Karte, ein Tipp. Die Antwort läuft über dieselbe Aktion wie der Chip im Chat (sendAction) und steht danach im Chat der Fahrt.
// Rechts steht die Buchung der Fahrt, um die es gerade geht. Nach der letzten Karte bucht ein Knopf alle fertigen Fahrten.
// Einstieg: der Eintrag ganz oben in der Schiene. Beim Start steht der Stapel in der Mitte, solange die Adresse keine Fahrt nennt.
import { loadDecisions, checkoutAll } from './api.js';

const STACK_HASH = 'stapel';
const STACK_ICON = svg('<rect x="4" y="10" width="16" height="10" rx="2.5"/><path d="M6.5 6.800h11M9 3.600h6"/>', 15);
const CHAT_ICON = svg('<path d="M5 5.500h14a1.500 1.500 0 0 1 1.500 1.500v8a1.500 1.500 0 0 1-1.500 1.500h-6.500L8 20v-3.500H5A1.500 1.500 0 0 1 3.500 15V7A1.500 1.500 0 0 1 5 5.500Z"/>', 16);
const AVATAR_SMALL = '<img class="avatar" src="/static/orca.svg" alt="" width="24" height="24">';
const DECK_SPRING = 'cubic-bezier(.2, .9, .25, 1)';
const trips = (n, one = '1 trip') => (n === 1 ? one : `${n} trips`);

// Im Stapel geklärte Fahrten tragen in der Schiene einen Haken statt des Autonamens. Sonst bleibt die Zeile, wie sie war.
function stackReady(c) {
  return c.status === 'open' && !c.open_questions && !!c.car && (stack.open || stack.ready.has(c.id));
}
function stackFresh(id) {
  return performance.now() - (stack.fresh.get(id) ?? -1e9) < 1200;
}
// Der Stapel hält die Mitte: er ist offen, oder die Adresse nennt ihn und die Vorschläge werden noch gebaut.
function stackHolds() {
  return stack.open || (location.hash.slice(1) === 'stapel' && state.cases.some((c) => c.status === 'preparing'));
}
// Was die Mitte zeigt: eine Karte, das Warten auf die letzten Antworten, die Summe, das Ergebnis nach dem Buchen oder nichts.
function stackMode() {
  return stack.booked ? 'booked' : stack.items.length ? 'card' : stack.sending ? 'wait' : stack.data?.ready.count ? 'sum' : 'none';
}

// Eintrag ganz oben in der Schiene: wie eine Fahrt gebaut, statt des Datums steht die Zahl der offenen Entscheidungen.
function stackRow() {
  const d = stack.data;
  if (!d) return '';
  const n = stack.items.length;
  const mode = stackMode();
  if (mode === 'none' || (mode !== 'card' && !stack.open && d.ready.count < 2)) return '';
  const head = (num, word) => `<span class="case-date">${STACK_ICON}<span class="case-day num">${num}</span><span class="case-month">${word}</span></span>`;
  const row = (date, title, place, line) => `<button type="button" class="case case-stack" data-stack>${date}<span class="case-body"><span class="case-title">${title}</span><span class="case-place">${place}</span><span class="case-line">${line}</span></span></button>`;
  if (mode === 'booked') return row(head(stack.booked.count, 'today'), stack.booked.count === 1 ? 'Trip booked' : 'Trips booked', 'All in one go', `<span class="tag tag-ready">${I.check(13, 3)}Done</span><span class="case-price">${eur.format(stack.booked.total)}</span>`);
  if (mode === 'card' || mode === 'wait') {
    return row(head(n || stack.sending, 'open'), (n || stack.sending) === 1 ? 'Decision' : 'Decisions', `Then ${d.trips === 1 ? '1 trip is' : `${d.trips} trips are`} ready`,
      `${mode === 'wait' ? `<span class="tag tag-wait">${SPIN}Saving</span>` : '<span class="tag tag-ask"><i></i>One tap per question</span>'}<span class="case-price">${eur.format(d.total)}</span>`);
  }
  return row(head(d.ready.count, 'ready'), d.ready.count === 1 ? 'Trip ready' : 'Trips ready', 'Book all at once',
    `<span class="tag tag-ready">${I.check(13, 3)}Sorted</span><span class="case-price">${eur.format(d.ready.total)}</span>`);
}

// Der Stapel ist gewählt (weiße Karte), die Fahrt der aktuellen Karte ist leise hinterlegt.
function markStackRail(list) {
  list.querySelector('[data-stack]')?.setAttribute('aria-current', stack.open);
  list.querySelectorAll('button.case[data-id]').forEach((b) => b.classList.toggle('is-at', stack.open && b.dataset.id === stack.caseId));
}

function openStack() {
  if (stack.open || state.busy || !stack.data) return;
  stack.open = true;
  stack.card = '';
  stack.side = '';
  stack.done = 0;
  state.selected = null;
  rail.shown = null;
  history.replaceState(null, '', `${location.pathname}${location.search}#${STACK_HASH}`);
  ['chat-empty', 'chat-head', 'thread-scroll', 'composer'].forEach((x) => { $(x).hidden = true; });
  $('stack').hidden = false;
  renderStack('open');
  renderRail();
  $('deck')?.focus({ preventScroll: true }); // Enter und Zahlen gelten ab jetzt der Karte, nicht dem Eintrag in der Schiene
}

function leaveStack() {
  if (!stack.open) return;
  stack.open = false;
  stack.caseId = null;
  stack.booked = null;
  stack.error = '';
  $('stack').hidden = true;
  if (!state.selected) $('chat-empty').hidden = false;
}

function decisionCard(item, step, total) {
  const car = `<span class="dcard-car">${item.image ? `<img src="${esc(item.image)}" alt="">` : I.car(24)}</span>`;
  const answers = item.options.map((o, i) => `<button type="button" class="answer${i === item.recommended ? ' is-rec' : ''}" data-i="${i}"><span class="key" aria-hidden="true">${i + 1}</span><span>${esc(o.label)}</span>${o.chat ? `<span class="answer-chat" title="Opens the trip chat">${CHAT_ICON}<span class="sr-only">, opens the trip chat</span></span>` : ''}${i === item.recommended ? '<span class="key key-enter" aria-hidden="true">Enter</span>' : ''}</button>`).join('');
  return `<article class="dcard" data-case="${esc(item.case_id)}" data-rec="${item.recommended}" aria-label="${esc(item.label)}, ${esc(item.title)}">
    <header class="dcard-head">${car}<span class="dcard-trip"><span class="dcard-title">${esc(item.title)}</span><span class="dcard-meta">${esc(fmtShort.format(date(item.start)))} · ${esc(item.car)}</span></span><span class="dcard-step">${step} of ${total}</span></header>
    <div class="dcard-body"><h3 class="dcard-q">${esc(item.text)}</h3>${item.advice ? `<p class="dcard-advice">${AVATAR_SMALL}<span>${esc(item.advice)}</span></p>` : ''}<div class="answers" role="group" aria-label="Choose an answer">${answers}</div></div>
  </article>`;
}

// Nach der letzten Karte: Summe und der eine verbindliche Knopf. Nach dem Buchen: was jetzt wo liegt.
function sumCard() {
  const who = state.employee?.approver || 'your manager';
  if (stack.booked) {
    const rows = stack.booked.booked.map((x) => state.cases.find((c) => c.id === x.id) || x);
    const ok = rows.filter((c) => c.status === 'approved').length;
    const wait = rows.filter((c) => c.status === 'pending').length;
    const text = !wait && ok ? `${ok === 1 ? 'The car is' : 'All cars are'} reserved, billed to the company.`
      : ok ? `${trips(ok)} ${ok === 1 ? 'is' : 'are'} already reserved, ${wait === 1 ? '1 is' : `${wait} are`} waiting for approval from ${esc(who)}.`
        : `Approval is now with ${esc(who)}. I will post in each trip's chat once it is decided. Billed to the company.`;
    return `<article class="dcard dcard-sum"><div class="dcard-body">
      <div class="check">${I.check(16)}<span>${trips(rows.length)} booked</span></div>
      <p class="sum-lede">${text}</p>
      <div class="total"><span class="total-label">Total</span><span class="total-price num">${eur.format(stack.booked.total)}</span></div>
      ${rows[0] ? `<button type="button" class="btn btn-dark btn-large" data-open="${esc(rows[0].id)}">Open first trip</button>` : ''}
    </div></article>`;
  }
  const r = stack.data.ready;
  return `<article class="dcard dcard-sum"><div class="dcard-body">
    <div class="total"><span class="total-label">Total for ${trips(r.count)}</span><span class="total-price num">${eur.format(r.total)}</span></div>
    <button type="button" class="cta" id="book-all"><span>Book all</span><span class="key" aria-hidden="true">Enter</span></button>
    <p class="b-fine">One click books ${r.count === 1 ? 'the trip' : `all ${r.count} trips`}. Then ${esc(who)} approves, and it is billed to the company.</p>
  </div></article>`;
}

// Neue oberste Karte. how 'next': sie rückt aus dem Stapel nach, sonst blendet sie ein.
// Web Animations wie beim Autowechsel: ein Tipp mitten in der Bewegung setzt dort an, wo die Karte gerade steht.
function setCard(html, how) {
  const deck = $('deck');
  deck.querySelector('.dcard:not(.is-leaving)')?.remove();
  deck.insertAdjacentHTML('beforeend', html);
  stack.shownAt = performance.now();
  if (calm()) return;
  const card = deck.querySelector('.dcard:not(.is-leaving)');
  if (how === 'next') {
    card.animate([{ transform: 'translateY(9px) scale(.965)' }, { transform: 'translateY(0) scale(1)' }], { duration: 520, easing: DECK_SPRING });
    deck.querySelectorAll('.deck-ghost').forEach((g) => {
      const deep = Number(g.dataset.depth) + 1;
      g.animate([{ transform: `translateY(${deep * 9}px) scale(${1 - deep * 0.035})`, opacity: deep > 2 ? 0 : 0.55 }, {}], { duration: 520, easing: DECK_SPRING });
    });
  } else {
    card.animate([{ transform: 'translateY(10px)', opacity: 0 }, { transform: 'translateY(0)', opacity: 1 }], { duration: 320, easing: DECK_SPRING });
  }
}

// Die Karte verlässt den Stapel in Richtung der gewählten Antwort: links liegende Antworten ziehen sie nach links, mittlere nach oben.
function flyOut(card, btn) {
  const quiet = calm();
  const r = card.getBoundingClientRect();
  const b = btn?.getBoundingClientRect();
  const dir = b && r.width ? Math.max(-1, Math.min(1, (b.left + b.width / 2 - r.left - r.width / 2) / (r.width / 2))) : 0;
  const cs = getComputedStyle(card);
  const from = { transform: cs.transform === 'none' ? 'translate(0, 0) rotate(0deg) scale(1)' : cs.transform, opacity: cs.opacity };
  card.getAnimations().forEach((a) => a.cancel());
  card.classList.add('is-leaving');
  card.inert = true;
  const to = quiet ? { opacity: 0 } : { transform: `translate(${Math.round(dir * 48)}%, ${Math.round(-8 - (1 - Math.abs(dir)) * 26)}%) rotate(${(dir * 5).toFixed(1)}deg) scale(.96)`, opacity: 0 };
  // Die Karte bleibt im ersten Drittel deckend und blendet erst im Flug aus, so liest man kurz noch, was gewählt wurde.
  card.animate(quiet ? [from, to] : [from, { opacity: 1, offset: 0.35 }, to], { duration: quiet ? 160 : 400, easing: 'cubic-bezier(.4, 0, .9, .6)', fill: 'forwards' }).finished.then(() => card.remove(), () => card.remove());
}

function renderStack(how = '') {
  const d = stack.data;
  const mode = stackMode();
  if (!stack.open || !d || mode === 'none') return;
  if (!$('deck')) {
    $('stack').innerHTML = `<div class="stack-in"><header class="stack-head"><h2 id="stack-title"></h2><p class="stack-sub" id="stack-sub"></p></header>
      <div class="deck" id="deck" tabindex="-1" aria-live="polite"><i class="deck-ghost" data-depth="2"></i><i class="deck-ghost" data-depth="1"></i></div>
      <div class="stack-foot" id="stack-foot"></div></div>`;
  }
  const item = stack.items[0];
  const total = stack.done + stack.items.length;
  const who = state.employee?.approver || 'your manager';
  const asking = mode === 'card' || mode === 'wait';
  const title = mode === 'booked' ? `${trips(stack.booked.count)} booked`
    : asking ? `${total === 1 ? '1 decision' : `${total} decisions`}, then ${d.trips === 1 ? '1 trip is' : `${d.trips} trips are`} ready`
      : `${trips(d.ready.count)} ready`;
  const prep = d.preparing ? `<span class="stack-prep">${SPIN}${d.preparing === 1 ? '1 proposal is' : `${d.preparing} proposals are`} still being built</span>` : '';
  const sub = (mode === 'booked' ? `<span>Waiting for approval from ${esc(who)}.</span>`
    : asking ? `<span>Orca has prepared the rest.</span>${prep}`
      : '<span>All sorted.</span>')
    + (stack.error ? `<span class="stack-error" role="alert">${esc(stack.error)}</span>` : '');
  if ($('stack-title').textContent !== title) $('stack-title').textContent = title;
  if ($('stack-sub').innerHTML !== sub) $('stack-sub').innerHTML = sub;
  $('deck').dataset.more = mode === 'card' ? Math.min(2, stack.items.length) : mode === 'wait' ? 1 : 0;

  const key = mode === 'card' ? JSON.stringify([item.case_id, item.key, item.text, item.advice, item.image, item.car, item.options.map((o) => o.label)])
    : mode === 'booked' ? `booked:${stack.booked.booked.map((x) => state.cases.find((c) => c.id === x.id)?.status).join()}` : `${mode}:${d.ready.count}:${d.ready.total}`;
  if (key !== stack.card) {
    stack.card = key;
    setCard(mode === 'card' ? decisionCard(item, stack.done + 1, total)
      : mode === 'wait' ? '<article class="dcard dcard-wait"><div class="dcard-body"><div class="live-now" role="status"><span class="typing" aria-hidden="true"></span><span id="stack-wait"></span></div></div></article>'
        : sumCard(), how);
  } else if (mode === 'card') {
    const step = $('deck').querySelector('.dcard:not(.is-leaving) .dcard-step');
    if (step) step.textContent = `${stack.done + 1} of ${total}`;
  }
  if ($('stack-wait')) $('stack-wait').textContent = stackWaitText();
  const foot = mode === 'card'
    ? `<button type="button" class="btn btn-text stack-chat" data-open="${esc(item.case_id)}">${CHAT_ICON}Open trip in chat</button>`
    : '';
  if ($('stack-foot').innerHTML !== foot) $('stack-foot').innerHTML = foot;
  if (mode === 'card') stackBooking(item.case_id);
  else if (mode !== 'wait') stackSide();
}

// Rechte Spalte während einer Karte: die Buchung genau dieser Fahrt.
async function stackBooking(id) {
  if (stack.caseId !== id) {
    stack.caseId = id;
    stack.side = '';
    markStackRail($('list'));
  }
  if (state.detail?.id === id) return renderBooking();
  const d = await loadCase(id).catch(() => null);
  if (!d || !stack.open || stack.caseId !== id) return;
  if (state.detail?.id === id && state.detail.seq >= d.seq) return; // inzwischen kam schon der Stand nach einer Antwort
  state.detail = d;
  renderBooking();
}

// Rechte Spalte am Ende: die Fahrten, die der Knopf bucht, danach mit ihrem Stand.
function stackSide() {
  const booked = stack.booked;
  const rows = booked ? booked.booked.map((x) => state.cases.find((c) => c.id === x.id) || x) : stack.data.ready.cases;
  const tag = (c) => (c.status === 'pending' ? `<span class="sum-tag is-wait">${I.clock(13)}Awaiting approval</span>`
    : c.status === 'approved' ? `<span class="sum-tag is-done">${I.check(13, 3)}Reserved</span>`
      : c.status === 'declined' ? `<span class="sum-tag is-no">${I.x(13)}Declined</span>` : `<span class="sum-tag">${I.check(13, 3)}Done</span>`);
  const html = `<div class="sum-panel"><header class="sum-head"><h2>${booked ? 'Booked' : 'Ready to book'}</h2><p class="num">${trips(rows.length)}</p></header>
    <ul class="sum-list">${rows.map((c) => `<li><button type="button" class="sum-row" data-open="${esc(c.id)}"><span class="dcard-car">${c.image ? `<img src="${esc(c.image)}" alt="">` : I.car(24)}</span><span class="dcard-trip"><span class="dcard-title">${esc(c.title)}</span><span class="dcard-meta">${esc(fmtShort.format(date(c.start)))} · ${esc(c.car || '')}</span>${tag(c)}</span><span class="sum-price">${c.price_total != null ? eur.format(c.price_total) : ''}</span></button></li>`).join('')}</ul></div>`;
  if (html === stack.side && $('booking').querySelector('.sum-panel')) return;
  stack.side = html;
  stack.caseId = null;
  state.detail = null;
  state.shown = null;
  tween(null);
  $('booking').classList.remove('is-open');
  $('booking').innerHTML = html;
  markStackRail($('list'));
}

// Antwort vom Server: Schiene und Buchung rechts zeigen den neuen Stand, eine eben geklärte Fahrt bekommt ihren Haken.
function stackApplied(d) {
  const i = state.cases.findIndex((c) => c.id === d.id);
  if (i >= 0) {
    if (!d.open_questions && d.status === 'open') {
      stack.ready.add(d.id);
      if (state.cases[i].open_questions) stack.fresh.set(d.id, performance.now());
    }
    state.cases[i] = { ...state.cases[i], ...Object.fromEntries(Object.keys(state.cases[i]).map((k) => [k, d[k]])) };
  }
  renderRail();
  // Während die letzten Antworten noch laufen, zeigt die Spalte rechts jeweils die Fahrt, deren Antwort gerade angekommen ist.
  if (stack.open && (stack.caseId === d.id || stackMode() === 'wait')) {
    stack.caseId = d.id;
    state.detail = d;
    renderBooking();
    markStackRail($('list'));
  }
}
function stackWaitText() {
  return stack.sending > 1 ? `Orca is saving your answers, ${stack.sending} to go` : 'Orca is saving your last answer';
}

// Ein Tipp: die Karte gleitet sofort weg und die nächste rückt nach. Gesendet wird der Reihe nach im Hintergrund,
// nichts sperrt die nächste Antwort. Kommt eine Antwort nicht an, liegt die Frage nach dem Abgleich wieder im Stapel.
function pickAnswer(i) {
  const item = stack.items[0];
  const opt = item?.options[i];
  const card = $('deck')?.querySelector('.dcard:not(.is-leaving)');
  if (!opt || !card || card.dataset.case !== item.case_id || stack.busy) return;
  const btn = card.querySelectorAll('.answer')[i];
  btn?.classList.add('is-picked');
  const id = item.case_id;
  if (opt.chat) { // öffnet nur eine Auswahl (z. B. andere Stationen): die zeigt der Chat der Fahrt, die Frage bleibt offen
    select(id).then(() => run(opt.label, () => sendAction(id, opt.action, opt.label)));
    return;
  }
  flyOut(card, btn);
  stack.items = stack.items.slice(1);
  stack.done += 1;
  stack.sending += 1;
  stack.error = '';
  stack.queue = stack.queue.then(() => sendAction(id, opt.action, opt.label)).then(stackApplied, (err) => {
    stack.failed.push({ case_id: id, key: item.key, why: err.message }); // ob die Frage wirklich wieder offen ist, zeigt der Abgleich
  }).finally(() => {
    stack.sending -= 1;
    if ($('stack-wait')) $('stack-wait').textContent = stackWaitText();
    if (!stack.sending) loadStack(true);
  });
  renderStack('next');
  renderRail();
}

async function bookAll(btn) {
  if (stack.busy || stack.sending || btn.classList.contains('is-busy')) return;
  stack.busy = true;
  btn.classList.add('is-busy');
  btn.setAttribute('aria-busy', 'true');
  btn.innerHTML = `${SPIN}<span>Booking</span>`;
  try {
    const res = await checkoutAll();
    if (!res.count) throw new Error('No trip is ready to book right now');
    res.booked.forEach((s) => {
      const i = state.cases.findIndex((c) => c.id === s.id);
      if (i >= 0) state.cases[i] = { ...state.cases[i], ...s };
    });
    stack.booked = res;
    stack.error = '';
  } catch (err) {
    stack.error = `Booking did not work: ${err.message}.`;
    stack.card = '';
  }
  stack.busy = false;
  await loadStack(true);
  renderStack();
  renderRail();
}

// Stand vom Server holen: beim Start, wenn sich an den Fahrten etwas geändert hat, und nach jeder Antwort.
// Solange Antworten unterwegs sind, gilt der Stand im Browser, sonst sprängen beantwortete Karten zurück.
async function loadStack(force = false) {
  if (stack.sending || stack.busy) return;
  const sig = state.cases.map((c) => `${c.id}:${c.status}:${c.seq}:${c.open_questions}`).join('|');
  if (!force && stack.data && sig === stack.sig) return;
  let data;
  try {
    data = await loadDecisions();
  } catch {
    return; // der Stapel ist ein Zusatz: ohne ihn bleiben die Fahrten einzeln bedienbar
  }
  if (stack.sending || stack.busy) return;
  stack.sig = sig;
  stack.data = data;
  stack.items = data.decisions;
  const back = stack.failed.filter((f) => stack.items.some((x) => x.case_id === f.case_id && x.key === f.key));
  stack.failed = [];
  if (back.length) {
    stack.done = Math.max(0, stack.done - back.length);
    stack.error = `An answer did not go through (${back[0].why}). The question is back in the stack.`;
  }
  data.ready.cases.forEach((c) => stack.open && stack.ready.add(c.id));
  const hash = decodeURIComponent(location.hash.slice(1));
  const named = state.cases.some((c) => c.id === hash && c.status !== 'linked');
  if (stack.open && stackMode() === 'none') leaveStack(); // nichts mehr zu entscheiden und nichts zu buchen
  renderStack();
  renderRail();
}

// Im Zwei-Sekunden-Takt (tick): Stapel abgleichen und die Buchung rechts aktuell halten, falls sie sich anderswo geändert hat.
async function syncStack() {
  await loadStack();
  if (!stack.open || stack.sending) return;
  const mode = stackMode();
  if (mode === 'sum' || mode === 'booked') return renderStack();
  const cur = state.cases.find((c) => c.id === stack.caseId);
  if (cur && state.detail?.id === cur.id && (cur.seq !== state.detail.seq || cur.status !== state.detail.status)) {
    const d = await loadCase(cur.id).catch(() => null);
    if (d && stack.open && !stack.sending && stack.caseId === d.id) {
      state.detail = d;
      renderBooking();
    }
  }
}

$('stack').addEventListener('click', (ev) => {
  const answer = ev.target.closest('.answer');
  if (answer) return pickAnswer(Number(answer.dataset.i));
  const all = ev.target.closest('#book-all');
  if (all) return bookAll(all);
  const open = ev.target.closest('[data-open]');
  if (open) select(open.dataset.open);
});

// In der Buchungsspalte, solange der Stapel offen ist: Tipp auf eine Fahrt, einen offenen Punkt oder den Knopf öffnet die Fahrt.
// Läuft vor dem normalen Klick der Spalte (capture), der eine gewählte Fahrt voraussetzt.
$('booking').addEventListener('click', (ev) => {
  if (!stack.open) return;
  const open = ev.target.closest('[data-open]');
  const ask = ev.target.closest('[data-ask]');
  const cta = ev.target.closest('#cta');
  if (!open && !ask && !cta) return;
  ev.stopPropagation();
  const id = open ? open.dataset.open : state.detail?.id;
  if (!id || cta?.disabled) return;
  select(id).then(() => {
    if (ask) $('message').focus();
    else if (cta && !$('cta')?.disabled) $('cta')?.click();
  });
}, true);

// Tastatur: Enter nimmt die Empfehlung (am Ende: alle buchen), 1 bis 9 wählen direkt, Pfeiltasten wechseln die Antwort.
// Gehaltene Tasten zählen nicht, damit Enter nicht durch den ganzen Stapel läuft.
document.addEventListener('keydown', (ev) => {
  if (!stack.open || state.role !== 'lena' || $('workspace').hidden || ev.altKey || ev.ctrlKey || ev.metaKey || ev.defaultPrevented) return;
  const t = ev.target instanceof Element ? ev.target : document.body;
  if (t.closest('input, textarea, select, [contenteditable]')) return;
  const card = $('deck')?.querySelector('.dcard:not(.is-leaving)');
  if (!card) return;
  const answers = [...card.querySelectorAll('.answer')];
  const on = t.closest('.answer');
  const other = !on && t.closest('button, a, summary'); // Enter auf einem anderen Knopf gehört diesem Knopf
  const rec = Number(card.dataset.rec) || 0;
  if (ev.key === 'Enter') {
    if (other) return;
    ev.preventDefault();
    if (ev.repeat) return;
    if (answers.length) pickAnswer(on ? answers.indexOf(on) : rec);
    else if (performance.now() - stack.shownAt > 500) card.querySelector('#book-all:not(.is-busy)')?.click();
    return;
  }
  if (/^[1-9]$/.test(ev.key) && answers[ev.key - 1]) {
    ev.preventDefault();
    if (!ev.repeat) pickAnswer(ev.key - 1);
    return;
  }
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key];
  if (!step || !answers.length || other) return;
  ev.preventDefault();
  answers[((on ? answers.indexOf(on) : rec) + step + answers.length) % answers.length].focus();
});

// Fehlt ein Fahrzeugbild, steht in der Miniatur ein Auto-Icon statt eines kaputten Bildes.
[$('stack'), $('booking')].forEach((el) => el.addEventListener('error', (ev) => {
  const box = ev.target instanceof HTMLImageElement ? ev.target.closest('.dcard-car') : null;
  if (box) box.innerHTML = I.car(24);
}, true));

// #stapel in der Adresse öffnet den Stapel, auch ohne Neuladen
window.addEventListener('hashchange', () => {
  // Entscheidungs-Stapel ist abgeschaltet (Experiment), #stapel öffnet nichts mehr
});

// ---------- Einstellungen: Konnektoren ----------
// Echte Logos der Anbieter (Wikimedia Commons, Herkunft in static/logos/QUELLEN.md)
const CONN_LOGO = { calendar: 'google-calendar', mail: 'gmail', sixt: 'sixt', slack: 'slack', microsoft: 'microsoft' };
// Das Sprachmodell (id llm) ist kein fremder Anbieter in der Kachel, sondern Orcas eigenes Gehirn: es trägt das Orca-Zeichen.
const connLogo = (id) => (CONN_LOGO[id] ? `<img src="/static/logos/${CONN_LOGO[id]}.svg" alt="" class="conn-logo conn-logo-${CONN_LOGO[id]}">` : '');
const CONN_STATE = {
  connected: ['Connected', 'is-on'], demo: ['Demo data', 'is-demo'], available: ['Not connected', ''],
  setup: ['Not set up', ''], soon: ['Coming soon', 'is-soon'],
};
const settingsErrors = { setup: 'Google is not set up yet: GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are missing from .env.', access_denied: 'You declined access at Google. Nothing was connected.' };

function connectorTile(c) {
  const [label, cls] = CONN_STATE[c.status] || ['', ''];
  let action = '';
  if (c.status === 'available' && c.connect) action = `<a class="btn btn-line conn-btn" href="${esc(c.connect)}">Connect</a>`;
  else if (c.status === 'connected' && (c.id === 'calendar' || c.id === 'mail')) action = `<button type="button" class="btn btn-quiet-ink conn-btn" data-disconnect="${esc(c.id)}">Disconnect</button>`;
  else if (c.status === 'demo' && c.connect) action = `<a class="btn btn-line conn-btn" href="${esc(c.connect)}">Connect real calendar</a>`;
  return `<article class="conn${c.status === 'soon' ? ' is-soon' : ''}">
    <div class="conn-top"><span class="conn-ico">${connLogo(c.id)}</span><span class="conn-state ${cls}">${c.status === 'connected' ? I.check(13, 3) : ''}${esc(c.label || label)}</span></div>
    <h2 class="conn-name">${esc(c.name)}</h2>${c.account ? `<p class="conn-kind">${esc(c.account)}</p>` : ''}
    <p class="conn-text">${esc(c.text)}</p>
    ${action ? `<div class="conn-foot">${action}</div>` : ''}
  </article>`;
}

// push: der Aufruf kommt von einem Klick und bekommt einen Eintrag im Verlauf. at: Sprungziel bei den Firmenregeln (JUMP). Siehe "Wege".
async function openSettings(section = state.settingsSection || SETTINGS_HOME[state.role] || 'connectors', { push = false, at = state.settingsAt || '' } = {}) {
  state.pendingSettings = false;
  state.settingsSection = section;
  state.settingsAt = '';
  if (!$('disconnected').hidden) state.offline = true; // Startbildschirm ohne Kalender: nach dem Schließen dorthin zurück
  if (!$('approvals').hidden) state.bossScroll = $('approvals').scrollTop; // die Arbeitsliste steht beim Zurückkommen, wo sie war
  const moved = $('settings').hidden || $(`sec-${section}`).hidden; // neuer Ort: oben anfangen
  ['workspace', 'approvals', 'disconnected'].forEach((x) => { $(x).hidden = true; });
  // Die Rolle bleibt im Umschalter markiert, nur leiser (.is-away): die Einstellungen gehören zu ihr, und ein Klick auf sie führt zurück
  document.querySelectorAll('#roles button').forEach((b) => b.setAttribute('aria-selected', b.dataset.role === state.role));
  $('roles').classList.add('is-away');
  moveThumb();
  $('settings').hidden = false;
  $('settings-btn').setAttribute('aria-pressed', 'true');
  $('settings-back-label').textContent = state.offline ? 'Back to start' : BACK_LABEL[state.role];
  go(viewUrl(state.role, section, at), push);
  document.querySelectorAll('#settings-nav button').forEach((b) => (b.dataset.section === section ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')));
  SECTIONS.forEach((s) => { $(`sec-${s}`).hidden = s !== section; });
  if (moved) {
    $('settings').scrollTop = 0;
    protect.note = mandate.note = ''; // Rückmeldungen vom letzten Besuch stehen nicht mehr da
  }
  if (section === 'rules') {
    if (!state.rules) $('rules-lede').textContent = 'Loading company rules';
    try {
      // Schutz und Vollmacht gleich mit holen: so steht die Seite in voller Länge, bevor ein Sprung an seine Stelle scrollt
      [state.rules] = await Promise.all([loadRules(), mandate.tried ? null : refreshMandate(), protect.tried ? null : refreshProtect()]);
    } catch (err) {
      if (!state.rules) {
        $('rules-lede').textContent = `Could not load company rules: ${err.message}. Please reload the page.`;
        return;
      }
    }
    renderRules();
    jump(at, push);
    return;
  }
  if (section === 'habits') {
    // Die Einstellungen kennen keine Rolle: aus der Sicht des Chefs oder von SIXT sagt ein Satz, wessen Gewohnheiten hier stehen.
    const lede = $('sec-habits').querySelector('.lede');
    habits.lede ??= lede.textContent;
    lede.textContent = state.role === 'lena' || !state.employee ? habits.lede : `These are the habits of ${state.employee.name}, the traveler. Anything she tells Orca once applies to all her trips.`;
    habits.note = '';
    renderHabits(); // sofort aus dem letzten Stand, die Liste kommt frisch nach
    habits.key = '';
    await refreshHabits();
    return;
  }
  const err = new URLSearchParams(location.search).get('error') || state.settingsError;
  state.settingsError = null;
  $('settings-error').hidden = !err;
  $('settings-error').textContent = err ? settingsErrors[err] || `Connection interrupted (${err}).` : '';
  const { connectors } = await loadConnectors();
  $('connectors').innerHTML = connectors.map(connectorTile).join('');
}
function closeSettings() {
  if ($('settings').hidden) return;
  $('settings').hidden = true;
  $('settings-btn').setAttribute('aria-pressed', 'false');
  $('roles').classList.remove('is-away');
  if (state.offline) $('disconnected').hidden = false;
}
$('settings-btn').addEventListener('click', () => {
  if ($('settings').hidden) showSettings(undefined, { push: true });
  else leaveSettings();
});
$('connectors').addEventListener('click', async (ev) => {
  const b = ev.target.closest('[data-disconnect]');
  if (!b) return;
  b.disabled = true;
  const { connectors } = await disconnectConnector(b.dataset.disconnect);
  if (b.dataset.disconnect === 'calendar' && !connectors.find((c) => c.id === 'calendar' && c.status === 'demo')) location.href = '/';
  else $('connectors').innerHTML = connectors.map(connectorTile).join('');
});
$('settings-btn').hidden = false;
{
  const q = new URLSearchParams(location.search);
  const sec = q.get('settings') || (q.get('view') === 'rules' ? 'rules' : null); // alter Link ?role=markus&view=rules
  if (SECTIONS.includes(sec)) {
    state.settingsSection = sec;
    state.settingsAt = q.get('at') || ''; // Sprungziel aus der Adresse, z. B. ?settings=rules&at=protect
    state.settingsError = q.get('error');
    state.pendingSettings = true; // setRole öffnet die Seite nach dem Start, damit die Rollenansicht sie nicht überschreibt
    setTimeout(() => { if (state.pendingSettings && !$('disconnected').hidden) openSettings(); }, 1500); // ohne Kalender gibt es kein setRole
  }
}

$('settings-nav').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-section]');
  if (b && b.getAttribute('aria-current') !== 'page') showSettings(b.dataset.section, { push: true });
});

// ---------- Eintrag löschen: erster Klick fragt nach, zweiter löscht ----------
$('list').addEventListener('click', async (ev) => {
  const b = ev.target.closest('.case-del');
  if (!b) return;
  ev.stopPropagation();
  if (!b.classList.contains('is-confirm')) {
    b.classList.add('is-confirm');
    b.setAttribute('aria-label', 'Click again to delete');
    clearTimeout(b._undo);
    b._undo = setTimeout(() => b.classList.remove('is-confirm'), 3000);
    return;
  }
  const id = b.dataset.del;
  b.disabled = true;
  try {
    await deleteCase(id);
  } catch (err) {
    b.disabled = false;
    console.error(err);
    return;
  }
  state.cases = state.cases.filter((c) => c.id !== id);
  if (state.selected === id) {
    state.selected = null;
    state.detail = null;
    $('chat-empty').hidden = false;
    ['chat-head', 'thread-scroll', 'composer'].forEach((x) => { $(x).hidden = true; });
    $('booking').innerHTML = '';
    $('workspace').classList.add('no-booking'); // ohne gewählte Fahrt gibt es rechts nichts zu zeigen
    state.shown = null;
    history.replaceState(null, '', `${location.pathname}${location.search}`);
  }
  renderRail();
  tick(); // wählt, wenn nichts ausgewählt ist, die nächste Fahrt
});

// ---------- Spracheingabe (wie Wispr Flow): halten und sprechen, oder einmal klicken und mit erneutem Klick beenden ----------
// Nutzt die Spracherkennung des Browsers (Chrome, Safari). Der Text erscheint live im Eingabefeld, gesendet wird mit Enter.
{
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $('mic');
  if (!SR) {
    mic.hidden = true;
  } else {
    let rec = null;
    let base = '';
    let downAt = 0;
    const live = (on) => {
      mic.classList.toggle('is-live', on);
      mic.setAttribute('aria-pressed', String(on));
      $('composer').classList.toggle('is-listening', on);
    };
    const start = () => {
      if (rec || input.disabled) return;
      rec = new SR();
      rec.lang = 'en-GB';
      rec.interimResults = true;
      rec.continuous = true;
      base = input.value.trim() ? `${input.value.trim()} ` : '';
      rec.onresult = (e) => {
        input.value = base + [...e.results].map((r) => r[0].transcript).join('').trim();
        input.dispatchEvent(new Event('input')); // Höhe und Senden-Knopf wie beim Tippen aktualisieren
      };
      rec.onerror = (e) => {
        if (e.error === 'not-allowed' || e.error === 'service-not-allowed') input.placeholder = 'The microphone is blocked. Allow it in the address bar.';
      };
      rec.onend = () => {
        rec = null;
        live(false);
        input.focus();
      };
      try {
        rec.start();
        live(true);
      } catch {
        rec = null;
      }
    };
    const stop = () => rec?.stop();
    mic.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      downAt = Date.now();
      if (rec) stop();
      else start();
    });
    mic.addEventListener('pointerup', () => {
      if (rec && Date.now() - downAt > 400) stop(); // gehalten: Loslassen beendet die Aufnahme
    });
    mic.addEventListener('keydown', (e) => {
      if (e.key !== ' ' && e.key !== 'Enter') return;
      e.preventDefault();
      if (rec) stop();
      else start();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') stop();
    });
  }
}

// ---------- Live-Reload in der Entwicklung ----------
// Ändert jemand Dateien in static/ (z. B. nach einem Pull), lädt die Seite neu. Der Login bleibt erhalten (Sessions im Server gesichert).
// Abschalten vor der Demo: ORCA_LIVE_RELOAD=0 in der .env.
{
  let seen = null;
  setInterval(async () => {
    const r = await devVersion();
    if (!r?.v) return;
    if (seen && r.v !== seen && !state.busy && document.activeElement?.id !== 'message') location.reload();
    else seen = r.v;
  }, 1500);
}

// ---------- Schiene einklappen ----------
// Auf Klick wird die Fahrten-Leiste schmal: nur noch Datum je Fahrt. Die Wahl bleibt im Browser gespeichert.
{
  const ws = $('workspace');
  const btn = $('rail-toggle');
  const set = (compact) => {
    ws.classList.toggle('is-compact', compact);
    btn.setAttribute('aria-expanded', String(!compact));
    const label = compact ? 'Expand sidebar' : 'Collapse sidebar';
    btn.setAttribute('aria-label', label);
    btn.title = label;
  };
  try { set(localStorage.getItem('orca-rail') === 'compact'); } catch { set(false); }
  btn.addEventListener('click', () => {
    const compact = !ws.classList.contains('is-compact');
    set(compact);
    try { localStorage.setItem('orca-rail', compact ? 'compact' : 'full'); } catch { /* ohne Speicher gilt die Wahl nur bis zum Neuladen */ }
  });
  // Eingeklappt zeigt ein Tooltip den Termin der Fahrt
  $('list').addEventListener('pointerover', (ev) => {
    const c = ev.target.closest('button.case');
    if (c && !c.title) c.title = c.querySelector('.case-title')?.textContent || '';
  });
}
