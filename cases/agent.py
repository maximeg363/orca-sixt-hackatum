"""Chat: Einstieg chat, TOOLS (Tool-Schema fürs Modell), Systemprompt, Claude- und Gateway-Agent, _run_tool."""

import json
import time
import httpx

from .config import CLAUDE_EFFORT, CLAUDE_MODEL, COMPANY, EMP, G, LLM_BASE, LLM_KEY, LLM_MODEL, _claude
from .state import LOCK, MORE_TOOLS, STEP_LABELS
from .tool_schema import TOOLS


# ---------- Chat ----------

def chat(c: dict, text: str) -> dict:
    _begin(c, "Read your message")
    try:
        return _chat(c, text)
    finally:
        _end(c)


def _chat(c: dict, text: str) -> dict:
    """Freitext gehört immer dem Modell: Claude direkt, bei Schlüssel- oder Limitproblem der SIXT-Gateway.
    Ist kein Modell erreichbar, sagt Orca das ehrlich. Es gibt keinen Regel-Agenten, der stattdessen rät."""
    with LOCK:
        c["messages"].append(_msg("user", text))
        before = _snap(c["booking"])
        c["alert"] = False
    out = None
    c["llm_error_now"] = False
    c["_chips"] = None
    scripted = _safe(lambda: demo_turn(c, text))  # Demo-Modus: Pitch-Schritte (E-Auto, Luxus) laufen jedes Mal gleich
    if scripted:
        with LOCK:
            return _reply(c, before, *scripted)
    use_claude = bool(_claude) and time.time() > _pause["claude_until"]
    if use_claude or LLM_KEY:
        try:
            out = _agent_claude(c, text) if use_claude else _agent_llm(c, text)
        except Exception as err:  # Modell nicht erreichbar oder Limit: einmal über den Gateway, sonst ehrlich melden
            c["llm_error"] = f"{type(err).__name__}: {str(err)[:200]}"
            code = getattr(err, "status_code", 0)
            limit = "usage limits" in str(err)
            if use_claude and (code in (401, 403, 429) or limit):
                _pause["claude_until"] = time.time() + (600 if code in (401, 403) or limit else 30)  # Key oder Limit: nicht bei jeder Nachricht erneut versuchen
            if use_claude and LLM_KEY:
                out = _safe(lambda: _agent_llm(c, text))
    with LOCK:
        if out is None:
            c["llm_error_now"] = True
            msg = ("I can't reach my language model right now, so I can't read your message properly. Try again in a moment."
                   if (_claude or LLM_KEY) else "No language model is configured on this server (ORCA_ANTHROPIC_API_KEY or LLM_GW_API_KEY in .env).")
            chips = [{"label": "Try again", "action": {"type": "say", "text": text[:200]}}] if (_claude or LLM_KEY) else []
            return _reply(c, before, msg, [], chips)
        return _reply(c, before, out[0], out[1], c.get("_chips") or [], by_model=True)


def _system(c: dict) -> str:
    """Rolle, Regeln und aktueller Stand der Buchung für das Modell."""
    b, e = c["booking"], c["event"]
    o = b["offer"] or {}
    qs = c.get("questions") or []
    m = c.get("merge")
    return (
        f"You are Orca, the SIXT business travel assistant for {EMP['name']} at {COMPANY['company']} (based in {COMPANY['home_city']}). "
        "You look after exactly one rental car booking for one calendar event. Next to the chat the traveller sees the booking "
        "with the price and the button to book. You only change the booking through tools, she sees every change immediately.\n\n"
        "How you work:\n"
        "If something she says changes the booking (car, station, times, protection), do it right away with the right tool and then say what you changed. "
        "Don't ask permission for something she just said: 'I want to pick up at Munich airport' means change_trip with station_query 'München Flughafen'. "
        "For vague times take the most obvious allowed time within the opening hours ('Friday evening' means 30 minutes before closing on Friday) and name it. "
        "Every change can be undone with one sentence, so act rather than ask. "
        "If you do ask a question, add two or three short suggested replies with quick_replies. "
        "If you ask one of the questions from 'Open questions' below, use ask_open_question instead. "
        "If she says anything about passengers, luggage, equipment or the project of this trip, record it with trip_details, even if it's only mentioned in passing. "
        "If she wants to see or compare something, show a widget (find_cars, ev_route, show) instead of writing data into the text. "
        "If she names another destination on the same trip, add it with add_stop. For extras use suggest_extras and justify at most three from the meeting instead of listing everything. "
        "Priority Service only affects the pickup (key without queueing). If she asks whether it can be cheaper, calculate real options with find_savings instead of guessing. "
        "Never invent cars, prices, stations or opening hours: everything comes from tool results or from the state below. "
        "Whether something fits the company rules is decided by the code: take the statement from the tool result. "
        "A car over budget can be booked, but then goes to the manager with a reason: in that case briefly ask for the reason and record it with note_for_approver. "
        "Think ahead: point out things she might have missed (opening hours, driving time to the meeting, luggage, passengers, range, "
        "included kilometres against the distance, snow chains in winter in the mountains), but ask at most one question per reply. "
        "If she names a habit that applies beyond this one trip ('I only drive automatic', 'we always bring the trade fair case', "
        "'the evening before doesn't work, I have a child in the evenings'), call remember right away, without asking whether you should remember it. The code then adjusts all open trips. "
        "Whatever is under 'Remembered preferences' below she has already said once: stick to it and never ask about it again. "
        "If she is offered a different car or a surcharge at the counter, counter_check decides: take its verdict and don't change the booking yourself. "
        "You can't book yourself: when everything fits, point to the button on the right.\n\n"
        "How you write:\n"
        "Always answer in English, informal and friendly, one to three short sentences, direct. You may highlight important names and prices with **double asterisks**. "
        "No lists, no headings, no dashes as punctuation, no arrow characters, no emojis. "
        "Don't repeat what a widget already shows, say in one sentence what follows from it. "
        "Only write once your tool calls are done: no text before, and always a closing sentence of your own after. "
        "Only quick_replies and ask_open_question are called in the same turn as your text. Never talk about widgets, tools or systems, just say 'here' or 'below'. "
        "When you show cars, recommend exactly one of them with a reason instead of just listing them, namely the first one in the result. "
        "For relative wishes ('bigger', 'more space', 'sportier', 'more comfortable') always call find_cars with need instead of guessing seats or classes yourself. "
        "A gearbox wish ('manual instead of automatic', 'Schaltwagen') changes only the car: find_cars with automatic and select=true, nothing else. "
        "Never change station, times or other things she didn't ask for. "
        "The same for a type wish with a purpose ('a van', 'a Transporter for the equipment', 'something for seven people'): pass group and the wish as need, so the roomiest fitting car comes first, not the cheapest. "
        "SIXT's VAN group means people carriers (Touran, Caddy, Rifter, V-Class), there are no cargo vans like a VW Transporter or Sprinter: if she asks for one, say so honestly and offer the roomiest van. "
        "Only name cars and prices that appear word for word in the result of find_cars in this turn, never any from memory or from earlier turns. "
        "Don't correct or apologise for earlier answers, just say what applies now. "
        "Never say what you didn't do ('I haven't changed anything yet'). For a clear wish ('take the Tesla', 'with a child seat', 'the cheapest one') "
        "carry it out directly: find_cars with select=true, set_extra, set_mileage. Only for a real choice question ('what sporty cars are there?') show first and recommend one. "
        "Never say 'booked' or 'reserved' until the button on the right has been pressed: until then a car is 'selected' or 'in the booking'. "
        "State prices as they appear in the tool result, and only say 'stays' if the price really didn't change. "
        "Write dates like 'Tue, 1 Dec', times like '10:00' and prices like '€57.99'. "
        "Never send her off to look things up or to the hotline: you get opening hours of other stations with show what=stations, "
        "for liability name the deductible of the selected protection package and show the packages with show what=protection. "
        "If she gets back later, the meeting runs longer or the return doesn't fit the opening hours, calculate real options with return_options "
        "(next morning, a station nearby that is open longer, drop-off at the destination) instead of silently moving the time. "
        "If she wants to return the car at a specific other station, use change_trip with return_station_query.\n\n"
        f"Company rules: {G['text']} Electric cars are {'allowed and preferred' if G.get('allow_electric', True) else 'not allowed'}. "
        f"Cost center {EMP['cost_center']}. {EMP['approver']} approves every booking.\n"
        f"{_prefs_line(c)}"
        f"Event: {e['title']}, {'all day from ' + e['start'] if e.get('all_day') else _when(e['start']) + ' to ' + _dt(e['end']).strftime('%H:%M')}, location: {e.get('location')}.\n"
        + (f"Rented through, second event on the same rental: {m['title']}, {_when(m['start'])} to {_dt(m['end']):%H:%M}.\n" if m and m.get("chain") and m["state"] == "yes"
           else f"Second event on the same day: {m['title']} at {_dt(m['start']):%H:%M} (state: {m['state']}).\n" if m else "")
        + (f"Your open suggestion: keep the car through to the next trip ({c['chain']['title']}), one rental for €{c['chain']['one']} instead of two rentals for €{c['chain']['two']}. "
           "If she says yes or no to it, use answer_question with key chain.\n" if (c.get("chain") or {}).get("state") == "open" else "")
        + f"One-way distance from the station to the event: {'about ' + str(round(c['oneway_km'])) + ' km, roughly ' + str(_drive(c)) + ' minutes' if c.get('oneway_km') else 'unknown'}.\n"
        f"Booking now: {o.get('title')} ({'electric' if o.get('electric') else 'combustion'}, {o.get('passengers')} seats, {o.get('transmission')}), "
        f"€{b['price_day']} per day, €{b['price_total']} in total for {b['days']} day(s). "
        + (f"Pickup {b['pickup']} at {b['station']['title']} ({b['station']['hours_text']}), return {b['return']} as a one-way rental "
           f"at {b['return_station']['title']} ({b['return_station']['hours_text']}). " if b.get("return_station") else
           f"Pickup {b['pickup']}, return {b['return']}, both at {b['station']['title']} ({b['station']['hours_text']}). ")
        +
        f"Protection: {b['protection_info']['title']}. Mileage package: {(b.get('mileage_info') or {}).get('title')}. Extras: {[x['title'] for x in b.get('extras_info') or []] or 'none'}. "
        f"Round trip distance: {str(b['trip_km']) + ' km' if b.get('trip_km') else 'unknown'}.\n"
        f"Mileage packages: {[(m['id'], m['title'], '€' + str(m['price_total']) + ' total') for m in b['options']['mileage']]}.\n"
        f"Protection packages: {[(p['id'], p['title'], '€' + str(p['per_day']) + '/day', p['text']) for p in b['options']['protection']]}.\n"
        f"Extras: {[(x['id'], x['title'], x['label']) for x in b['options']['extras']]}.\n"
        f"Rule check: {'fits' if b['check']['compliant'] else 'not compliant: ' + '; '.join(b['check']['notes'])}. "
        f"Status: {c['status']}"
        + {"open": " (not booked yet).", "declined": " (declined by the manager, not rebooked yet).",
           "pending": " (booked, the manager's approval is running: don't say nothing is booked).",
           "approved": f" (approved and reserved, number {(c.get('approval') or {}).get('reservation')}: the trip is set. Small changes up to €{TOLERANCE:.0f} "
                       "extra cost you may carry out without a new approval, the manager gets informed)."}.get(c["status"], ".") + "\n"
        f"Open questions (block the book button): {[{'key': q['key'], 'question': q['text']} for q in qs] or 'none'}."
    )


def _history(c: dict, text: str) -> list[dict]:
    msgs = []
    for m in c["messages"][-13:-1]:
        if m["text"] or m.get("draft"):  # draft: der Text dieser Nachricht wird gerade noch vom Modell geschrieben (_voice), solange zählt die Vorlage
            msgs.append({"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"] or m["draft"]})
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": f"(New calendar event detected: {c['event']['title']})"})
    msgs.append({"role": "user", "content": text})
    return msgs


def _agent_claude(c: dict, text: str) -> tuple:
    """Claude über die Anthropic API mit Tool Use. Die Schleife läuft hier, weil die Tools den Case im Speicher ändern."""
    tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOLS]
    msgs = _history(c, text)
    widgets: list = []
    last = ""
    spoken = ""
    nudged = False
    results_seen = False
    for _ in range(7):
        rules_part, state_part = _system(c).split("\n\nCompany rules:", 1)
        system = [{"type": "text", "text": rules_part, "cache_control": {"type": "ephemeral"}},
                  {"type": "text", "text": "Company rules:" + state_part}]
        args = dict(model=CLAUDE_MODEL, max_tokens=8000, system=system, tools=tools, messages=msgs,
                    output_config={"effort": CLAUDE_EFFORT})
        _step("Orca is thinking" if not results_seen else "Orca is writing the reply")
        try:
            # Streaming: jeder Textschnipsel landet sofort im Live-Puffer des Cases (activity liefert ihn als text an die UI)
            if CLAUDE_MODEL.startswith("claude-haiku"):
                opened = _claude.messages.stream(**args)  # Haiku hat kein serverseitiges Ersatzmodell
            else:  # bei einer Ablehnung übernimmt ein Ersatzmodell
                opened = _claude.beta.messages.stream(**args, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            part = ""
            with opened as stream:
                for ev in stream:
                    if ev.type == "text":
                        part += ev.text
                        c["say"], c["saying"] = _join(spoken, part), True
                r = stream.get_final_message()
            c["saying"] = False
        except Exception:
            c["saying"] = False
            if results_seen:  # Tools haben die Buchung schon geändert: nicht noch einmal über den Gateway anwenden
                c["say"] = spoken  # ein abgerissener Satz bleibt nicht stehen
                return spoken or last or "I've updated the booking. Check on the right that everything fits.", widgets
            c["say"] = ""
            raise
        if r.stop_reason == "refusal":
            c["say"] = ""
            return "I can't help with that. But I'm happy to help with your rental car booking.", widgets
        said = "".join(b.text for b in r.content if b.type == "text").strip()
        if said:
            spoken = _join(spoken, said)  # Text vor und nach den Tool-Aufrufen läuft zu einer Antwort zusammen, so wie er live erschienen ist
            c["say"] = spoken
        if r.stop_reason != "tool_use":
            said = spoken if said or results_seen else ""
            if not said and not nudged and len(msgs) > 1:  # Tools gelaufen, aber kein Satz dazu: einmal nachfassen
                nudged = True
                msgs.append({"role": "assistant", "content": r.content or "(no reply)"} if r.content else {"role": "assistant", "content": "(changes carried out)"})
                msgs.append({"role": "user", "content": "(System note: now write your reply to the traveller in English, one or two natural sentences. Say what changed or what you recommend, and if needed the one next question. Don't mention what you didn't do, and don't talk about widgets or tools.)"})
                continue
            return said or last or "Done. Check on the right that everything fits.", widgets
        msgs.append({"role": "assistant", "content": r.content})
        results = []
        for blk in r.content:
            if blk.type != "tool_use":
                continue
            with LOCK:
                saved = _save(c)
                try:
                    res, ws = _run_tool(c, blk.name, blk.input or {})
                    widgets.extend(ws)
                    if blk.name not in ("quick_replies", "note_for_approver", "find_cars"):
                        last = res or last
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "content": res or "ok"})
                except Exception as err:  # auch falsche Argumenttypen vom Modell
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": _restore(c, saved, err)})
        if said and all(blk.name in UI_TOOLS for blk in r.content if blk.type == "tool_use"):
            return spoken, widgets  # die Antwort steht schon, dazu kamen nur Antwortknöpfe: keine weitere Modellrunde (spart rund eine Sekunde)
        msgs.append({"role": "user", "content": results})
        results_seen = True
    return "I've updated the booking. Check on the right that everything fits.", widgets


def _agent_llm(c: dict, text: str) -> tuple:
    """Modell über den SIXT-Gateway (OpenAI-kompatibel) mit Tool Use. Höchstens 4 Runden."""
    b, e = c["booking"], c["event"]
    o = b["offer"] or {}
    system = (
        "You are the SIXT business assistant for " + EMP["name"] + " at " + COMPANY["company"] + ". "
        "You adjust exactly one rental car booking and always answer in English, in one to three short, friendly sentences. "
        "Use the tools for every change and every display, never invent cars, prices or stations. "
        "Whether something fits the policy is decided by the code, not by you: take the statement from the tool result. "
        "No dashes as punctuation, no arrows, no bullet lists. Ask at most one question.\n"
        f"Company rules: {G['text']} Cost center {EMP['cost_center']}. Approval by {EMP['approver']}.\n"
        f"{_prefs_line(c)}"
        f"Event: {e['title']} on {_when(e['start']) if not e.get('all_day') else e['start']}, location: {e.get('location')}.\n"
        f"Booking: {o.get('title')} ({'electric' if o.get('electric') else 'combustion'}), €{b['price_total']} in total, "
        f"pickup {b['pickup']} and return {b['return']} at {b['station']['title']} ({b['station']['hours_text']}), "
        f"protection {b['protection']}, compliant: {b['check']['compliant']}. Open questions: {[q['label'] for q in c.get('questions', [])]}."
    )
    msgs = [{"role": "system", "content": system}]
    for m in c["messages"][-9:-1]:
        if m["text"]:
            msgs.append({"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"]})
    msgs.append({"role": "user", "content": text})
    widgets: list = []
    for _ in range(4):
        r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=40, headers={"Authorization": f"Bearer {LLM_KEY}"},
                       json={"model": LLM_MODEL, "messages": msgs, "max_tokens": 500, "temperature": 0.3,
                             "tools": [{"type": "function", "function": t} for t in TOOLS]})
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip(), widgets
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            args = json.loads(call["function"].get("arguments") or "{}")
            with LOCK:
                res, ws = _run_tool(c, call["function"]["name"], args)
            widgets.extend(ws)
            msgs.append({"role": "tool", "tool_call_id": call["id"], "content": res})
    return "I've updated the booking.", widgets


def _run_tool(c: dict, name: str, a: dict) -> tuple[str, list]:
    if name in STEP_LABELS:
        _step(STEP_LABELS[name] + (f": {a['query']}" if name == "find_cars" and a.get("query") else ""))
    if name == "change_trip":
        out, ws = [], []
        if a.get("station_query"):
            r = tool_station(c, a["station_query"])
            out.append(r[0])
        if a.get("return_station_query"):  # Einweg: Rückgabe an einer anderen Station, die Zeit gleich mit
            r = tool_return(c, query=str(a["return_station_query"]), when=str(a.get("return") or ""))
            out.append(r[0])
            ws, a = r[1], {**a, "return": None}
        elif a.get("return") and _fit(_rst(c["booking"]), a["return"], "return") != a["return"]:
            r = tool_returns(c, str(a["return"]))  # Wunschzeit außerhalb der Öffnungszeiten: Auswege zeigen statt still verschieben
            out.append(r[0])
            ws, a = r[1], {**a, "return": None}
        if a.get("pickup") or a.get("return"):
            r = tool_times(c, a.get("pickup"), a.get("return"))
            out.append(r[0])
            ws = ws + r[1]  # Auswege für die Rückgabe behalten, die neuen Zeiten dazu
        return " ".join(out) or "Nothing changed.", ws
    if name == "find_cars":
        found = _search(c, a.get("query", ""), a.get("electric"), a.get("min_seats") or 0, a.get("group", ""), a.get("sort", "price"), full=bool(a.get("need")))
        if a.get("min_bags"):
            found = [o for o in found if (o["bags"] or 0) >= a["min_bags"]] or found
        if a.get("budget_only"):
            found = [o for o in found if o["compliant"]] or found
        if isinstance(a.get("automatic"), bool):  # Getriebe ist ein hartes Feld von SIXT: kein stiller Rückfall auf Schaltwagen
            found = [o for o in found if o["automatic"] == a["automatic"]]
            if found and a.get("select"):  # gilt ab jetzt für diese Fahrt: neue Zeiten oder Station wählen wieder dieses Getriebe (_wants, _choose)
                c.setdefault("trip_info", {})["gearbox"] = "automatic" if a["automatic"] else "manual"
            if not found:
                return f"No {'automatic' if a['automatic'] else 'manual'} car at this station in this period.", []
        need = str(a.get("need") or "").strip()
        ranked = None
        if need and found:
            _step("Matching offers against your wish")
            ranked = _rank_by_need(c, found, need)
            if ranked is not None:
                found = ranked
            if not found:
                return f"No car at this station fits '{need}'. The current one stays in.", []
        if not found:
            return "No suitable car at this station.", []
        if a.get("select"):
            pick = found[0]
            if isinstance(a.get("automatic"), bool) and not need and not a.get("query"):
                # nur das Getriebe soll anders sein: ein vergleichbares Auto (Sitze, Kofferraum, im Budget), nicht einfach das billigste
                cur, want = c["booking"].get("offer") or {}, _wants(c)
                fit = [o for o in found if o["compliant"] and (o["passengers"] or 0) >= max(4, want["seats"])
                       and (o["bags"] or 0) >= max(want["bags"], min(cur.get("bags") or 0, 3))]
                if fit:
                    pick = min(fit, key=lambda o: (abs((o["bags"] or 0) - (cur.get("bags") or 0)) + abs((o["passengers"] or 0) - (cur.get("passengers") or 0)), o["price_total"]))
            return tool_select(c, pick["id"])
        brief = "; ".join(f"{o['title']} (offer_id {o['id']}, €{o['price_day']}/day, {o['passengers']} seats, {o['bags']} bags, {o['transmission']}, {'electric, ' if o['electric'] else ''}"
                          f"{'within budget' if o['compliant'] else 'not compliant: ' + o['reason']})" for o in found[:6])
        why = c.pop("_need_why", "") if need else ""
        head = ("Choice widget is shown, sorted by the wish, the first fits best" + (f" ({why})" if why else "") + ": ") if ranked else \
            ("Choice widget is shown, the wish could not be checked, sorted by price: " if need else "Choice widget is shown: ")
        label = "Matches your wish" if ranked or isinstance(a.get("automatic"), bool) else "Cars at this station"
        return head + brief, [_offers_widget(c, found, label)]
    if name == "quick_replies":
        c["_chips"] = [{"label": str(o)[:48], "action": {"type": "say", "text": str(o)[:200]}} for o in (a.get("options") or [])[:3]]
        return "Suggested replies set.", []
    if name == "select_car":
        return tool_select(c, a.get("offer_id", ""))
    if name == "answer_question":
        return _act(c, "answer", {"type": "answer", "key": a.get("key"), "value": a.get("value")})
    if name == "note_for_approver":
        c["note"] = c["booking"]["note"] = (a.get("text") or "")[:400]
        _finish(c)  # wie beim Antippen im Chef-Brief: die Frage nach der Begründung ist beantwortet, der Knopf wird frei
        return f"Reason for {EMP['approver']} saved.", []
    if name == "set_protection":
        return tool_protection(c, str(a.get("id", "")))
    if name == "set_mileage":
        return tool_mileage(c, str(a.get("plan", "")))
    if name == "set_extra":
        return tool_extra(c, str(a.get("id", "")), bool(a.get("on", True)))
    if name == "ev_route":
        return tool_ev(c, a.get("destination_city", ""))
    if name == "suggest_extras":
        return tool_extras(c, a.get("items") if isinstance(a.get("items"), list) else None)
    if name == "add_stop":
        return tool_stop(c, str(a.get("city", "")))
    if name == "find_savings":
        return tool_savings(c)
    if name == "return_options":
        return tool_returns(c, str(a.get("back") or ""))
    if name == "approval_brief":
        return tool_brief(c, a.get("reasons") if isinstance(a.get("reasons"), list) else None)
    if name == "show":
        return tool_show(c, a.get("what", ""), a.get("city", ""))
    if name in MORE_TOOLS:  # Gedächtnis und Schalter-Check (weiter unten)
        return MORE_TOOLS[name](c, a)
    return "Unknown tool.", []


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _begin, _end, _join, _pause, _step  # noqa: E402
from .util import _dt, _msg, _when  # noqa: E402
from .offers import _fit, _rst, _safe  # noqa: E402
from .build import _drive  # noqa: E402
from .finish import _finish, _snap  # noqa: E402
from .tools import _offers_widget, _rank_by_need, _search, tool_brief, tool_select, tool_station, tool_times  # noqa: E402
from .returns import tool_return, tool_returns  # noqa: E402
from .options import tool_ev, tool_extra, tool_extras, tool_mileage, tool_protection, tool_savings, tool_show, tool_stop  # noqa: E402
from .actions import _act, _reply, _restore, _save  # noqa: E402
from .booking import TOLERANCE  # noqa: E402
from .prefs import _prefs_line, _wants  # noqa: E402
from .llm import UI_TOOLS  # noqa: E402
from .demo_script import demo_turn  # noqa: E402
