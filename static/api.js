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

// 'place' (Kandidat für Mietwagen), 'online' oder 'none'
export const eventKind = (e) => (e.location ? 'place' : e.online ? 'online' : 'none');

// Fehlercode aus dem OAuth-Rücksprung (?error=...), z. B. 'setup' oder 'access_denied'
export const authError = () => new URLSearchParams(location.search).get('error');
