"""Tool-Schema für das Modell (TOOLS). Andere Module hängen eigene Tools beim Import an (TOOLS.append)."""

TOOLS = [
    {"name": "change_trip", "description": "Change the pickup station or the times of the booking. The return is at the pickup station unless you set return_station_query (one-way rental, SIXT includes the one-way price).",
     "parameters": {"type": "object", "properties": {
         "station_query": {"type": "string", "description": "Pickup station, e.g. 'München Flughafen' or 'Nürnberg Hauptbahnhof'"},
         "return_station_query": {"type": "string", "description": "Only if she wants to return the car at a different station, e.g. 'München Flughafen'. The pickup station itself ends the one-way rental."},
         "pickup": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}, "return": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}}}},
    {"name": "return_options", "description": "Return rescue: when the return no longer fits the opening hours (she gets back later, the meeting runs longer, "
     "the station is closed then), calculates real options at SIXT and shows up to three as a widget with prices: next morning at the same station, the same evening "
     "at a station nearby that is open longer (one-way), drop-off at the destination (one-way). Changes nothing in the booking, tapping a row applies it. "
     "Use it instead of silently moving the time and instead of pointing to the hotline.",
     "parameters": {"type": "object", "properties": {"back": {"type": "string", "description": "When she would be back at the pickup location, HH:MM or YYYY-MM-DDTHH:MM. Leave out if she gave no time."}}}},
    {"name": "find_cars", "description": "Search cars at the station and show them as a choice widget. With select=true the best match goes straight into the booking.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Brand or model, e.g. 'Porsche' or 'Golf'"},
         "electric": {"type": "boolean"}, "min_seats": {"type": "integer"}, "min_bags": {"type": "integer", "description": "For lots of luggage or equipment: 4 or more"},
         "budget_only": {"type": "boolean", "description": "Only cars within the company budget"},
         "automatic": {"type": "boolean", "description": "true: only automatic, false: only manual. Hard filter on SIXT data. "
                       "Any gearbox wish ('manual', 'stick shift', 'Schaltwagen', 'Schaltung', 'no automatic') goes here, never into query. "
                       "With select=true the code picks a comparable car with that gearbox and keeps it for this trip. "
                       "SIXT says nothing about petrol or diesel, only electric (electric) and hybrid: say so instead of guessing the fuel."},
         "group": {"type": "string", "enum": ["SUV", "STATION_WAGON", "CONVERTIBLE", "COUPE", "VAN", "SEDAN"]},
         "need": {"type": "string", "description": "Relative or soft wish in her words, measured against the car in the booking, e.g. 'bigger than the Peugeot E-208, more space', "
                  "'sportier', 'more comfortable for long drives'. An internal check then looks at every offer and returns only matching ones, the best first."},
         "sort": {"type": "string", "enum": ["price", "premium"]}, "select": {"type": "boolean"}}}},
    {"name": "set_protection", "description": "Choose a protection package. id from the list 'Protection packages' in the state.", "parameters": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "set_mileage", "description": "Choose a mileage package. plan from the list 'Mileage packages' in the state.", "parameters": {"type": "object", "properties": {"plan": {"type": "string"}}, "required": ["plan"]}},
    {"name": "set_extra", "description": "Add or remove an extra (e.g. child seat, snow chains, navigation). id from the list 'Extras' in the state.",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "on": {"type": "boolean"}}, "required": ["id"]}},
    {"name": "ev_route", "description": "Check whether a route works electric. Shows the route with charging stops and the electric cars at the station.",
     "parameters": {"type": "object", "properties": {"destination_city": {"type": "string"}}}},
    {"name": "select_car", "description": "Put a specific car into the booking. offer_id comes from the result of find_cars.",
     "parameters": {"type": "object", "properties": {"offer_id": {"type": "string"}}, "required": ["offer_id"]}},
    {"name": "answer_question", "description": "Answer an open basic question for the traveller when she has said something about it in the chat. key and possible values are under 'Open questions'.",
     "parameters": {"type": "object", "properties": {"key": {"type": "string", "enum": ["merge", "pickup_late", "return_early", "chain"]},
                                                      "value": {"type": "string", "enum": ["yes", "no", "ok"]}}, "required": ["key", "value"]}},
    {"name": "note_for_approver", "description": "Record the traveller's reason for the manager, e.g. why a more expensive car is needed.",
     "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "quick_replies", "description": "Put two or three short suggested replies as buttons under your message. Always use this when you ask a question.",
     "parameters": {"type": "object", "properties": {"options": {"type": "array", "items": {"type": "string"}, "description": "At most five words each, phrased from the traveller's point of view"}}, "required": ["options"]}},
    {"name": "suggest_extras", "description": "Extras for the trip: shows the extras widget and highlights up to three extras that fit exactly this trip, each with a short reason. "
     "Books nothing. Use it when she asks about extras or when something about the trip suggests an extra (abroad, winter near mountains, passengers, little time after landing). "
     "ids from the list 'Extras' in the state. Without items the default suggestions apply. Don't suggest anything that doesn't fit the trip.",
     "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
         "id": {"type": "string"}, "reason": {"type": "string", "description": "One short sentence, concrete from meeting, place, season, route or passengers. No marketing language."}},
         "required": ["id", "reason"]}}}}},
    {"name": "find_savings", "description": "Savings levers: calculates real cheaper options at SIXT (another station in the same city with the same car, a cheaper car within budget, "
     "one rental day less) and shows the up to three biggest savings as a widget, each one click to apply. Changes nothing in the booking. "
     "Use it for 'can it be cheaper', 'too expensive', 'where can I save'.", "parameters": {"type": "object", "properties": {}}},
    {"name": "approval_brief", "description": "Manager brief: shows as a widget how the request reaches the manager (car, company limit, extra cost compared with the alternative within budget, cost center) "
     "and offers up to three reasons to tap. Only when the booking doesn't fit the company rules. Phrase the reasons from the traveller's point of view, "
     "concrete from meeting, route or passengers, at most 90 characters each, invent nothing.",
     "parameters": {"type": "object", "properties": {"reasons": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "add_stop", "description": "Add another destination to the same trip, e.g. 'afterwards I'm driving on to Zürich'. Recalculates the estimated distance and shows the mileage check and fitting extras.",
     "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "City name, e.g. 'Zürich'"}}, "required": ["city"]}},
    {"name": "show", "description": "Show a widget: stations, protection (protection packages), mileage (mileage check: distance against included kilometres), extras, rules (company rules).",
     "parameters": {"type": "object", "properties": {"what": {"type": "string", "enum": ["stations", "protection", "mileage", "extras", "rules"]}, "city": {"type": "string"}}, "required": ["what"]}},
]
