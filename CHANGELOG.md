# Changelog

## 1.2.1

- Vorbereitung auf Home Assistant 2027.12: Geräteangaben werden nicht mehr als dict behandelt. Seit Home Assistant 2026.12 ist `DeviceInfo` eine Dataclass; das Entpacken (`**DeviceInfo`) und das nachträgliche Setzen per `info["via_device_id"]` sind abgekündigt und führten zu zwei Warnungen im Log. Keine Änderung an Geräten, Entitäten oder Zuständen.

## 1.2.0

- Neu: Zeitprogramme des Heizkreisreglers. Je vorhandenem Programm (Heizprogramm 1–3, Warmwasser, Zirkulation) gibt es einen Sensor. Sein Zustand zeigt die Schaltzeiten von heute, die Attribute `monday` … `sunday` die ganze Woche; `active` zeigt, ob die Betriebsart gerade dieses Programm gewählt hat.
- Neu: Aktion `weishaupt_wcm.set_schedule`. Sie setzt für einen oder mehrere Wochentage bis zu drei Zyklen im 15-Minuten-Raster (`"06:30-21:30"`), eine leere Liste leert den Tag. Überlappende oder ungültige Zeiten werden abgelehnt, bevor etwas geschrieben wird.
- Die Zeitprogramme werden beim Start und danach nur jede 30. Abfrage gelesen, außerdem direkt nach dem Schreiben. Der Start dauert dadurch einige Sekunden länger.
- Stand der Prüfung: Das Telegrammformat ist aus dem Seitenskript der Weboberfläche abgeleitet und an einer Anlage mit WCM-FS mit Einzeltelegrammen bestätigt (Heizprogramme 1–3 gelesen, Heizprogramm 3 geschrieben und zurückgelesen). Warmwasser- und Zirkulationsprogramm folgen demselben Schema, sind aber nicht am Gerät geprüft.

## 1.1.0

- Betriebsphase des Wärmeerzeugers im Klartext (WTC-G): „Brenner aus“, „Vorbelüftung“, „Zündung“, „Brenner in Betrieb“, „Nachbelüftung“ usw. statt der Zahl. Zuordnung 0–8 laut Info-Ebene i 10 der Weishaupt-Anleitungen; nicht dokumentierte Werte erscheinen als „Sonstige Phase“. Die Zahl steht weiterhin im Attribut `rohwert`.
- **Änderung des Zustands:** `sensor.…_betriebsphase` liefert bei WTC-G jetzt Schlüssel wie `burner_on` statt `6`. Automationen und Vorlagen, die auf die Zahl prüfen, müssen auf den Schlüssel oder auf `state_attr(…, 'rohwert')` umgestellt werden. Bei WTC-O bleibt die Zahl.

## 1.0.0

- Erste Version: Einrichtung per Oberfläche mit Bus-Scan, Sensoren und Binärsensoren für Wärmeerzeuger und Heizkreis, Betriebsart und Sollwerte einstellbar, Schalter zum Pausieren der Abfrage, Übersetzungen Deutsch/Englisch.
