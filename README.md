# Airrex-Thermostat

Lokale Web-App für die Thermostatsteuerung am Airrex AH-500i/AH-900i. Die Heizung wird am Bedienfeld eingeschaltet und bleibt für die Fernverstellung im Thermostatmodus.

- **An** stellt den gespeicherten Sollwert von vor der Heizpause wieder her.
- **Aus** speichert den aktuellen Sollwert und stellt die Heizpause auf **0 °C**. Der Frostschutz bleibt aktiv.
- **+** und **−** ändern die Solltemperatur jeweils um **1 °C**.

## Lokal starten

Unter Windows einmal im Projektordner die Abhängigkeiten installieren:

```cmd
py -m pip install -r requirements.txt
```

Danach `START.cmd` öffnen, im Startfenster mit dem eigenen Rex-Nordic-Konto anmelden und bei mehreren Geräten die Heizung auswählen. Die Oberfläche öffnet sich unter [127.0.0.1:8765](http://127.0.0.1:8765/). Mit `Strg+C` beenden.

Unter Linux und macOS sind die entsprechenden Befehle `python3 -m pip install -r requirements.txt` und `python3 monitor.py --browser`. Mit `--geraet "Gerätename"` lässt sich ein eindeutiger Gerätename vorgeben.

Mit `START.cmd --beispiel` oder `python3 monitor.py --beispiel` lässt sich die Anzeige mit Beispieldaten öffnen. Die Tasten sind in diesem Modus gesperrt.

## Betrieb

Die App übernimmt einen neuen Sollwert aus der Gerätemeldung. Während einer Änderung bleiben die Steuertasten gesperrt. Bei einem Verbindungsfehler oder einem unerwarteten Sollwert stoppt der laufende Vorgang.

Die Anmeldung erfolgt im Startfenster. Der Sollwert vor der Heizpause bleibt lokal pro Gerät gespeichert. Auf GitHub liegt der Quellcode. Die Steuerung läuft als lokaler Python-Dienst auf dem eigenen Rechner. [GitHub Pages unterstützt statische Websites](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site).
