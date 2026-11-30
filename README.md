# Airrex Heizungssteuerung – Version 0.1

Installierbare PWA (Android, iOS, Desktop). **Nur Simulation**, keine echte Heizungssteuerung. Keine Anmeldung, keine Zugangsdaten, keine externen Requests. Werte sind Beispieldaten; Solltemperaturbereich 5–35 °C gilt nur für die Simulation. Keine Verbindung zu Rex Nordic, kein Wochenzeitplan.

## Auf Vercel veröffentlichen
1. ZIP entpacken. Auf https://github.com/new ein neues (vorzugsweise privates) Repository anlegen.
2. Add file → Upload files. Den gesamten **Inhalt** des entpackten Ordners hochladen (index.html muss im Hauptverzeichnis liegen, der icons-Ordner muss erhalten bleiben). Commit changes.
3. https://vercel.com/new öffnen, mit GitHub verbinden und das Repository importieren.
4. Framework Preset: Other. Root Directory: . ; Build Command und Output Directory nicht überschreiben. Keine Environment Variables. Deploy.
5. Die erzeugte HTTPS-Adresse im Handy-Browser öffnen. iPhone: Safari → Teilen → Zum Home-Bildschirm; Android: Chrome → ⋮ → App installieren/Zum Startbildschirm hinzufügen.

Alternativ für einen einmaligen Test: https://vercel.com/drop (falls im Account verfügbar), den entpackten Ordner hochladen. Für spätere Updates ist GitHub besser. Vercel Hobby ist auf private nichtkommerzielle Nutzung beschränkt; vor Nutzung im Betrieb passenden Tarif prüfen.

## Lokal testen
Mit Python: `python -m http.server 8000` im Projektordner ausführen und http://localhost:8000 öffnen. Die HTML-Datei nicht direkt per file:// öffnen. Für die Installation auf einem anderen Gerät HTTPS verwenden.

## Nächster Schritt: echte Cloud-Anbindung
In `controller.js` ist die Demo-Schnittstelle getrennt: `read`, `setPower`, `setTarget`. Erst nach legitimer Konto-/Gerätefreigabe und verifizierter API wird ein Live-Adapter ergänzt. Keine Zugangsdaten in GitHub, Browser-Speicher oder Chats ablegen. Bei Bedarf serverseitige, abgesicherte Anmeldung und pro Benutzer autorisierte Zugriffe ergänzen. Status und Schaltbestätigungen müssen vom echten Gerät stammen; Offline-Status, Zeitstempel, Fehler, Sicherheitsverriegelungen und zulässiger Betriebsbereich sind zu berücksichtigen. Keine Befehle offline speichern oder später automatisch wiederholen. Keine Fernstart-Sperren umgehen. MQTT-Transport und Verbindungsdauer müssen vor Auswahl des Backends verifiziert werden; Vercel-Funktionen laufen nicht dauerhaft.

APK-Befund: REXNORDIC 3.3.6 enthält DEX-Strings mit `airrexiot.rexnordic.com` und MQTT-Komponenten. Das bestätigt keine funktionsfähige öffentliche API, Zugriffsberechtigung oder Fernstart-Freigabe. Kein Originalcode und keine Schlüssel werden in diesem Projekt verteilt.

## Struktur
- index.html, style.css, app.js: Oberfläche und Interaktion
- controller.js: getrennte Demo-Steuerung
- manifest.webmanifest, sw.js, icons/: Installation und Offline-Demo
- vercel.json: Hosting-Konfiguration

Bei Updates der Offline-Dateien die CACHE-Version in sw.js hochzählen. Die Offline-Funktion gilt nur für diese Demo; zukünftige echte Daten/Befehle dürfen nicht gecacht werden.
