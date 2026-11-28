"""Regel-Agent (Plan B ohne Modell): versteht Deutsch und Englisch per Regeln."""

import re
from datetime import timedelta

from .config import EMP, PLACES


def _clock(m) -> str:
    h = int(m.group(1))
    if re.search(r"p\.?m\b", m.group(0)) and h < 12:  # englisch: "9pm", "9:30 pm"
        h += 12
    return f"{h:02d}:{int(m.group(2) or 0):02d}"


# Englische Ortsnamen auf die Schlüssel aus demo/chat.json abbilden ("Munich" ist "münchen")
EN_PLACES = {"munich": "münchen", "nuremberg": "nürnberg", "cologne": "köln", "vienna": "wien", "zurich": "zürich",
             "hanover": "hannover", "dusseldorf": "düsseldorf", "wurzburg": "würzburg"}


_GROUP = {"zweit": 2, "dritt": 3, "viert": 4, "fünft": 5, "sechst": 6, "siebt": 7,
          "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}  # "zu dritt" und "three of us"


def _en_places(t: str) -> str:
    return re.sub(r"\b(" + "|".join(EN_PLACES) + r")\b", lambda m: EN_PLACES[m.group(1)], t)


def _agent_rules(c: dict, text: str) -> tuple:
    """Regelbasierter Agent: erkennt die häufigen Wünsche (Deutsch und Englisch) und nutzt dieselben Tools wie das Modell."""
    t = _en_places(text.lower())
    b = c["booking"]
    parts, widgets = [], []

    def add(res):
        if res[0]:
            parts.append(res[0])
        widgets.extend(res[1])

    pre = _rules_pre(c, text)  # Gewohnheit merken, Auto ist zurück, Angebot am Schalter (weiter unten)
    if pre:
        return pre
    if (c.get("chain") or {}).get("state") == "open" and re.search(r"durchmiet|eine miete|zusammenleg|getrennt|zwei mieten|keep (?:the car|it) through|one rental|separate|two rentals", t):
        return _chain_apply(c, not re.search(r"getrennt|zwei mieten|\bnicht\b|\bnein\b|separate|two rentals|\bnot\b|\bno\b|don't", t))  # Antwort auf den Vorschlag zum Durchmieten

    dest = None
    m = re.search(r"\b(?:nach|to)\s+([a-zäöüß]+)", t)
    if m and m.group(1) in PLACES:
        dest = m.group(1)

    # Station: "am Flughafen München", "ab Hauptbahnhof Nürnberg", "Abholung in Stuttgart"
    kind = "Flughafen" if re.search(r"flughafen|airport", t) else "Hauptbahnhof" if re.search(r"bahnhof|hbf|train station|central station", t) else ""
    city = _city(t, skip=dest or "")
    # Rückgabe an einer anderen Station (Einweg): "ich gebe am Flughafen München ab", "Rückgabe in Friedrichshafen"
    drop = re.search(r"abgeben|abgabe|zurückgeben|rückgabe|\bgebe\b[^.!?]{0,40}\b(?:ab|zurück)\b|drop\w* (?:it |the car )?off|\breturn\b|hand (?:it |the car )?back", t) and not re.search(r"abhol|pick\w* ?up", t)
    if city and drop:
        add(tool_return(c, query=f"{city.title()} {kind}".strip()))
    elif city and (kind or re.search(r"abhol|ausborgen|ausleihen|mieten ab|station|pick\w* ?up|rent from|collect", t)) and city != dest:
        add(tool_station(c, f"{city.title()} {kind}".strip()))
    elif re.search(r"andere station|station wechseln|welche station|other station|different station|change (?:the )?station|which station", t):
        add(tool_show(c, "stations", city or ""))

    # Zeiten
    np = nr = None
    m = re.search(r"(?:abhol\w*|hole?n?|pick\w* ?up|collect\w*)\D{0,12}?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)?", t)
    if m and int(m.group(1)) < 24:
        np = b["pickup"][:11] + _clock(m)
    m = re.search(r"(?:rückgabe|zurück\w*|abgeben|abgabe|return\w*|back|drop\w* ?off)\D{0,12}?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)?", t)
    if m and int(m.group(1)) < 24:
        nr = b["return"][:11] + _clock(m)
    if re.search(r"tag länger|einen tag mehr|verlänger|day longer|one more day|extra day|extend", t):
        nr = _iso(_dt(nr or b["return"]) + timedelta(days=1))
    if re.search(r"vorabend|abend vorher|am vortag|tag vorher|evening before|night before|day before", t):
        np = _iso((_dt(b["pickup"]) - timedelta(days=1)).replace(hour=17, minute=30))
    # Rückgabe-Retter: sie kommt später zurück, oder die Wunschzeit liegt außerhalb der Öffnungszeiten.
    # Dann echte Auswege zeigen, statt die Zeit still auf die Schließzeit zu schieben.
    late = not np and not (city and drop) and re.search(
        r"\b(?:komme|bin|lande|schaffe)\b[^.!?]{0,30}\berst\b|\berst\b[^.!?]{0,30}\b(?:zurück|wieder da|fertig)\b|dauert\w* länger|länger dauern|zieht sich"
        r"|verspät|später zurück|zu spät zurück|nicht rechtzeitig zurück|rückgabe\b[^.!?]{0,30}(?:schaff|klappt nicht|zu knapp|zu früh)|schaffe\b[^.!?]{0,30}rückgabe"
        r"|\b(?:only|not)\b[^.!?]{0,20}\bback\b|won't be back|running late|take[sn]? longer|runs? (?:over|late|longer)|back late|later back"
        r"|\bdelayed\b|won't make (?:it|the return)|can't make (?:it|the return)|return is too early", t)
    if late:
        clk = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)", t)
        said = _clock(clk) if clk and int(clk.group(1)) < 24 else ""
        back = _back_time(c, said)[0]
        if said and _rst(b)["hours"] and _is_open(_rst(b), _iso(back)):
            nr = _iso(back)  # die Station hat dann noch offen: einfach die Rückgabe verschieben
        else:
            add(tool_returns(c, said))
            nr = None
    elif nr and _fit(_rst(b), nr, "return") != nr:
        add(tool_returns(c, nr))
        nr = None
    if np or nr:
        add(tool_times(c, np, nr))

    # Weiteres Ziel auf derselben Fahrt: "danach noch nach Zürich"
    m = re.search(r"(?:weiter|danach|anschließend|anschliessend|abstecher|außerdem|ausserdem|noch|then|afterwards|after that|also|detour|on)\b[^.!?]{0,40}?\b(?:nach|to)\s+([a-zäöüß]+)", t)
    if m and m.group(1) in PLACES and m.group(1) != c.get("dest"):
        add(tool_stop(c, m.group(1)))
    m = re.search(r"\bzu\s+(zweit|dritt|viert|fünft)\b|(\d)\s*(?:personen|leute|kollegen|people|persons|colleagues)|\b(two|three|four|five)\s+of\s+us\b", t)
    if m:
        c["riders"] = _GROUP.get(m.group(1) or m.group(3) or "", 0) or int(m.group(2) or 0)

    # Elektrisch?
    if re.search(r"e-?auto|elektr|lade|reichweite|e-?tankstelle|stromer|electric|\bevs?\b|charg|\brange\b", t):
        add(tool_ev(c, dest or ""))
    else:
        # Autowunsch
        group = next((g for k, g in (("suv", "SUV"), ("kombi", "STATION_WAGON"), ("estate", "STATION_WAGON"), ("cabrio", "CONVERTIBLE"), ("convertible", "CONVERTIBLE"),
                                      ("coup", "COUPE"), ("van", "VAN"), ("minivan", "VAN"), ("bus", "VAN"), ("limousine", "SEDAN"), ("sedan", "SEDAN"), ("saloon", "SEDAN"))
                      if re.search(rf"\b{k}", t)), "")
        seats = 0
        m = re.search(r"(\d)\s*(?:personen|leute|sitze|sitzer|kollegen|people|persons|seats|seater|colleagues)|zu\s+(\w+)|\b(\w+)\s+of\s+us\b", t)
        if m:
            seats = int(m.group(1)) if m.group(1) else _GROUP.get(m.group(2) or m.group(3), 0)
        brands = [w for w in re.findall(r"[a-zäöü0-9\-]+", t) if any(w in (o["title"].lower().split()) for o in (_safe(lambda: offers_for(b, full=True)) or offers_for(b))) and len(w) > 2]
        if "volkswagen" in t:
            brands.append("vw")
        if brands or group or seats > 4:
            found = _search(c, " ".join(brands), min_seats=seats, group=group)
            if not found:
                parts.append("A car like that isn't available at this station for these dates.")
                add(tool_show(c, "offers"))
            elif len(found) == 1 or re.search(r"\b(nimm|buch|will|möchte|hätte|lieber|gib mir|am liebsten|take|book|want|rather|prefer|give me|i'd like|i would like)\b", t):
                add(tool_select(c, found[0]["id"]))
                if len(found) > 1:
                    widgets.append(_offers_widget(c, found, "More matches"))
            else:
                parts.append("Here's what I found. Tap one and I'll update the booking.")
                widgets.append(_offers_widget(c, found, "Matches at this station"))
        elif re.search(r"günstig|billig|sparen|zu teuer|preiswert|cheap|save|too expensive|less expensive|lower price", t):
            ok = [o for o in _search(c) if o["compliant"] and (o["passengers"] or 0) >= 4]
            if ok and re.search(r"\b(nimm|buch|gib mir|take|book|give me)\b", t):  # "nimm das günstigste": direkt umstellen
                add(tool_select(c, ok[0]["id"]))
            else:  # "geht das günstiger?": Sparhebel zeigen
                add(tool_savings(c))
        elif re.search(r"zu klein|größer|grösser|mehr platz|gepäck|material|koffer|kombi|geräumig|too small|bigger|larger|more (?:space|room)|luggage|baggage|bags|suitcase|equipment|roomy|estate", t):
            pool = (_safe(lambda: offers_for(b, full=True)) or _search(c))
            roomy = _rank_by_need(c, pool, t) or _bigger_rule(c, [o for o in pool if o["compliant"]])
            roomy = [o for o in roomy if (o["passengers"] or 0) >= seats]
            if roomy:
                parts.append("These cars have a lot more space and are within budget. Tap one and I'll update the booking.")
                widgets.append(_offers_widget(c, roomy, "More space, within budget"))
            else:
                add(tool_show(c, "offers"))
        elif re.search(r"premium|luxus|schick|bequem|luxury|fancy|comfortable", t):
            add(tool_show(c, "premium"))
        elif re.search(r"ander\w* auto|andere wagen|alternativ|auswahl|welche autos|other cars?|different car|which cars|options", t):
            add(tool_show(c, "offers"))

    if re.search(r"vollkasko|vollschutz|selbstbeteiligung|versicher|schutz|insurance|protection|deductible|excess|full cover", t):
        if re.search(r"vollkasko|vollschutz|ohne selbst|full (?:cover|protection)|(?:no|zero) (?:deductible|excess)", t) and re.search(r"\b(nimm|buch|will|möchte|bitte|dazu|take|book|want|please|add)\b", t):
            full = next((p for p in b["options"]["protection"] if re.search(r"keine selbst|no deductible|no excess|zero", p["text"].lower())), None)
            add(tool_protection(c, full["id"]) if full else tool_show(c, "protection"))
        else:
            add(tool_show(c, "protection"))
    if re.search(r"kilometer|\bkm\b|freikilometer|mileage|\bmiles\b", t):
        add(tool_show(c, "mileage"))
    if re.search(r"schneekette|kindersitz|navi|skiträger|extras|zusatzfahrer|ausstattung|mitfahr|abwechseln|brauche ich noch|snow chain|child seat|sat ?nav|ski rack|additional driver|take turns|do i need", t) and not any(w.get("type") == "extras" for w in widgets):
        add(tool_show(c, "extras"))
    if re.search(r"richtlinie|regel|darf ich|erlaubt|budget|policy|rules?\b|am i allowed|allowed", t) and not parts:
        add(tool_show(c, "rules"))

    if not parts and not widgets:
        if re.search(r"\b(buchen|buch das|buche|passt so|passt\b|ok\b|okay|mach das so|bestätigen|book|confirm|looks good|go ahead|that's fine|sounds good)", t):
            if b["can_checkout"]:
                return ("Then all it takes is your click. After that the booking goes to " + EMP["approver"] + " for approval.", [],
                        [{"label": "Book now", "action": {"type": "checkout"}}])
            return "Sure. I just need one more answer from you first.", []
        if b["check"]["notes"] and len(text) > 12:
            c["note"] = text
            return f"Thanks, I'll pass that reason on to {EMP['approver']}.", []
        if re.search(r"hallo|hi\b|hey|danke|hello|thanks|thank you", t):
            return "Happy to help. Just tell me what you'd like to change about the booking.", []
        return ("I'm not sure I understood that. I can change the car, the station, the times and the protection, "
                "or check whether the trip works electric.", [],
                [{"label": "Show other cars", "action": {"type": "show", "what": "offers"}},
                 {"label": "Can I go electric?", "action": {"type": "show", "what": "ev"}},
                 {"label": "Show company rules", "action": {"type": "show", "what": "rules"}}])
    return " ".join(parts), widgets


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _city, _dt, _iso  # noqa: E402
from .offers import _fit, _is_open, _rst, _safe, offers_for  # noqa: E402
from .tools import _bigger_rule, _offers_widget, _rank_by_need, _search, tool_select, tool_station, tool_times  # noqa: E402
from .returns import _back_time, tool_return, tool_returns  # noqa: E402
from .chain import _chain_apply  # noqa: E402
from .options import tool_ev, tool_protection, tool_savings, tool_show, tool_stop  # noqa: E402
from .prefs import _rules_pre  # noqa: E402
