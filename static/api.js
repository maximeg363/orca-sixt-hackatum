// Datenschicht: spricht mit dem Backend, kennt kein DOM.
// Eine neue UI importiert nur diese Funktionen.

export const connectUrl = '/auth/google';
export const logoutUrl = '/auth/logout';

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
export async function loadOffer(eventId) {
  const r = await fetch(`/api/events/${encodeURIComponent(eventId)}/offer`);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `Angebot konnte nicht geladen werden (${r.status})`);
  return body;
}

// Fehlercode aus dem OAuth-Rücksprung (?error=...), z. B. 'setup' oder 'access_denied'
export const authError = () => new URLSearchParams(location.search).get('error');
