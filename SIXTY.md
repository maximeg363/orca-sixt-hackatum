# Sixty: outline and use cases

**One line:** Sixty is an AI co-driver inside the SIXT app. It notices that you need a car,
books it after your yes, reacts on its own when plans change, talks to you while you drive
and closes the rental with a bill that has no surprises.

**Pitch line:** Rules detect the moment, the AI decides what to do, the human says yes.

Challenge: hackaTUM 2026, SIXT "Burn the funnel". The challenge names three problems
of today's rental flow, and Sixty answers each of them:

| Problem (from the brief) | Sixty's answer |
|---|---|
| Linear: everyone walks the same 4-step funnel | No funnel. Events of the trip (flight, delay, position, battery) decide what happens next |
| Transactional: it sells products, not trips | Sixty plans for the trip (luggage, roads, parking) and explains every choice in one sentence |
| Screen-bound: the journey ends at a button | Sixty stays until the car is returned: push messages, drive mode with voice, final bill |

---

## 1. Product

Everything happens in the SIXT app on the customer's phone. The app has three tabs:

- **Sixty**: chat with proposal cards and Yes / Change buttons.
- **Drive**: dark, glanceable drive mode (phone in the holder): map, destination, ETA,
  battery, warning banner, a big hold-to-talk button. Opens by itself when the car is unlocked.
- **My trip**: booking (reservation number, status, car, times, protection, price) and the
  flight Sixty is watching.

Proactive messages arrive as push banners at the top of the phone.

Persona for the demo: **Lena**, consultant, flies Munich to Nice on a Monday for a client
meeting in Monaco at 11:00, keeps Tuesday free for the coast, travels alone with one
suitcase and a laptop bag.

---

## 2. Autonomy model

This is the core design rule. It is enforced in code, not only in the prompt.

| Level | What Sixty does | Examples |
|---|---|---|
| **Inform** | acts alone | answers, directions, zone warnings, "your car is on P5" |
| **Propose** | asks, waits for an explicit yes | book, rebook, change car, extend, charging stop |
| **Never alone** | only after the yes, guarded in code | confirm a booking, final cancel |

The `Guard` in `sixty/mcp_bridge.py` blocks every confirm or final cancel call until the
orchestrator grants a one-shot approval after the user tapped Yes. The first cancel call
(which only returns the cancellation cost) is allowed.

---

## 3. Use cases

Each use case: **trigger** (what wakes Sixty), **what Sixty does**, **autonomy level**,
**SIXT MCP calls** (real, on SIXT stage) and **what is mocked**.

### UC1: Trip detected, booking proposal
- **Trigger:** Lena forwards her flight confirmation (`email.flight_confirmation`).
- **Sixty:** plans the rental from the trip: pickup about 15 min after landing, return
  2 h before the flight home, estate car for the luggage, unlimited km for the coast, full
  protection because the Monaco garages are tight. Runs all booking steps up to the
  summary and sends ONE proposal card with a one-sentence reason.
- **Autonomy:** Propose. Confirm only after "Yes, book it".
- **MCP:** suggest location, select location, offers, create booking, mileage, protection,
  add-ons, driver, summary; after yes: confirm.
- **Mocked:** the email itself (god-mode button).

### UC1b: Change before booking
- **Trigger:** Lena taps "Change" or writes anything while a proposal is open.
- **Sixty:** shows the other available cars with prices as quick-reply buttons. Free text
  works too ("something cheaper", "SUV", "basic protection", "Ich hätte gern was Sportlicheres").
  The LLM updates the plan, Sixty runs the booking steps again and sends an updated proposal.
- **Autonomy:** Propose.
- **MCP:** same chain as UC1 with the new choice.

### UC2: Flight delayed, pickup moved
- **Trigger:** `flight.delayed` (+150 min) and the pickup would be earlier than landing + 20 min.
- **Sixty:** proposes to move the pickup to 12:30. The SIXT MCP cannot modify a booking,
  so Sixty: (1) creates a new draft for the new time (this checks availability),
  (2) asks for the cancellation cost of the old booking (first cancel call = quote only),
  (3) shows both to Lena, (4) after yes: confirms the new one FIRST, then cancels the old
  one. Lena is never without a car.
- **Autonomy:** Propose; confirm and cancel are guarded.
- **Mocked:** the flight status feed.

### UC3: Unlock and drive, first EV
- **Trigger:** `vehicle.unlocked`. The app switches to drive mode.
- **Sixty:** greets by voice. Lena asks "This is my first electric car, how do I charge it?".
  Sixty answers in two short sentences (port rear left, charge card in the app, fast
  charger at Cap d'Ail on the way).
- **Autonomy:** Inform.
- **Tools (local, mocked):** vehicle manual, chargers on route, vehicle status.

### UC4: Restricted zone ahead
- **Trigger:** position update, the route enters a limited traffic zone within ~1 km
  (geofence, rule-based, fires once).
- **Sixty:** warns by voice and with a banner (fines are passed on to the renter) and
  reroutes to the car park next to it.
- **Autonomy:** Inform.
- **Mocked:** position, zones (Villefranche old town, Monaco-Ville).

### UC5: Battery low before return
- **Trigger:** on the way back, battery <= return minimum + 10 % and < 25 km to the return.
- **Sixty:** proposes a fast charger 2 min off the route, 10 min of charging is enough,
  otherwise a charging fee is added. Lena says "yes" by voice.
- **Autonomy:** Propose.
- **Mocked:** battery, chargers.

### UC6: Car returned, final bill
- **Trigger:** `vehicle.returned`.
- **Sixty:** sends the final bill right away: car, rental period, protection, battery at
  return, fines/extra fees (none), total. Every line explained. Answers the main pain point
  in SIXT reviews: damage and fee letters weeks after the return.
- **Autonomy:** Inform.
- **Idea:** call `get booking` on MCP before sending, so the trace shows the real record.

### UC7: Extend by voice (bonus)
- **Trigger:** Lena says "Can I keep the car another day?".
- **Sixty:** sends an extension proposal to the phone (same new-draft-then-cancel logic as UC2).
- **Autonomy:** Propose.

### Ideas not built yet
- Calendar as a second trigger (meeting in another city, no rental yet).
- Weather trigger: snow in the mountains, propose winter tyres or AWD.
- Context trigger: three colleagues in the calendar invite, propose a van.
- Damage report by photo during the rental (guided, shows what the protection covers).
- Zero-dispute handover: photo scan at pickup and return, diff of the car's condition.

---

## 4. Demo script (about 4 minutes)

1. **Problem (30 s):** today's rental is a form. After the button you are alone: delays,
   unknown EV, fines, surprise bills.
2. **UC1 (45 s):** forward the email, proposal appears, tap Yes, real reservation number
   from SIXT stage. Optional: tap Change and pick another car.
3. **UC2 (45 s):** god mode "Flight delayed", push banner on the phone, Move it. Point at
   the trace: new booking first, then cancel.
4. **UC3 + UC4 (75 s):** unlock, drive mode, ask about charging live by voice, zone warning
   comes on its own.
5. **UC5 + UC6 (30 s):** charging stop by voice, final bill.
6. **Close (15 s):** autonomy table and architecture: rules detect, AI decides, human says yes.

Keep a recorded backup video in case stage or the gateway is slow.

---

## 5. Architecture

```
god mode / user / mock world
        |  Event            (sixty/events.py)
        v
  triggers.py     deterministic rules, no LLM ("delay hits the pickup?", "zone ahead?")
        |  action
        v
  orchestrator.py Sixty: LLM decisions, MCP bookings, UI messages
        |                       |
        v                       v
  llm.py (gateway / fake)   mcp_bridge.py (SIXT stage / mock) + Guard
        |
        v
  GET /events (Server-Sent Events)  ->  static/index.html (phone, god mode, trace)
```

Why rules without LLM for triggers: position events arrive constantly. Asking the model
each time would burn the 60 requests/min limit and make Sixty chatty. Rules are cheap,
reliable and fire once (`state.warned`).

Why the LLM drives the MCP steps: the agent reads the real tool schemas from the server,
so we do not hard-code tool names or argument shapes.

### Files

| File | What it does |
|---|---|
| `sixty/events.py` | event types and UI message format (channels: phone, car, trace, state) |
| `sixty/state.py` | trip state: flight, booking, open proposal, car |
| `sixty/triggers.py` | when Sixty acts; thresholds at the top |
| `sixty/orchestrator.py` | what Sixty does; one handler per action (`on_plan_trip`, `on_propose_rebook`, ...) |
| `sixty/prompts.py` | all prompts incl. autonomy rules |
| `sixty/agent.py` | generic tool-calling loop with live trace |
| `sixty/mcp_bridge.py` | real MCP client, local mock server, Guard |
| `sixty/llm.py` | gateway client (OpenAI compatible, rate limited), fake mode |
| `sixty/fakes.py` | scripted LLM answers for offline mode |
| `sixty/mock_world.py` | route Nice to Monaco, chargers, zones, vehicle manual |
| `sixty/server.py` | FastAPI: SSE stream, god-mode, user and voice endpoints |
| `static/index.html` | demo screen: SIXT app on an iPhone, god mode, agent trace |

### API

| Endpoint | Purpose |
|---|---|
| `GET /events` | live UI messages (SSE), replays the story so far |
| `POST /god/trip`, `/god/delay?minutes=`, `/god/unlock`, `/god/drive?to=&battery=`, `/god/step`, `/god/return`, `/god/reset` | world events for the demo |
| `POST /user/action {"action": "yes" \| "no"}` | proposal buttons |
| `POST /user/message {"text"}` | phone chat |
| `POST /voice {"text"}` | speech in drive mode (already transcribed) |
| `GET /state` | current trip state |

UI message shape (what the frontend receives):

```json
{"channel": "phone", "kind": "message", "text": "...", "via": "Push notification",
 "card": {"kicker": "My suggestion", "title": "BMW i5 Touring or similar",
          "rows": [{"k": "Pickup", "v": "Mon 09:55"}], "why": "..."},
 "actions": [{"id": "yes", "label": "Yes, book it"}, {"id": "say:Take the BMW X3", "label": "BMW X3"}]}
{"channel": "car", "kind": "say", "who": "sixty", "text": "...", "alert": {"title": "...", "text": "..."}}
{"channel": "car", "kind": "status", "lat": 43.7, "lon": 7.3, "battery": 58, "destination": "...", "eta": "14 min"}
{"channel": "trace", "tag": "mcp", "text": "confirm_booking {...}"}
```

---

## 6. Run it

```bash
bash start.sh          # offline: mock SIXT + fake LLM, no tokens
bash start.sh real     # real: export LLM_GW_API_KEY=... first
python scripts/smoke_test.py      # whole story in a few seconds, run after every change
python scripts/inspect_mcp.py     # list the real SIXT MCP tools and schemas
```

Delete your test bookings on SIXT stage when done (SIXT asks for it).

---

## 7. Status and open tasks

| Area | Status |
|---|---|
| UC1 to UC7 end to end (offline) | done, covered by `scripts/smoke_test.py` |
| Real SIXT MCP + gateway | to test: run `inspect_mcp.py`, then `start.sh real` and UC1 |
| Demo screen (phone, drive mode, push banners, trace) | done |
| Restart demo button | done |
| Car drives the route by itself (animation) | open |
| Natural TTS voice for drive mode | open |
| German / English answers depending on the user | open (one line in `prompts.PERSONA`) |
| `get booking` call before the final bill | open |
| Pitch deck + backup video | open |

Suggested split:

| Who | Files | First goal |
|---|---|---|
| A: agent + MCP | `orchestrator.py`, `prompts.py`, `mcp_bridge.py` | UC1 and UC2 run against SIXT stage |
| B: world + triggers | `mock_world.py`, `triggers.py`, `server.py` | route animation, more triggers (weather, calendar) |
| C: frontend | `static/` | polish, autoplay for the pitch |
| D: voice + pitch | `prompts.VOICE`, voice part of the frontend | better voice, pitch script, backup video |

With `SIXTY_LLM=fake SIXTY_MCP=mock`, B, C and D can work without touching the token budget.
