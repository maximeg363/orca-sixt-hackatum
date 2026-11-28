"""Quellen: liefern rohe Signale in einem gemeinsamen Format. Sie kennen weder Fahrten noch Agent.

Signal = { id, source, ts, author, title, snippet, link, structured }
- poll(): nur Neues seit dem letzten Aufruf (Gmail: historyId, Demo: Warteschlange)
- body(sig): vollen Text erst auf Nachfrage, damit die Triage nur Kopfdaten sieht

Neue Quelle = neue Klasse mit poll() und body(). Die Engine bleibt, wie sie ist.
"""

import base64
import html
import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

import trips

TZ = ZoneInfo("Europe/Berlin")
DEMO = Path(__file__).with_name("demo")
# Wie oft Gmail gefragt wird (Sekunden). Einziger Ort dafür; unter 0,5 s bringt nichts, die Poller-Schleife schläft 0,5 s.
GMAIL_POLL_S = 3.0
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class Source:
    name = "source"

    def poll(self) -> list[dict]:
        return []

    def body(self, sig: dict) -> str:
        return sig.get("snippet") or ""


# ---------- Demo: aufgezeichnete Signale aus verschiedenen Quellen, auf Knopfdruck ----------

def _fill(text: str) -> str:
    """Platzhalter relativ zu heute: {date+3} December 3, 2026, {dow+3} Thursday, {iso+3 09:40} 2026-12-03T09:40, {day+3} 2026-12-03."""
    today = trips.demo_day0(datetime.now(TZ).date())  # same day 0 as demo/calendar.json

    def rep(m):
        kind, n, rest = m.group(1), int(m.group(2)), (m.group(3) or "").strip()
        d = today + timedelta(days=n)
        if kind == "date":
            return f"{d:%B} {d.day}, {d.year}"
        if kind == "dow":
            return WEEKDAYS[d.weekday()]
        if kind == "day":
            return d.isoformat()
        return f"{d.isoformat()}T{rest or '09:00'}"
    return re.sub(r"\{(date|dow|iso|day)\+(\d+)( [0-9:]+)?\}", rep, text)


class DemoSource(Source):
    """Spielt demo/signals.json ab. Gleicher Weg wie echte Quellen, damit die Demo ohne Netz und Tokens läuft."""
    name = "demo"

    def __init__(self):
        self.queue: list[dict] = []
        self.played: set[str] = set()

    def items(self) -> list[dict]:
        raw = json.loads((DEMO / "signals.json").read_text())
        out = []
        for i, s in enumerate(raw):
            s = json.loads(_fill(json.dumps(s, ensure_ascii=False)))
            s["key"] = str(s.get("key", i))
            s.setdefault("ts", datetime.now(TZ).isoformat(timespec="seconds"))
            s["snippet"] = s.get("snippet") or s.get("text", "")[:200]
            out.append(s)
        return out

    def play(self, key: str | None = None) -> dict | None:
        """Ein Signal in die Warteschlange: das genannte oder das nächste noch nicht gespielte. Jedes Abspielen ist ein neues Signal."""
        items = self.items()
        pick = next((s for s in items if s["key"] == key), None) if key else next((s for s in items if s["key"] not in self.played), None)
        if pick:
            self.played.add(pick["key"])
            pick["id"] = f"demo:{pick['key']}:{time.time_ns() % 10**9}"
            self.queue.append(pick)
        return pick

    def poll(self) -> list[dict]:
        out, self.queue = self.queue, []
        return out

    def body(self, sig: dict) -> str:
        return sig.get("text") or sig.get("snippet") or ""

    def reset(self):
        self.queue, self.played = [], set()


# ---------- Gmail: neue Mails über history.list, zwei Durchgänge (Kopfdaten, dann Body nur auf Nachfrage) ----------

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailSource(Source):
    name = "gmail"

    def __init__(self, token_fn):
        self.token_fn = token_fn      # liefert ein gültiges Access-Token oder None (nicht verbunden)
        self.history_id: str | None = None

    def _get(self, path: str, **params) -> dict:
        tok = self.token_fn()
        if not tok:
            raise PermissionError("Gmail is not connected")
        r = httpx.get(f"{GMAIL}/{path}", params=params, headers={"Authorization": f"Bearer {tok}"}, timeout=15)
        r.raise_for_status()
        return r.json()

    def _meta(self, mid: str) -> dict:
        m = self._get(f"messages/{mid}", format="metadata", metadataHeaders=["From", "Subject", "Date", "List-Unsubscribe"])
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
        return {"id": f"gmail:{m['id']}", "source": "gmail", "ref": m["id"], "ts": h.get("date"), "author": h.get("from"),
                "title": h.get("subject") or "(no subject)", "snippet": html.unescape(m.get("snippet", "")),
                "link": f"https://mail.google.com/mail/u/0/#all/{m['id']}", "bulk": "list-unsubscribe" in h,
                "labels": m.get("labelIds", [])}

    def poll(self) -> list[dict]:
        if not self.token_fn():
            self.history_id = None
            return []
        if not self.history_id:  # erster Lauf: wie TripIt die letzten 7 Tage, höchstens 25 Mails
            self.history_id = self._get("profile").get("historyId")
            ids = [m["id"] for m in self._get("messages", q="newer_than:7d -in:sent -in:chats", maxResults=25).get("messages", [])]
        else:
            try:
                h = self._get("history", startHistoryId=self.history_id, historyTypes="messageAdded")
            except httpx.HTTPStatusError as err:
                if err.response.status_code == 404:  # historyId zu alt: neu anfangen
                    self.history_id = None
                    return []
                raise
            self.history_id = h.get("historyId", self.history_id)
            ids = [a["message"]["id"] for rec in h.get("history", []) for a in rec.get("messagesAdded", [])
                   if "SENT" not in a["message"].get("labelIds", [])]
        out = []
        for mid in dict.fromkeys(ids):
            try:
                out.append(self._meta(mid))
            except httpx.HTTPError:
                continue
        return out

    def body(self, sig: dict) -> str:
        """Voller Text und JSON-LD (schema.org-Markup in Bestätigungsmails). JSON-LD landet in sig['structured']."""
        m = self._get(f"messages/{sig['ref']}", format="full")
        plain, htmls = [], []

        def walk(p):
            data = p.get("body", {}).get("data")
            if data:
                txt = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                (plain if p.get("mimeType") == "text/plain" else htmls if p.get("mimeType") == "text/html" else []).append(txt)
            for q in p.get("parts", []) or []:
                walk(q)
        walk(m.get("payload", {}))
        ld = []
        for h in htmls:
            for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', h, re.S | re.I):
                try:
                    ld.append(json.loads(block))
                except ValueError:
                    pass
        if ld:
            sig["structured"] = ld[0] if len(ld) == 1 else ld
        text = "\n".join(plain) or re.sub(r"\s+", " ", html.unescape(re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", " ".join(htmls), flags=re.S | re.I)))
        return text[:6000]


# ---------- Kalender: Unterschiede zwischen zwei Abrufen werden Signale ----------

class CalendarSource(Source):
    """Bekommt die Termine von dem, der den Kalender ohnehin abruft (app.fetch_events), und meldet nur Änderungen.
    Der erste Abruf ist die Grundlinie, sonst würde jeder Termin beim Start als neu gelten."""
    name = "calendar"

    def __init__(self):
        self.last: dict[str, dict] | None = None
        self.pending: list[dict] = []
        self.lock = threading.Lock()

    def observe(self, events: list[dict], classify):
        now = {e["id"]: e for e in events}
        with self.lock:
            if self.last is None:
                self.last = now
                return
            for eid, e in now.items():
                old = self.last.get(eid)
                if not old:
                    self.pending.append(self._sig(e, "created", classify(e)))
                elif (old["start"], old["end"], old.get("location"), old["title"]) != (e["start"], e["end"], e.get("location"), e["title"]):
                    self.pending.append(self._sig(e, "updated", classify(e), old))
            for eid, old in self.last.items():
                if eid not in now:
                    self.pending.append(self._sig(old, "deleted", classify(old)))
            self.last = now

    def _sig(self, e: dict, change: str, trip: dict, old: dict | None = None) -> dict:
        where = f" in {e['location']}" if e.get("location") else ""
        text = f"Calendar event {e['title']}{where}, {e['start']} to {e['end']}."
        if old:
            text += f" Before: {old['start']} to {old['end']}{', ' + old['location'] if old.get('location') else ''}."
        return {"id": f"calendar:{e['id']}:{change}:{int(time.time())}", "source": "calendar", "ts": datetime.now(TZ).isoformat(timespec="seconds"),
                "author": None, "title": {"created": "New event", "updated": "Event changed", "deleted": "Event cancelled"}[change] + f": {e['title']}",
                "snippet": text, "text": text, "link": e.get("link"),
                "structured": {"calendar": {"change": change, "event_id": e["id"], "needs_car": trip.get("needs_car"), "kind": trip.get("kind"),
                                            "start": e["start"], "end": e["end"], "location": e.get("location"), "old_start": old and old["start"]}}}

    def poll(self) -> list[dict]:
        with self.lock:
            out, self.pending = self.pending, []
        return out

    def body(self, sig: dict) -> str:
        return sig.get("text") or ""

    def reset(self):
        with self.lock:
            self.last, self.pending = None, []


# ---------- Poller: fragt alle Quellen regelmäßig ab und gibt Signale an einen Eingang ----------

def start_poller(sources: list[Source], sink, every: float = GMAIL_POLL_S, fast: float = 1.0):
    """Ein Hintergrund-Thread. Demo und Kalender (billig, lokal) jede Sekunde, Gmail alle `every` Sekunden."""
    last = {s.name: 0.0 for s in sources}

    def run():
        while True:
            for s in sources:
                wait = every if isinstance(s, GmailSource) else fast
                if time.time() - last[s.name] < wait:
                    continue
                last[s.name] = time.time()
                try:
                    got = s.poll()
                except Exception as err:  # eine kaputte Quelle hält die anderen nicht auf
                    print(f"[sources] {s.name}: {err}")
                    continue
                if got:
                    sink(s, got)
            time.sleep(0.5)
    threading.Thread(target=run, daemon=True, name="sources").start()
