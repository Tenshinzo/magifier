# MTG Proxy Builder

Windows-App, um Magic-Karten von Scryfall zu laden, das Artwork durch ein eigenes Bild zu ersetzen
und alles druckfertig in echter Kartengröße (63 × 88 mm) als PDF zu exportieren.

**Programm:** `dist\MTG Proxy Builder.exe` (eine Datei, keine Installation nötig, kann überallhin kopiert werden).

## Bedienung

1. **Karte hinzufügen:** Scryfall-Link einfügen (z. B. `https://scryfall.com/card/khm/9/doomskar`) und Enter.
   Geht auch mit Kartennamen (`Lightning Bolt`) oder `set nummer` (`lea 232`).
   **Deck importieren…** lädt ein öffentliches Deck von **Moxfield** oder **Archidekt** (Commander, Hauptdeck,
   Sideboard, Maybeboard wählbar; Standardländer optional weglassen). Ein Decklink oben im Eingabefeld öffnet den Dialog direkt.
   **Liste einfügen…** nimmt eine ganze Deckliste, z. B. `4 Lightning Bolt` oder `1 Sol Ring (C21) 263`.
   Doppelseitige Karten werden als zwei Einträge angelegt (Vorder- und Rückseite).
2. **Eigenes Artwork:** Karte wählen, dann Bild **auf die Karte ziehen**, ins Bildfeld klicken, *Bild wählen…* oder **Strg+V**.
   Das Bildfeld wird automatisch erkannt (blau gestrichelt); die weißen Anfasser ändern seine Größe.
   **Ziehen** = verschieben (dabei wird das ganze Bild halbtransparent angezeigt), **Mausrad** = zoomen zur Mausposition,
   **Pfeiltasten** = feinjustieren (mit Umschalt größere Schritte), **Doppelklick** = einpassen.
   Spiegeln und Drehen sind über die Leiste über der Vorschau möglich.
   Ist die Karte ein Full-Art-, randloser, Showcase- oder Extended-Art-Druck, wird bei „Nur Bildfeld ersetzen“
   automatisch ein normaler Druck derselben Karte verwendet, damit das Bildfeld passt.
   *Full Art mit Kartentext* legt das Bild über die ganze Karte und baut Name, Manakosten, Typzeile, Regeltext,
   Stärke/Widerstand bzw. Loyalität darüber neu auf (Textflächen dunkel oder hell, Deckkraft einstellbar, optional
   schwarzer Rand). Die Texte kommen von Scryfall (englischer Oracle-Text).
   *Komplettes Bild* nutzt das Bild unverändert als ganze Karte (für eigene, fertige Kartendesigns).
3. **Anzahl** der Kopien je Karte einstellen.
4. **PDF exportieren:** Papier (A4/Letter/A3), Beschnittzugabe, Abstand und Schnittmarken wählen.
   Auf A4 passen 3 × 3 Karten.

**Beim Drucken unbedingt „Tatsächliche Größe“ bzw. 100 % wählen**, nicht „An Seite anpassen“.

- *Beschnittzugabe:* verlängert den Kartenrand um x mm rundherum, damit beim Schneiden keine weißen Kanten bleiben.
  Die Schnittmarken am Seitenrand zeigen die exakte Kartenkante (63 × 88 mm).
- **Sitzungen:** Alles wird automatisch gespeichert (Kartenliste, Platzierung, eigene Namen, Einstellungen und
  Kopien der eigenen Bilder) unter `%LOCALAPPDATA%\MTGProxyBuilder\sessions`. Beim Start öffnet sich die letzte Sitzung.
  *Datei → Sitzungen…* (Strg+O) zeigt alle Sitzungen zum Öffnen, Umbenennen und Löschen; *Neue Sitzung* mit Strg+N.
  *Als Datei exportieren* erzeugt eine `.mtgproxy`-Datei inklusive Bilder (zum Sichern oder Weitergeben).
- **Karte umbenennen:** Feld „Eigener Kartenname“ im rechten Bereich. Der neue Name steht in der Titelleiste,
  der Originalname klein darunter.
- **Ansicht → Schriftgröße** (Klein bis Sehr groß) für hochauflösende Bildschirme.
- Jede Karte trägt unten rechts im Rand den Hinweis „PROXY – NOT FOR SALE“ (abschaltbar unter *Ansicht*).
- Bilder von Scryfall werden in `%LOCALAPPDATA%\MTGProxyBuilder\cache` zwischengespeichert.

## Download

Die fertige `MTG Proxy Builder.exe` gibt es unter **Releases** (rechts auf der GitHub-Seite). Herunterladen, starten, fertig.

## Aus dem Quellcode bauen

Voraussetzung: Windows und Python 3.12.

```powershell
git clone https://github.com/Tenshinzo/mtg-proxy-builder.git
cd mtg-proxy-builder
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Ergebnis: `dist\MTG Proxy Builder.exe`. Test ohne Oberfläche: `"dist\MTG Proxy Builder.exe" --selftest <ordner>`
schreibt `selftest.log` und `selftest.pdf` in den Ordner. Direkt starten ohne Build: `.\.venv\Scripts\python.exe src\app.py`.

Quellcode: `src\app.py` (Oberfläche, Tkinter), `src\core.py` (Scryfall, Rendering, PDF), `src\frame.py` (Kartenrahmen / Texte).
Schriften in `src\fonts` stehen unter der SIL Open Font License (siehe Lizenzdateien dort).

Kartenbilder stammen von Scryfall / Wizards of the Coast. Proxies nur für den privaten Gebrauch (Playtesting).
