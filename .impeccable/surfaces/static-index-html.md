---
version: 1
slug: "static-index-html"
primary_target: "static/index.html"
related_targets: []
---

# Surface brief: Buchungs-Arbeitsplatz (static/index.html)

Scope: die gesamte Web-App (Reisende und Freigeber). Mode: Operate.

- Audience: Lena (Reisende) bucht Dienstfahrten, Markus (Chef) gibt frei. Jury sieht es auf dem Beamer.
- Job: Pro anstehender Fahrt (Case) liegt sofort ein fertiger Buchungsvorschlag vor. Im Chat wird er angepasst, mit einem Klick gebucht, danach gibt der Chef frei.
- Content: echte SIXT-Angebote (MCP, Stage), Kalendertermine, Firmenregeln.
- Constraints: kein Build-Schritt, drei Schichten (app.py, api.js, app.js), Deutsch, keine Em-Dashes, keine Pfeilzeichen.

## Direction contract

THESIS: Die Buchung ist schon da, bevor jemand fragt. Ein Case öffnet mit fertigem Vorschlag, der Chat verändert ihn sichtbar. Verweigert wird der Kategorie-Standard: Suchformular, Angebotsliste, Extras, Checkout, und ebenso ein Chatfenster, das neben ein Formular geschraubt ist.

OWN-WORLD: SIXT. Fast schwarze Schale (#1a1a1a), Orange (#ff5f00) nur für die eine verbindliche Aktion und für Live-Zustände, weiße Arbeitsflächen auf kühlem Hellgrau. Schmale, fette Versalien für Fahrzeugnamen und Preise, ruhige Grotesk für alles andere. Pillenförmige Schalter, Kartenradius 12px. Die eine Signatur-Fläche: die dunkle Fahrzeugbühne mit Lichtkegel hinter dem freigestellten Auto.

STORY: Lena sieht ihre anstehenden Fahrten mit Preis. Sie öffnet eine, der Vorschlag steht. Sie sagt, was anders sein soll, die Buchung rechts ändert sich im selben Moment. Ein Klick bucht, die Freigabe läuft sichtbar, Markus gibt frei.

FIRST VIEWPORT: Schwarze Kopfzeile mit Rollenumschalter. Links Schiene (ca. 300px) mit den Fahrten. Mitte Chat mit Widgets und Eingabe unten. Rechts Buchungsspalte (ca. 420px): oben Fahrzeugbühne mit Name und Preis, darunter Abholung, Rückgabe, Schutz, Kostenstelle, Richtlinie, unten fest der Knopf "Jetzt buchen".

FORM: Dreispaltiger Arbeitsplatz (Fahrten, Chat, Buchung). Signatur-Interaktion: die Buchungsspalte reagiert auf den Chat (Auto wechselt mit Bewegung, Preis zählt um, geänderte Zeile leuchtet kurz). seed: none (pinned). Zitat: "mach, dass es eine wirklich geile moderne UI/UX ist, based on der derzeitigen Sixt-UI/UX", "in einem Fenster, zum Beispiel rechts [...] wie die Buchung aussehen würde: mit Preis und einem Button, wo man mit One-Click auschecken kann. Links sieht man eben das Chatfenster".

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
