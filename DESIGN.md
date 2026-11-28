---
name: Orca für SIXT business
description: Buchungs-Arbeitsplatz im SIXT-Look. Die Buchung steht schon da, der Chat verändert sie sichtbar.
colors:
  orange: "#ff5f00"
  orange-hover: "#ff7424"
  orange-press: "#e55500"
  orange-soft: "#fff0e6"
  orange-ink: "#8f3300"
  orange-on-black: "#ff9a57"
  black: "#1a1a1a"
  black-2: "#232325"
  black-3: "#2f2f32"
  black-line: "#3a3a3e"
  on-black: "#ffffff"
  on-black-2: "#c3c4c9"
  on-black-3: "#94959b"
  ground: "#f2f2f4"
  surface: "#ffffff"
  line: "#e1e1e5"
  line-strong: "#cfcfd5"
  ink: "#1a1a1a"
  ink-2: "#4b4c52"
  ink-3: "#696a71"
  ok: "#0f7a55"
  ok-soft: "#e4f4ed"
  ok-on-black: "#7fe0b4"
  danger: "#b42318"
  danger-soft: "#fdecea"
  danger-on-black: "#ffb4ab"
typography:
  display:
    fontFamily: "HelveticaNeue-CondensedBlack, Helvetica Neue Condensed Black, Roboto Condensed, Arial Narrow, Helvetica Neue, Arial, sans-serif"
    fontSize: "clamp(40px, 6.2vw, 76px)"
    fontWeight: 900
    lineHeight: 0.96
    letterSpacing: "0.008em"
  price:
    fontFamily: "HelveticaNeue-CondensedBlack, Helvetica Neue Condensed Black, Roboto Condensed, Arial Narrow, Helvetica Neue, Arial, sans-serif"
    fontSize: "56px"
    fontWeight: 900
    lineHeight: 0.84
    letterSpacing: "0.004em"
    fontFeature: "tnum"
  headline:
    fontFamily: "HelveticaNeue-CondensedBlack, Helvetica Neue Condensed Black, Roboto Condensed, Arial Narrow, Helvetica Neue, Arial, sans-serif"
    fontSize: "40px"
    fontWeight: 900
    lineHeight: 0.96
    letterSpacing: "0.008em"
  section:
    fontFamily: "HelveticaNeue-CondensedBlack, Helvetica Neue Condensed Black, Roboto Condensed, Arial Narrow, Helvetica Neue, Arial, sans-serif"
    fontSize: "20px"
    fontWeight: 900
    lineHeight: 1
    letterSpacing: "0.04em"
  figure:
    fontFamily: "HelveticaNeue-CondensedBlack, Helvetica Neue Condensed Black, Roboto Condensed, Arial Narrow, Helvetica Neue, Arial, sans-serif"
    fontSize: "24px"
    fontWeight: 900
    lineHeight: 1
    letterSpacing: "0.012em"
    fontFeature: "tnum"
  title:
    fontFamily: "Helvetica Neue, Helvetica, Arial, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Helvetica Neue, Helvetica, Arial, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "Helvetica Neue, Helvetica, Arial, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.3
  meta:
    fontFamily: "Helvetica Neue, Helvetica, Arial, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.4
rounded:
  radius-sm: "8px"
  radius: "12px"
  sheet: "18px"
  bubble: "22px"
  field: "28px"
  pill: "960px"
spacing:
  tight: "8px"
  row: "12px"
  card: "16px"
  column: "20px"
  thread: "28px"
  lane: "32px"
components:
  cta:
    backgroundColor: "{colors.orange}"
    textColor: "{colors.black}"
    rounded: "{rounded.radius}"
    height: "58px"
    padding: "0 16px"
  cta-hover:
    backgroundColor: "{colors.orange-hover}"
  cta-active:
    backgroundColor: "{colors.orange-press}"
  cta-disabled:
    backgroundColor: "{colors.line}"
    textColor: "{colors.ink-2}"
  button-primary:
    backgroundColor: "{colors.orange}"
    textColor: "{colors.black}"
    rounded: "{rounded.radius-sm}"
    padding: "11px 18px"
  button-dark:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
    rounded: "{rounded.radius-sm}"
    padding: "11px 18px"
  button-dark-hover:
    backgroundColor: "{colors.black-3}"
  button-line:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.radius-sm}"
    padding: "11px 18px"
  chip:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "8px 16px"
    height: "40px"
  chip-hover:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
  chip-go:
    backgroundColor: "{colors.orange}"
    textColor: "{colors.black}"
    rounded: "{rounded.pill}"
  widget-action:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
    rounded: "{rounded.pill}"
    padding: "8px 18px"
    height: "40px"
  widget:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.radius}"
    width: "640px"
  offer-card:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
    rounded: "{rounded.radius}"
    width: "240px"
    height: "252px"
  user-bubble:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
    typography: "{typography.body}"
    rounded: "{rounded.bubble}"
    padding: "11px 18px"
  composer-input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.field}"
    padding: "15px 64px 15px 22px"
    height: "56px"
  case-item:
    backgroundColor: "{colors.black}"
    textColor: "{colors.on-black}"
    rounded: "{rounded.radius}"
    padding: "13px 12px 13px 10px"
  case-item-hover:
    backgroundColor: "{colors.black-2}"
  case-item-current:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
  role-switch:
    backgroundColor: "{colors.black-2}"
    textColor: "{colors.on-black-2}"
    rounded: "{rounded.pill}"
    padding: "4px"
  role-switch-selected:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
---

# Design System: Orca für SIXT business

Stand: 28.11.2026, abgeleitet aus dem gebauten Stand von `static/styles.css`, `static/index.html` und `static/app.js`. Die Tokens stehen oben in `styles.css` unter `:root` und sind die einzige Quelle. Eine weitere Ansicht (SIXT-Nachfrageübersicht) ist in Arbeit und hier noch nicht erfasst. Sie baut auf denselben Tokens auf. Was sie neu einführt, wird nach ihrem Bau nachgetragen.

## Overview

**Creative North Star: "Der Schalter bei Nacht"**

Die Welt ist SIXT. Eine fast schwarze Schale (Kopfzeile, Fahrtenschiene, Fahrzeugbühne) umschließt helle Arbeitsflächen: der Chat liegt auf kühlem Hellgrau, die Buchung und alle Widgets auf Weiß. Orange ist selten und meint immer dasselbe: hier wird es verbindlich, oder hier läuft gerade etwas. Fahrzeugnamen, Preise und Bereichstitel stehen in schmalen, fetten Versalien, alles andere in einer ruhigen Grotesk.

Die Oberfläche ist ein Arbeitsplatz, keine Verkaufsseite. Die Dichte ist mittel: drei Spalten, jede mit einer Aufgabe. Schrift im Fließtext ist mit 17px bewusst groß, weil das Produkt auf einem Beamer gezeigt wird. Die einzige Fläche, die sich Inszenierung erlaubt, ist die dunkle Fahrzeugbühne mit Lichtkegel hinter dem freigestellten Auto.

Bewegung ist Auskunft. Ändert der Chat die Buchung, wechselt rechts das Auto, der Preis zählt um, die geänderte Zeile leuchtet einmal auf. Jeder Druck antwortet sofort.

**Key Characteristics:**
- Schwarze Schale, weiße Arbeitsflächen, kühles Hellgrau als Grund
- Ein Orange, schwarze Schrift darauf
- Schmale fette Versalien für Fahrzeug, Preis und Bereichstitel
- Die Fahrzeugbühne als einzige Signatur-Fläche
- Pillen für Schalter und Chips, 12px für Karten, Haarlinien statt Rahmen
- Federnde, unterbrechbare Bewegung mit sofortiger Druckantwort

## Colors

Drei Neutralfamilien (Schwarz, Tinte, Linie) und ein einziger Akzent. Grün und Rot tragen nur Status.

### Primary
- **SIXT-Orange** (`orange`, mit `orange-hover` und `orange-press`): die eine verbindliche Aktion je Ansicht ("Jetzt buchen", "Freigeben", "Mit Google Kalender verbinden", der Buchen-Chip `chip-go` im Chat) und Live-Zustände (Zähler im Rollenumschalter, pulsierender Punkt in der Schiene, laufender Schritt der Freigabe, Punkt vor offenen Fragen). Dazu Fokusring, Textauswahl und Schreibmarke.
- **Orange als Warnton** (`orange-soft` als Fläche, `orange-ink` als Schrift): "über der Firmenregel" und "wartet auf Freigabe". Im Regelhinweis, im Regelstatus über dem Knopf, bei Kilometer-Überhang, an der Fahrzeugkarte. Auch das kurze Aufleuchten einer geänderten Zeile nutzt `orange-soft`.
- **Orange auf Schwarz** (`orange-on-black`): Statustext in der Schiene, wenn etwas wartet oder der Agent sich gemeldet hat.

### Neutral
- **Schalenschwarz** (`black`, `black-2`, `black-3`, `black-line`): Kopfzeile, Schiene, Nutzerblase, dunkle Knöpfe, gewählte Zustände in Widgets. `black-2` ist Hover und Rille des Rollenumschalters, `black-3` Hover dunkler Knöpfe, `black-line` die Haarlinie auf Schwarz.
- **Schrift auf Schwarz** (`on-black`, `on-black-2`, `on-black-3`): Haupttext, Nebentext, Beiwerk und Icons. Auf der Bühne zusätzlich Weiß mit 82 % und 62 % Deckkraft (`--on-stage-2`, `--on-stage-3`).
- **Grund** (`ground`): Chatfläche, Chef-Ansicht, Hover in Zeilen, ruhige Pillen.
- **Fläche** (`surface`): Widgets, Buchungsspalte, Eingabefeld, die gewählte Fahrt in der Schiene.
- **Linien** (`line`, `line-strong`): Haarlinien und Trenner, die stärkere für Feldränder und Chips.
- **Tinte** (`ink`, `ink-2`, `ink-3`): Haupttext, Nebentext, Beiwerk. `ink-3` ist die hellste Schrift auf Weiß und Grund und bleibt dort über 4,5:1.

### Secondary
Nur Status, kein zweiter Akzent.
- **Grün** (`ok`, `ok-soft`, `ok-on-black`): passt zu den Regeln, freigegeben, günstiger.
- **Rot** (`danger`, `danger-soft`, `danger-on-black`): abgelehnt, Fehler, Löschen im Hover.

### Named Rules
**Die Ein-Orange-Regel.** Eine orange Fläche, die man drücken kann, ist immer die verbindliche Aktion der Ansicht: buchen, freigeben, verbinden. Buchen erscheint zweimal, als Knopf in der Buchung und als Chip im Chat, und meint beide Male dasselbe. Senden, Auswählen, Wechseln sind schwarz. In den Einstellungen gibt es darum keine orange Fläche: der gewählte Schutz-Standard, der Schalter der Vollmacht, die gewählte Person und der Bereich sind schwarz, Orange trägt dort nur der Live-Punkt neben "Erteilt".

**Die Schwarz-auf-Orange-Regel.** Schrift auf Orange ist immer `black`, nie Weiß. Weiß erreicht dort nur 3:1, Schwarz knapp 6:1.

**Die Status-Regel.** Grün und Rot sind nie Schmuck. Ein Status steht immer als Zeichen plus Text, nie als Farbe allein.

## Typography

**Display Font:** Helvetica Neue Condensed Black (Systemschrift, Rückfall Roboto Condensed, Arial Narrow, Arial)
**Body Font:** Helvetica Neue (Rückfall Helvetica, Arial, system-ui)

**Character:** Laute, schmale Versalien für das, was man aus der Distanz lesen muss, daneben eine sachliche Grotesk in drei Größen. Keine Webfonts, nichts wird aus dem Netz geladen.

### Hierarchy
- **Display** (900, schmal, Versalien, clamp(40px, 6.2vw, 76px), Zeilenhöhe 0.96): die Zeile auf dem Verbinden-Bildschirm.
- **Preis** (900, schmal, 56px, Zeilenhöhe 0.84, Tabellenziffern): Gesamtpreis im Fuß der Buchung. 48px bei niedriger Höhe, 50px unter 1240px, 32px in der mobilen Leiste. Freigabekarte 40px.
- **Headline** (900, schmal, Versalien, 40px, Zeilenhöhe 0.96): Fahrzeugname auf der Bühne (34px auf kleineren Flächen), leerer Chat.
- **Bereichstitel** (900, schmal, Versalien, 20px bis 28px, Laufweite 0.03em bis 0.04em): "Fahrten", "Freigaben", Markenname.
- **Zahl und Urteil** (900, schmal, 21px bis 26px, Laufweite 0.012em, Tabellenziffern): Fahrzeugname und Preis auf der Fahrzeugkarte, Kennzahlen im Widget, Urteil im E-Routen-Widget, Ersparnis, Tageszahl in der Schiene (32px).
- **Title** (700, 20px bis 22px, Zeilenhöhe 1.2, Laufweite -0.01em): Titel des Termins im Chatkopf und in der Freigabe. Bewusst Grotesk, keine Versalien.
- **Body** (400, 17px, Zeilenhöhe 1.55, höchstens 62 Zeichen): Text des Agenten, Nutzerblase (1.45), Eingabe.
- **Label** (700, 15px, Zeilenhöhe 1.3): Widget-Titel, Zeilentitel, Chips (600), Werte in der Buchung, Knöpfe.
- **Meta** (400 bis 700, 13px, Zeilenhöhe 1.4): Nebeninfo, Fußnoten, Status in der Schiene. Kleinste Größe, darunter gibt es nichts.

### Named Rules
**Die Versalien-Regel.** Versalien in der Display-Schrift gehören Fahrzeugnamen, Preisen, Kennzahlen und Bereichstiteln. Namen von Personen, Termintitel und Fließtext stehen in normaler Schrift.

**Die Drei-Größen-Regel.** Text läuft in 17, 15 und 13. Der Buchen-Knopf darf 19.

**Die Ziffern-Regel.** Preise, Zeiten, Kilometer und Zähler tragen `font-variant-numeric: tabular-nums`, damit beim Umzählen nichts springt.

## Layout

Die App füllt genau die Fensterhöhe (`100dvh`), jede Spalte scrollt für sich. Kopfzeile 60px (`--top`).

- **Arbeitsplatz der Reisenden:** drei Spalten, Schiene 320px, Chat flexibel, Buchung 420px. Unter 1240px: 272px und 372px.
- **Chat:** Nachrichten in einer Spur von 720px (`--lane`), mittig, Abstand zwischen Nachrichten 28px, Seitenrand 32px. Kopf und Eingabe liegen über dem Verlauf. Widgets höchstens 640px breit.
- **Buchung:** von oben nach unten Bühne, Fakten in zwei Spalten, Fuß. Die Bühne gibt in der Höhe zuerst nach (176px bis 348px), der Fuß mit Regelstatus, offenen Punkten, Preis und Knopf bleibt immer sichtbar.
- **Chef-Ansicht:** eine Spalte, höchstens 1080px, mittig. Eine Arbeitsliste: Kopf (Titel, Einleitungssatz, Zeile "Deine Vorgaben"), offene Anfragen, dann "Entschieden". Freigabekarte mit Bühne links (380px) und Inhalt rechts. Unter 800px Höhe rücken die Vorgaben rechts neben Titel und Einleitungssatz und die Karte rückt enger zusammen, damit "Freigeben" ohne Scrollen zu sehen ist.
- **Einstellungen:** höchstens 1180px, Navigation 230px (oben der Rückweg, dann die Gruppen "Für mich" und "Für die Firma"), daneben der Bereich mit Seitenüberschrift und Einleitungssatz. Firmenregeln: Personenliste 280px, daneben Abschnitte in fester Reihenfolge (Regeln, Schutz-Standard, Vollmacht). Abstand zwischen Abschnitten 32px, zwischen Kopf und Karte 12px.
- **Rhythmus:** 4, 8, 12, 16, 20, 24, 28, 32. In Karten 16px Innenabstand, in Spalten 20px, Chips und Pillen 8px Abstand.

Umbrüche:
- **Höhe unter 800px (Beamer 1280x720):** flacherer Chatkopf, kleinere Bühne, Fahrzeugname einzeilig, Preis 48px. Die Buchungsspalte passt ohne Scrollen.
- **Unter 960px:** eine Spalte. Fahrten als waagerechte Leiste oben, Chat in der Mitte, Buchung als Leiste unten mit Auto, Preis und Knopf. Tipp auf das Auto klappt die Details als Blatt nach oben auf (Radius 18px, Schleier `--scrim`).
- **620px bis 960px:** die untere Leiste in einer Zeile, Details als schwebende Karte rechts darüber.
- **Unter 600px:** Rollenumschalter zeigt nur die Aufgabe, Widgets laufen unter dem Avatar auf volle Breite.
- **Container-Abfragen** in Widgets (380px, 460px, 470px): Zeitleiste, Kennzahlen und Regelhinweis ordnen sich nach ihrer eigenen Breite.

## Elevation & Depth

Flach mit wenigen, weichen Schatten. Tiefe entsteht zuerst über Ton: Schwarz, Grund, Weiß. Schatten heben nur, was über etwas liegt oder gewählt ist.

### Shadow Vocabulary
- **Karte** (`--shadow-1`: `0 1px 2px rgb(20 20 24 / .06), 0 2px 6px rgb(20 20 24 / .05)`): Widgets, Freigabekarten, Fahrzeugkarten, Schalterknopf.
- **Schwebend** (`--shadow-2`: `0 2px 4px rgb(20 20 24 / .06), 0 12px 32px rgb(20 20 24 / .12)`): Eingabefeld, Knopf "zum Ende".
- **Gewählt auf Schwarz** (`0 10px 28px rgb(0 0 0 / .4)`): die offene Fahrt in der Schiene.
- **Buchen-Knopf** (`--cta-shadow`: `inset 0 1px 0 rgb(255 255 255 / .24), 0 8px 22px rgb(255 95 0 / .32)`): nur am bereiten Knopf. Gedrückt wird er zum Innenschatten.
- **Auto** (`drop-shadow(0 10px 9px rgb(0 0 0 / .3))` plus Bodenschatten als Ellipse): steht das Auto auf der Bühne.

Glas gibt es genau einmal: der Chatkopf (Grund mit 78 % Deckkraft, `blur(18px) saturate(160%)`), damit der Verlauf darunter durchläuft. Bei `prefers-reduced-transparency` wird er deckend.

### Named Rules
**Die Haarlinien-Regel.** Flächen trennen sich durch 1px in `line` oder durch Ton, nicht durch dicke Rahmen und nicht durch farbige Seitenstreifen.

## Shapes

Drei Formen, jede mit fester Bedeutung:
- **Pille** (`pill`): alles, was man umschaltet oder antippt, um zu antworten. Rollenumschalter, Bereichsumschalter, Chips, Widget-Aktion, offene Punkte, Marken an der Fahrzeugkarte.
- **Karte** (`radius`, 12px): Widgets, Fahrzeugkarten, Freigabekarten, Einträge der Schiene, der Buchen-Knopf und große Knöpfe.
- **Klein** (`radius-sm`, 8px): Standardknöpfe, Hinweisflächen im Fuß, Eingabefelder der Regeln, Fahrzeug-Miniatur.
- **Kreis:** Avatar, Icon-Knöpfe, Auswahlmarke, Statuspunkte (8px), Schritte der Freigabe.

Sonderformen: Eingabefeld 28px (eine volle Zeile als Pille, bleibt beim Wachsen rund), Nutzerblase 22px mit einer 6px-Ecke unten rechts, mobiles Blatt 18px. Fokusring überall 2px Orange mit 2px Abstand.

## Components

### Buchen-Knopf (Signatur)
Der eine Knopf, immer unten in der Buchung.
- **Bereit:** Orange, schwarze Schrift 19px fett, 58px hoch, Radius 12px, `--cta-shadow`.
- **Gesperrt:** `line` mit `ink-2`, ohne Schatten. Der Grund steht als offene Punkte direkt darüber.
- **Offene Punkte und Annahmen:** Was den Knopf sperrt, ist eine Pille in `ground` mit orangem Punkt (15px fett). Eine Annahme ("Annahme: allein, normales Gepäck") steht leise daneben: Pille mit Haarlinie, 13px halbfett in `ink-2`, ohne Punkt, sie sperrt nichts. Ein Klick auf beide rollt im Chat zu den Antwortknöpfen, die sich einmal kurz melden (5 % größer, Rand in Tinte, gestaffelt um 50ms).
- **Satz darunter (13px, `ink-3`):** sagt, was nach dem Klick passiert. "Danach gibt Markus Brenner frei. Bezahlt wird bei Abholung.", mit Vollmacht "Im Rahmen der Vollmacht von Markus Brenner reserviert Orca sofort."
- **Wird frei:** Farbe läuft von Grau nach Orange (0.55s), ein Lichtstreif zieht einmal durch.
- **Gedrückt:** sofort 97.5 % und `orange-press`. **Lädt:** Kreisel statt Text.
- **Danach:** drei Schritte als Strecke (Gebucht, Freigabe, Reserviert). Erledigt ist schwarz, laufend orange umrandet mit Kreisel, das Ziel wird grün.

### Fahrzeugbühne (Signatur)
Dunkle Fläche mit Lichtkegel (`--stage`, radialer Verlauf von Hellgrau bei 62 % / 46 % nach Schwarz) und Bodenlicht (`--stage-floor`). Raster aus Kopf (Fahrzeugname, Unterzeile), Auto und Fuß (Tagespreis, Eckdaten). Das Auto ist größer als sein Feld, weil die Bilder viel Rand haben. Fehlt das Bild, steht ein Umriss da und die Bühne wird flacher. Autowechsel: das alte fährt nach links aus (320ms), das neue kommt von rechts mit Unschärfe (660ms, `--spring`), jederzeit umkehrbar.

Dieselbe Bühne tragen die Fahrzeugkarte im Chat (240 x 252px), die Miniatur im Regelhinweis und die Freigabekarte.

### Buttons
- **Form:** 8px, fett, 11px 18px. Groß: 12px, 17px Schrift, ab 52px Höhe.
- **Primär:** Orange mit schwarzer Schrift. Hover heller, gedrückt dunkler.
- **Dunkel:** Schwarz mit Weiß, Hover `black-3`. **Linie:** Weiß mit Rand `line-strong`, Hover Rand in Tinte. **Text und leise:** ohne Fläche, Fläche erst im Hover.
- **Gedrückt:** alle schrumpfen auf 96 % bis 97 %. **Gesperrt:** 50 % Deckkraft.
- **Senden:** schwarzer Kreis 40px im Eingabefeld. Nie orange.

### Chips
- **Stil:** Pille, weiß mit Rand `line-strong`, 15px halbfett, mindestens 40px hoch.
- **Hover und gedrückt:** wird schwarz mit weißer Schrift.
- **Buchen (`chip-go`):** Orange mit schwarzer Schrift. Nur der Chip, der die Buchung auslöst.
- **Vorschläge über der Eingabe:** leiser (36px, `ink-2`, Rand `line`), verschwinden beim Tippen.
- Chips stehen nur an der letzten Nachricht.
- **Etikett über Antwortknöpfen:** Hängen die Knöpfe einer offenen Grundfrage an einer Antwort, die die Frage nicht selbst stellt, steht darüber in 13px `ink-3` "Noch offen: Rückgabezeit". Sonst kein Etikett.

### Widgets im Chat
- **Karte:** weiß, Haarlinie, 12px, `--shadow-1`, höchstens 640px. Kopf nur, wenn er etwas sagt. Fußnote mit Haarlinie für ehrliche Hinweise (Schätzung, Demo-Wert).
- **Auswahlzeile:** Icon im Kreis, Titel 15px fett, Nebenzeile 13px, Wert rechts, Auswahlmarke als Kreis. Gewählt: Icon und Marke werden schwarz. Hover `ground`.
- **Schalterzeile:** Schalter 44 x 26px, an: schwarz. Der Knopf federt und wird beim Drücken breiter.
- **Kennzahlen:** Raster mit Haarlinien, Zahl in Display 24px, Beschriftung 13px.
- **Zeitleiste:** Uhrzeit rechtsbündig, schwarze Punkte auf einer 2px-Linie, der Termin als offener Ring.
- **Fahrzeugauswahl:** dunkle Karten direkt auf dem Grund, ohne weißen Rahmen. Waagerecht mit Einrasten, angeschnittene Karten blenden per Maske aus, Pfeilknöpfe im Kopf. Gewählt: weißer Innenring 2px. Ältere Auswahlen klappen auf eine Zeile ein.
- **Regelhinweis:** Kopf in `orange-soft` mit `orange-ink`, darunter die Alternative mit Miniatur und schwarzer Pille.
- **Status:** Kreis 40px mit Icon in Warnton, Grün oder Rot, daneben Text.
- **Gedächtnis (Wie immer):** eine Zeile mit schwarzem Zeichen, der gemerkten Gewohnheit als Titel und "Gemerkt für alle Fahrten" darunter, rechts die Pille "Nur diesmal". Darunter die Fahrten, die gleich mit angepasst wurden, als Zeilen zum Anspringen. Gilt die Gewohnheit nicht mehr für alle, wird das Zeichen grau und der Knopf entfällt.
- **Fahrtbeleg:** Titel "Buchungsbeleg, keine SIXT-Rechnung", darunter wofür und wer. Kostenstelle, Reservierung und Preis als Kennzahlen (Display 24px), die Preiszeilen als Tabelle mit rechtsbündigen Tabellenziffern, dann die Spur (Freigabe, Änderungen im Spielraum, Strecke) als Zeilen mit Icon. "Als PDF" ist eine ruhige Pille, gedruckt wird nur der Beleg.
- **Schalter-Check:** Statuskreis (Grün: passt, Rot: nicht nehmen) plus Urteil in Display 24px, darunter der Satz zum Vorlesen in 17px und die zwei Antworten: die empfohlene als schwarze Pille, die andere als weiße. Dann gebucht gegen angeboten als Tabelle mit zwei Spalten und Haarlinie dazwischen, Fahrzeugnamen in Display 21px über einer Miniatur-Bühne. Schlechter als gebucht steht im Warnton mit Zeichen, besser in Grün.

### Nachrichten
- **Agent:** ohne Blase, Orca-Zeichen im schwarzen Kreis (32px), Text 17px, darunter Widgets und Chips.
- **Nutzer:** schwarze Blase rechts, höchstens 520px.
- **Wartet:** drehender Ring, daneben der aktuelle Schritt aus dem Live-Protokoll, erledigte Schritte klein darüber.
- **Vorschlag wird gebaut:** dasselbe Protokoll, mit bis zu sechs erledigten Schritten (Station, Strecke, Angebote, Regeln). Das Gespräch davor bleibt stehen, der Kopf zeigt schon den Termin, der fertige Vorschlag kommt als nächste Nachricht.
- **Neue Antwort:** Text Wort für Wort, dann Widgets und Chips gestaffelt (40ms je Stück), alles unter etwa 600ms. Ein Klick oder eine Taste beendet es sofort.

### Inputs / Fields
- **Chat-Eingabe:** weiß, Rand `line-strong`, 28px, `--shadow-2`, wächst bis 168px. Fokus: Rand in Tinte plus 4px weicher Ring in Tinte.
- **Felder in den Regeln:** 44px hoch, 8px, Rand `line-strong`, Fokus Rand in Tinte.
- **Ablage für PDF:** gestrichelter Rand, Grund, wird beim Überfahren weiß mit Tintenrand.

### Navigation
- **Rollenumschalter (Kopfzeile):** Pille in `black-2`, ein weißer Schieber folgt der gewählten Rolle (0.4s, `--spring`). Name fett 15px, Aufgabe 13px daneben, oranger Zähler bei offenen Freigaben. In den Einstellungen bleibt die Rolle markiert, aus der man kommt, nur leiser (Schieber mit 16 % Deckkraft, Schrift weiß): das Zahnrad ist der Ort, die Rolle der Rückweg.
- **Bereichsumschalter (Chef):** weiße Pille mit Haarlinie, gewählt: schwarz.
- **Schiene:** Einträge mit Datumsblock (Wochentag, Tag in Display 32px, Monat), Titel, Ort, Auto und Preis. Offen: weiße Karte mit Schatten auf Schwarz. Status immer als Zeichen plus Text ohne Fläche. Die Statuszeile erzählt die Fahrt in einer festen Folge: "Vorschlag wird gebaut", "Eine Frage offen", "Bereit zum Buchen" (Haken, das Auto steht im Tooltip), "Freigabe läuft", "Reserviert", "Zurück, Beleg im Chat". Dazwischen melden sich "Neue Meldung", "Neue Info, bitte prüfen" und "Abgelehnt". Ein Termin, der über eine Fahrt mitläuft, hat keinen eigenen Eintrag: sein Ort steht in der Ortszeile ("Neckarsulm, dann Stuttgart").
- **Deine Vorgaben (Chef):** ruhige Zeile unter dem Einleitungssatz. Beschriftung 15px fett in `ink-2`, daneben drei weiße Pillen mit Haarlinie (36px): Schlüssel 13px in `ink-2`, Wert 15px fett, ein kleiner Winkel als Zeichen, dass sie woandershin führen. Ein leiser Hinweis ("3 Fahrten ohne Schutz") steht in 13px hinter einem Punkt, nie als Warnton. Jede Pille springt an ihre Stelle bei den Firmenregeln, die Stelle ist dort 2.2s in `orange-soft` getönt.
- **Navigation der Einstellungen:** oben der Rückweg mit Winkel ("Zurück zu den Freigaben"), darunter Gruppen mit kleiner Versalien-Beschriftung, gewählt: schwarz.
- **Meine Gewohnheiten (Einstellungen):** dieselbe Zeile wie eine Firmenregel: Zeichen im Kreis, Gewohnheit 15px fett, darunter Herkunft in 13px (Fahrt und Zeitpunkt), rechts die Wirkung in 13px und das Kreuz zum Vergessen. Leer: ein Satz in 17px fett, darunter in 15px, wie man Orca etwas beibringt, und ein Linien-Knopf zu den Fahrten. Die frühere Liste im Fuß der Schiene ist ausgebaut.
- **Personenliste (Regeln):** Zeilen mit Initialen im Kreis, gewählt: schwarz.

### Buchungs-Fakten
Zwei Spalten, Beschriftung 13px mit Icon, Wert 15px fett, Haarlinie zwischen den Zeilen. Vom Chat geändert: die Zeile ist 1.8s in `orange-soft` getönt, der neue Wert rückt ein. Der Gesamtpreis zählt um und zeigt die Differenz kurz als Pille.

### Abholpass
Sobald eine Fahrt freigegeben ist, wird die Buchungsspalte zur Karte für den Reisetag. Die Bühne bleibt und gibt in der Höhe nach. Darunter: die Zeit bis zur Abholung als Headline (34px, 32px in der schmalen Spalte) mit der Planzeit in 15px, die Station mit Adresse, Öffnungszeiten und der Pille "Route zur Station" (`ground`, 32px), die Reservierungsnummer in Display 28px auf einem Band in `ground` mit ihrer Herkunft in 13px, dann flache Zeilen (Beschriftung 13px links, Wert 15px fett rechts, Haarlinien). Änderungen im Spielraum stehen mit grünem Haken und Betrag darunter, eine neue ist 2.4s in `orange-soft` getönt. Der Hinweis "Mitbringen" ist als allgemeiner Hinweis beschriftet. Die drei Schritte stehen als eine Zeile im Fuß. Kommt die Freigabe live an, baut sich der Pass einmal von oben nach unten auf. Ist das Auto zurück, wird der Pass zum Rückblick: Headline "Fahrt abgeschlossen", darunter "Auto zurück. Der Buchungsbeleg liegt im Chat.", ohne Route und ohne "Mitbringen", die Schritte enden auf "Zurückgegeben".

### Firmenregeln: Abschnitte (Einstellungen)
- **Abschnittskopf:** Bereichstitel in Display 20px (Versalien, Laufweite 0.04em) links, der Stand rechts in 13px fett (`ink-2`): "2 aktiv", der Name des Schutz-Standards, "Aus" oder "Erteilt" mit orangem Live-Punkt. Darunter genau eine Karte. Die Aussage einer Karte ist ein Satz in 17px fett, die Erklärung 15px in `ink-2`. Rückmeldung nach einer Aktion: eine Zeile 15px fett über der Fußnote. Die Fußnote ist immer die letzte Zeile der Karte.
- **Regeln:** oben die Liste (Zeichen im Kreis, Regeltext 15px fett, Herkunft 13px, Kreuz), darunter mit Haarlinie das Hinzufügen: Budget pro Tag mit Limit-Spiegel, "Häufige Regeln" als Chips, "In eigenen Worten", dann die PDF-Ablage als Zeile der Karte (kein Kasten im Kasten, beim Ziehen gestrichelter Innenrand).
- **Schutz-Standard:** die Pakete als Zeilen untereinander mit Haarlinien: Name 15px fett und Selbstbeteiligung 13px links, die Summe als rechtsbündige Zahlenspalte in Display 24px mit dem Schnitt pro Tag darunter, rechts die Wahl als Pille. Alle Pakete wiegen gleich, auch "Kein Extra-Schutz". Der gewählte Firmenstandard trägt eine schwarze Pille mit Haken, die anderen eine Pille mit Haarlinie. Unter 480px Kartenbreite rückt die Pille unter die Zeile.
- **Vollmacht:** Schalterzeile, die zwei Beträge, die Wirkung als Satz, der Pegel.

### Spielraum (Chef)
- **Spielraum:** Infozeile an der entschiedenen Karte, 15px, Uhr-Icon in `ink-3`, kein Knopf. Neu: oranger Punkt (pulst viermal) und 3.2s Tönung in `orange-soft`.

### Bewegung
- **Kurven:** `--spring` (`cubic-bezier(.2, .9, .25, 1)`) für Ortswechsel und Erscheinen, `--out` (`cubic-bezier(.16, 1, .3, 1)`) für Einblenden von Text und Zustand.
- **Dauern:** Druck 0.05s bis 0.12s, Zustand 0.15s bis 0.2s, Erscheinen 0.32s bis 0.5s, Auskunft (Tönung, Differenz) 1.8s bis 5s.
- **Reduzierte Bewegung:** alle Animationen und Übergänge fallen weg. Die Auskunft bleibt: die Zeile ist getönt, die Differenz bleibt stehen, der Wartetext erscheint sofort.

## Do's and Don'ts

### Do:
- **Do** Orange nur für die verbindliche Aktion der Ansicht drückbar machen, mit Schrift in `black`.
- **Do** Fahrzeugnamen, Preise, Kennzahlen und Bereichstitel in der Display-Schrift setzen, alles andere in der Grotesk mit 17, 15 oder 13.
- **Do** Zahlen mit Tabellenziffern setzen.
- **Do** Schalter, Chips und Antworten als Pille formen, Karten mit 12px, kleine Flächen mit 8px.
- **Do** jeden Status als Zeichen plus Text zeigen.
- **Do** jedem drückbaren Element eine sofortige Antwort bei `:active` geben (96 % bis 98.5 %).
- **Do** Schätz- und Demo-Werte in der Fußnote des Widgets benennen.
- **Do** neue Werte als Token oben in `styles.css` ergänzen und Icons als Inline-SVG mit Strich zeichnen.
- **Do** neue Ansichten bei 1440x900 und 1280x720 prüfen.

### Don't:
- **Don't** eine zweite Akzentfarbe einführen. Grün und Rot bleiben Status.
- **Don't** weiße Schrift auf Orange setzen.
- **Don't** Senden, Auswählen oder Umschalten orange färben.
- **Don't** Versalien für Personen, Termintitel oder Fließtext verwenden.
- **Don't** Karten in Karten legen, farbige Seitenstreifen setzen oder dicke Rahmen ziehen.
- **Don't** Webfonts aus dem Netz laden, Emojis oder Pfeilzeichen verwenden.
- **Don't** Schrift kleiner als 13px setzen.
- **Don't** Chips an älteren Nachrichten stehen lassen.

## Abweichungen zwischen CSS und den Design-Regeln in CLAUDE.md

Erfasst ist, was das CSS tut. Diese Stellen weichen von den Team-Regeln ab und sind nicht repariert:

1. **Bewegung nur über `transform`, `opacity` und Filter.** Das CSS animiert auch `background-color`, `color`, `border-color` und `box-shadow` (Zustandswechsel fast aller Knöpfe und Zeilen), `clip-path` (Routenlinie, Kilometerbalken, mobiles Blatt), `width` (Schieber im Rollenumschalter, Schalterknopf beim Drücken), `background-position` (Ladeplatzhalter) und in Keyframes `background-color` (`flash`, `cta-unlock`).
2. **Bühne nur für Fahrzeuge.** Der Verbinden-Bildschirm nutzt `--stage` als Hintergrund ohne Fahrzeug.
3. **Orange nur für die verbindliche Aktion und Live-Zustände.** Orange trägt zusätzlich den Warnton (`orange-soft`, `orange-ink`) für "über der Regel", außerdem Fokusring, Textauswahl und Schreibmarke. Oben als dritte Rolle erfasst.
4. **Zahlen immer mit Tabellenziffern.** An der Tageszahl in der Schiene und an den Angaben im Chatkopf ist `tabular-nums` nicht gesetzt. Überall sonst (Preise, Zeiten, Kennzahlen, Zähler) ist es gesetzt.
5. **Tokens oben, nur ergänzt.** Mehrere Werte stehen direkt in Komponenten: `#fff` an vielen Stellen statt `--on-black` oder `--surface`, der grüne Verbindungspunkt `#3ccf6e`, die Farben der Fehlermeldung auf Schwarz, des Ladeplatzhalters und der Scrollleisten. `--pop` im Chat wiederholt die Kurve von `--out`.
6. **Keine verschachtelten Karten.** Die Notiz in der Freigabe (getönte Fläche, 8px) liegt innerhalb einer Karte. Die PDF-Ablage ist seit der Neuordnung eine Zeile der Regelkarte.
7. **Maße.** Die Richtung nennt für die Schiene rund 300px, gebaut sind 320px.

Hinweis zur Schrift: Die Display-Schrift ist eine Systemschrift von macOS und iOS. Auf Geräten ohne sie greift Roboto Condensed oder Arial Narrow, sonst Arial in normaler Breite. Der Beamer-Rechner muss ein Mac sein, oder die Schrift wird lokal mitgeliefert.
