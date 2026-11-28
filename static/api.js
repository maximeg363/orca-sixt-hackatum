// Datenschicht: spricht mit dem Backend, kennt kein DOM.
// Eine neue UI importiert nur diese Funktionen.

export const connectUrl = '/auth/google';
export const logoutUrl = '/auth/logout';

async function json(url, options) {
  // Timeout, damit eine hängende Anfrage die Oberfläche nicht dauerhaft blockiert
  const r = await fetch(url, { ...options, signal: AbortSignal.timeout(60000) });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(body.detail || `Anfrage fehlgeschlagen (${r.status})`);
    err.status = r.status;
    throw err;
  }
  return body;
}
const post = (url, data) => json(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data ?? {}) });

// { connected: false } oder { connected: true, source: 'google' | 'demo', events: [...] }. Wirft bei Serverfehlern.
export async function loadEvents() {
  const r = await fetch('/api/events');
  if (r.status === 401) return { connected: false };
  if (!r.ok) throw new Error(`Termine konnten nicht geladen werden (${r.status})`);
  const { source, events } = await r.json();
  return { connected: true, source, events };
}

// Jeder Termin hat e.trip = { kind: 'trip'|'flight'|'local'|'online'|'none', needs_car, reason } (vom Backend)
export const needsCar = (e) => e.trip?.needs_car === true;

// Passendes SIXT-Angebot für einen Auswärtstermin:
// { station, pickup, return, note, suggestion, alternatives, guidelines, employee }. Wirft mit Klartext-Fehler.
export const loadOffer = (eventId) => json(`/api/events/${encodeURIComponent(eventId)}/offer`);

// ---------- Buchungs-Chats (Cases) ----------

// { connected: false } oder { connected: true, source, events, employee, company, cases: [summary] }.
// summary.status: 'preparing' | 'open' | 'pending' | 'approved' | 'declined' | 'linked' | 'error'
export async function loadCases() {
  try {
    return { connected: true, ...(await json('/api/cases')) };
  } catch (err) {
    if (err.status === 401) return { connected: false };
    throw err;
  }
}

// Ein Case mit Buchung, Nachrichten und Freigabe.
export const loadCase = (id) => json(`/api/cases/${encodeURIComponent(id)}`);

// Neue Buchung ohne Termin (status 'draft'): Ziel, Tag und Uhrzeit sammelt der Chat, danach normaler Ablauf.
export const createCase = () => post('/api/cases/new');

// Eintrag aus der Fahrten-Liste löschen. Der Kalender bleibt unverändert, ein gelöschter Termin kommt nicht wieder.
export const deleteCase = (id) => json(`/api/cases/${encodeURIComponent(id)}`, { method: 'DELETE' });

// Konnektoren: { connectors: [{ id, name, kind, status: connected|demo|available|setup|soon, account, text, note, connect, label? }] }
// id 'llm' ist das Sprachmodell: label sagt ehrlich, was arbeitet ("Claude verbunden", "SIXT-Gateway", "Claude pausiert", "Kein Modell"), account das Modell.
export const loadConnectors = () => json('/api/connectors');
export const disconnectConnector = (id) => post(`/api/connectors/${encodeURIComponent(id)}/disconnect`);

// Chatnachricht an den Agenten. Antwort: der aktualisierte Case.
export const sendMessage = (id, text) => post(`/api/cases/${encodeURIComponent(id)}/messages`, { text });

// Aktion aus Chip oder Widget, z. B. { type: 'select_offer', offer_id }. label erscheint als eigene Nachricht.
// voice (nur der Chat): Die Aktion wirkt sofort, den Antworttext schreibt das Modell danach. Die Nachricht kommt dann mit
// { text: '', draft (Vorlage des Codes), writing: true }, der Text wächst in loadActivity().voices[Nachricht-ID] und steht am Ende in text.
// Ohne Modell, bei Zeitlimit oder für reine Anzeigen kommt wie bisher sofort der fertige Text. Nachrichten vom Modell tragen by: 'model'.
export const sendAction = (id, action, label, voice = false) => post(`/api/cases/${encodeURIComponent(id)}/messages`, voice ? { action, label, voice: true } : { action, label });

// One-Click-Checkout: bucht und schickt die Freigabe an den Chef.
export const checkout = (id) => sendAction(id, { type: 'checkout' });

// ---------- Entscheidungs-Stapel ----------
// Offene Grundfragen aller Fahrten in Reihenfolge der Termine:
// { decisions: [{ case_id, title, start, all_day, location, car, image, price_total, key, label, text, advice, question,
//   options: [{ label, action, chat }], recommended }], trips, total, ready: { count, total, cases: [summary] }, preparing }
// text ist die Lage in einem Satz, advice Orcas Empfehlung, recommended der Index der empfohlenen Antwort.
// options[].chat: die Antwort öffnet nur eine Auswahl im Chat der Fahrt. Beantwortet wird mit sendAction(case_id, action, label).
export const loadDecisions = () => json('/api/decisions');

// Bucht alle fertigen Fahrten auf einmal: { booked: [summary], count, total }
export const checkoutAll = () => post('/api/checkout-all');

export const retryCase = (id) => post(`/api/cases/${encodeURIComponent(id)}/retry`);

// Freigaben für den Chef: { approver, guidelines, approvals: [case] }
export const loadApprovals = () => json('/api/approvals');
// decision: 'approve' | 'decline' | 'counter'. counter gibt den Gegenvorschlag frei, den die Anfrage mitbringt:
// approval.counter { offer, price_total, saving, requested: { title, price_total }, needs: { seats, bags, automatic, from: [Quelle] } },
// nur bei Anfragen über den Firmenregeln und nur, wenn ein Auto im Budget die erkennbaren Anforderungen erfüllt.
// Danach steht in approval.countered { from, from_total, to, saving, why }, was statt des Wunsches freigegeben wurde.
export const decide = (id, decision, comment) => post(`/api/approvals/${encodeURIComponent(id)}`, { decision, comment });

export const resetDemo = () => post('/api/demo/reset');

// Live-Protokoll des laufenden Chat-Zugs: { busy, steps: [Text], text, writing, voices }. text ist die Antwort, soweit das Modell sie schon
// geschrieben hat (Streaming), writing: es schreibt gerade. voices { Nachricht-ID: Text bisher }: Nachrichten, deren Text das Modell
// nachträglich schreibt (siehe sendAction, proaktive Meldungen). Während eine Nachricht läuft oder geschrieben wird etwa alle 120 ms abfragen.
export const loadActivity = (id) => json(`/api/cases/${encodeURIComponent(id)}/activity`);

// Demo-Auslöser: Flug fällt aus. Der Agent plant die betroffene Fahrt um und meldet sich von selbst (summary.alert = true).
export const demoFlightCancelled = () => post('/api/demo/flight-cancelled');

// Quellen-Engine: neue Infos zu einer Fahrt gelten als gesehen, sobald sie offen ist (summary.updates.unseen geht auf 0).
export const markSeen = (id) => post(`/api/cases/${encodeURIComponent(id)}/seen`);
// Demo-Auslöser: das nächste aufgezeichnete Signal (Gmail, Slack) kommt herein und landet bei der passenden Fahrt.
export const demoNextSignal = () => post('/api/demo/signals');

// ---------- Wie immer: gemerkte Gewohnheiten der Reisenden ----------
// { preferences: [{ id, text, kind: automatic|min_bags|min_seats|no_evening_pickup|note, value, why, from, at }] }.
// Dieselbe Liste kommt mit loadCases und mit jedem Case (preferences), damit die Schiene sie ohne eigene Abfrage aktuell hält.
export const loadPreferences = () => json('/api/preferences');
// Vergisst eine Vorliebe für alle Fahrten. Offene Fahrten, die sie angepasst hat, gehen auf ihren Vorschlag davor zurück. Antwort wie loadPreferences.
export const deletePreference = (id) => json(`/api/preferences/${encodeURIComponent(id)}`, { method: 'DELETE' });

// ---------- Fahrtbeleg von selbst ----------
// Demo-Auslöser: das Auto ist zurück. Orca meldet sich in der reservierten Fahrt mit dem Buchungsbeleg (Widget 'receipt'),
// summary.done wird true. caseId: die offene Fahrt, sonst nimmt der Server die nächste reservierte ohne Beleg. 404, wenn es keine gibt.
export const demoReturned = (caseId) => post('/api/demo/returned', { case_id: caseId || '' });

// ---------- Firmenregeln (Chef) ----------
// Antwort jeweils: { company, approver, people: [{id, name, role, count}], rules: [{id, scope, kind, value, text, source}],
//   effective: {personId: [Zeile]}, groups, parser: 'llm' | 'regeln' }, nach dem Hinzufügen zusätzlich added und how.
export const loadRules = () => json('/api/rules');
export const addRule = (scope, kind, value) => post('/api/rules', { scope, kind, value });
export const addRuleText = (scope, text) => post('/api/rules', { scope, text });
export const deleteRule = (id) => json(`/api/rules/${encodeURIComponent(id)}`, { method: 'DELETE' });
export const uploadRulesPdf = (scope, file) => json(`/api/rules/pdf?scope=${encodeURIComponent(scope)}&name=${encodeURIComponent(file.name)}`,
  { method: 'POST', headers: { 'Content-Type': 'application/pdf' }, body: file });

// ---------- Schutz-Entscheid (Chef) ----------
// Firmenstandard für das Schutzpaket: { trips, days, uncovered, current: 'none' | 'basic' | 'smart' | 'all',
//   options: [{ key, title, text (Selbstbeteiligung), per_day (Schnitt über die anstehenden Fahrten), total (Summe über alle anstehenden Miettage) }], approver, real }.
// loadProtection liefert null, solange es den Endpunkt noch nicht gibt (404): die Oberfläche zeigt die Karte dann nicht.
export const loadProtection = () => json('/api/protection').catch((err) => {
  if (err.status === 404) return null;
  throw err;
});
// Setzt den Firmenstandard und wendet ihn auf alle offenen Fahrten an. Antwort wie loadProtection.
export const setProtection = (level) => post('/api/protection', { level });

// ---------- Limit-Spiegel (Chef, neben dem Budgetfeld der Firmenregeln) ----------
// Was ein Tagesbudget von max Euro an echten SIXT-Angeboten erlaubt, gerechnet über die anstehenden Fahrten:
// { max, trips, keep (behalten ihr Auto), switch (brauchen ein anderes), none (ohne passendes Auto), top: { title, price_day } | null,
//   today: dasselbe für das heutige Limit (null, wenn max das heutige Limit ist), today_max, offers (Anzahl geprüfter Angebote),
//   complete (false: für manche Fahrten sind nur die günstigsten Angebote geladen) }.
// Die Preise kommen vom SIXT-Testserver (Stage) und sind keine Marktpreise. 400 mit Klartext bei Werten außerhalb von 10 bis 2000.
export const loadLimitPreview = (max, scope = 'company') => json(`/api/limit-preview?max=${encodeURIComponent(max)}&scope=${encodeURIComponent(scope)}`);

// ---------- Einmal sagen reicht (Chef) ----------
// Macht aus einem Ablehnungsgrund eine Regel über das Regel-API (scope: 'company' oder die ID der Person) und sagt, was daraus wurde:
// { state, texts: [Regeltext] } mit state 'rule' (prüfbare Regel angelegt), 'note' (nur als Hinweis gespeichert, wird nicht geprüft),
// 'exists' (der Satz ist verstanden, die Regel gilt schon) oder 'none' (nicht verstanden, nichts angelegt).
// Offene Fahrten prüft der Server nach jeder neuen Regel von selbst neu.
export async function ruleFromComment(scope, comment) {
  const t = String(comment || '').trim();
  const res = await addRuleText(scope, /[.!?;:]$/.test(t) ? t : `${t}.`); // der Parser liest ganze Sätze, eine kurze Zeile ohne Satzende hält er für eine Überschrift
  const added = res.added || [];
  const hard = added.filter((r) => r.kind !== 'note');
  if (hard.length) return { state: 'rule', texts: hard.map((r) => r.text) };
  if (added.length) return { state: 'note', texts: added.map((r) => r.text) };
  return { state: res.understood ? 'exists' : 'none', texts: [] };
}

// ---------- Vollmacht mit Deckel (Chef, standardmäßig aus) ----------
// { on, per_trip, per_month, used (seit dem Start, es gibt keine Historie), open (anstehende Fahrten), covered (davon ohne Chef),
//   covered_total, exceptions (über den Firmenregeln), over_trip, over_month (passen nicht in den Betrag), booked_by_orca, approver }.
// Ist sie an, reserviert Orca regelkonforme Fahrten im Rahmen selbst (approval.by === 'orca'), nur Ausnahmen gehen zum Chef.
export const loadMandate = () => json('/api/mandate');
// Nur die genannten Felder ändern sich: { on?, per_trip?, per_month? }. Antwort wie loadMandate.
export const setMandate = (change) => post('/api/mandate', change);

// Welche Status brauchen noch etwas von der Reisenden?
export const isActive = (c) => c.status === 'open' || c.status === 'declined';

// Fehlercode aus dem OAuth-Rücksprung (?error=...), z. B. 'setup' oder 'access_denied'
export const authError = () => new URLSearchParams(location.search).get('error');
export const initialRole = () => {
  const role = new URLSearchParams(location.search).get('role');
  return role === 'markus' || role === 'sixt' ? role : 'lena';
};

// ---------- Nachfrage-Vorschau (Sicht von SIXT, ?role=sixt) ----------
// { today, days: [Datum], company, totals: { trips, detected, pending, reserved, value, lead_days, real, simulated, companies, simulated_companies },
//   stations: [{ title, type, trips, detected, pending, reserved, value }], hotspots: [{ station, day, trips, detected }],
//   trips: [{ id, company, station, station_type, pickup, return, days, car_class, car, state, value, lead_days, simulated }] }
// state: 'detected' (erkannt, noch nicht gebucht) | 'pending' (gebucht, Freigabe offen) | 'reserved'.
// Echt sind nur die Fahrten von company (live aus den Cases), alle anderen tragen simulated: true. Keine Namen von Personen.
export const loadDemand = () => json('/api/demand');

// Live-Reload in der Entwicklung: { v } ist der neueste Änderungszeitpunkt in static/ (null, wenn abgeschaltet).
export const devVersion = () => json('/api/dev/version').catch(() => null);
