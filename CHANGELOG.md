# Changelog

## 1.1.0

- Betriebsphase des Wärmeerzeugers im Klartext (WTC-G): „Brenner aus“, „Vorbelüftung“, „Zündung“, „Brenner in Betrieb“, „Nachbelüftung“ usw. statt der Zahl. Zuordnung 0–8 laut Info-Ebene i 10 der Weishaupt-Anleitungen; nicht dokumentierte Werte erscheinen als „Sonstige Phase“. Die Zahl steht weiterhin im Attribut `rohwert`.
- **Änderung des Zustands:** `sensor.…_betriebsphase` liefert bei WTC-G jetzt Schlüssel wie `burner_on` statt `6`. Automationen und Vorlagen, die auf die Zahl prüfen, müssen auf den Schlüssel oder auf `state_attr(…, 'rohwert')` umgestellt werden. Bei WTC-O bleibt die Zahl.

## 1.0.0

- Erste Version: Einrichtung per Oberfläche mit Bus-Scan, Sensoren und Binärsensoren für Wärmeerzeuger und Heizkreis, Betriebsart und Sollwerte einstellbar, Schalter zum Pausieren der Abfrage, Übersetzungen Deutsch/Englisch.
