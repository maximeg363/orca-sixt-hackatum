# Orca: a rental car agent for business trips

Built at **hackaTUM 2026** (Munich, November 2026) for the SIXT challenge "Burn the funnel".
A team project, see [Team](#team) below. Not an official SIXT product.

![Orca with a trip open: the proposal in the middle, the booking on the right](docs/screenshots/trip.png)

## The problem

Small and mid-sized companies rent cars directly at SIXT, but their travel policy lives in a PDF that nobody checks while booking.
There is no travel agency, no approval step and no cost center. Large companies have tools like Concur or Navan for this,
and there the rental car is only the third line after flight and hotel.

## What Orca does

Orca reads the traveller's calendar and has a booking ready before anyone asks for it.

- **Finds the trips.** A language model reads every calendar event and decides whether it needs a car, where it goes
  and whether it is a flight or a train ride. After a flight, the car waits at the destination airport.
- **Builds a complete proposal** from live SIXT offers: station, opening hours, car, mileage package, protection and price.
  Electric cars get a range and charging plan for the actual route.
- **Checks the company rules in code, not in the model.** Budget per day, allowed car groups and protection are checked by
  `trips.check`. The model extracts and writes text, the code decides.
- **Changes the booking through the chat.** "Two of us with lots of luggage" switches to an estate car, the price on the right updates.
- **Asks the manager for approval.** The manager view lists open requests with the reason, the manager approves or declines,
  and the reservation follows.

## Try it

During the hackathon Orca ran against a live SIXT MCP server (stage environment) that SIXT provided for the challenge:
real stations with opening hours, real offers with car photos and prices, one-way fees, mileage and protection packages,
and real test reservations that were cancelled again afterwards. That server was shut down after the event.

So the repo ships an offline demo that needs no keys. It shows the full flow, but it is **not as complete as the original**:
stations, cars and prices are sample data, only a few cars have photos, and reservations are simulated.

```bash
DEMO=1 uv run --with-requirements requirements.txt uvicorn app:app --port 8000
```

Open http://localhost:8000, pick a trip on the left, try the chips and press "Book now".
Then switch to **Markus Brenner** at the top to approve it.

The demo uses a sample calendar (`demo/calendar.json`), a local stand-in for the SIXT server with sample stations, cars
and prices (`sixt_fake.py`, `demo/sixt.json`) and simulated reservation numbers. Free text in the chat needs a language model:
put `ORCA_ANTHROPIC_API_KEY=...` into a `.env` file (see `.env.example`) and restart.

## How it is built

```
Sources            Memory                         Agent                      Surface
calendar, mail ->  facts per trip, person and  -> one case per trip,      -> web app for the traveller
                   company, each with a source    tools, policy check        and the manager
```

| Part | Where | Notes |
|---|---|---|
| HTTP layer | `routes/` | FastAPI, one file per API area, JSON in and out, no business logic |
| Agent and booking | `cases/` | One case per trip, Claude with tool use, approval flow |
| Domain logic | `trips.py`, `rules.py`, `sixt.py`, `charging.py` | Policy check, company rules, SIXT client, charging stops |
| Offline SIXT | `sixt_fake.py` | Same ten tools and response shapes as the real server, swapped in behind `sixt.call` |
| Frontend | `static/` | Plain HTML, CSS and JavaScript, no build step |

More detail: `ARCHITECTURE.md` (file map), `docs/API.md` (API contract), `docs/STORY.md` (problem, persona, decisions).
Most internal notes and code comments are in German, the app itself is in English.

**Tech:** Python, FastAPI, Claude API (tool use, structured output), SIXT MCP server, OpenStreetMap (OSRM routing, Nominatim, tiles),
Google Calendar API, vanilla JavaScript.

## Team

Built by team Orca at hackaTUM 2026:
Maxime ([@maximeg363](https://github.com/maximeg363)),
Alexander Petrovski ([@AlexPtrvs](https://github.com/AlexPtrvs)),
Daniel Jerabek ([@danjer8](https://github.com/danjer8)) and
[@Codekob](https://github.com/Codekob).

During the hackathon most of us worked on one laptop, so the history was corrected afterwards:
commits are attributed to the person who wrote them, shared work carries a `Co-authored-by` line.
Everything after the hackathon (offline demo, this README) is my own follow-up work.

## Running with real services

1. `cp .env.example .env`
2. Language model: set `ORCA_ANTHROPIC_API_KEY`. http://localhost:8000/api/llm shows which model answers, never the key itself.
3. Google Calendar (optional): create an OAuth client of type "Web application" in the Google Cloud Console with the redirect URI
   `http://localhost:8000/auth/callback`, enable the Google Calendar API and put client id and secret into `.env`.
   Without it, set `MOCK_CALENDAR=1` to use the sample calendar.
4. `uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000`
