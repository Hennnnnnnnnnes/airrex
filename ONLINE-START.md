# Airrex auf dem Handy einrichten

Die Web-Adresse bleibt **airrex.vercel.app**. Die App fragt dort nach dem Rex-Nordic-Konto. Der Python-Dienst läuft bei Render und speichert den letzten Sollwert bei Upstash. Der Windows-PC kann dabei ausgeschaltet sein.

## Einmalige Einrichtung

1. Entpacke die Dateien und aktualisiere das bestehende GitHub-Projekt `airrex`. Lege die Dateien samt `api`-Ordner auf der obersten Ebene ab.
2. Erstelle bei Upstash eine Redis-Datenbank im **Free**-Tarif. Unter **Details** findest du die REST-Adresse und den REST-Token. [Upstash-Einrichtung](https://upstash.com/docs/redis/overall/getstarted)
3. Lege bei Render einen **Free Web Service** mit dem GitHub-Repository an. Die Werte für Build, Start und Statusprüfung stehen in `render.yaml`. Trage unter **Environment** die vier Werte unten ein. Bei mehreren Geräten trage zusätzlich `AIRREX_DEVICE_NAME` mit dem genauen Namen in deinem Rex-Nordic-Konto ein. [Render-Einrichtung](https://render.com/docs/web-services)
4. Trage in Vercel unter **Settings → Environment Variables** für **Production** die Render-Adresse als `AIRREX_BACKEND_URL` ein und starte eine neue Bereitstellung. [Vercel-Umgebungsvariablen](https://vercel.com/docs/environment-variables)
5. Öffne [die Airrex-App](https://airrex.vercel.app/) am Handy und melde dich mit deinem Rex-Nordic-Konto an.

| Variable bei Render | Wert |
|---|---|
| `AIRREX_WEB_ORIGIN` | `https://airrex.vercel.app` |
| `AIRREX_LOGIN_EMAIL` | Deine Rex-Nordic-E-Mail-Adresse |
| `UPSTASH_REDIS_REST_URL` | REST-Adresse aus Upstash |
| `UPSTASH_REDIS_REST_TOKEN` | REST-Token mit Schreibzugriff aus Upstash |

Gib das Rex-Nordic-Passwort nur im Anmeldeformular auf der Airrex-Seite ein. Die App speichert es weder im Repository noch im Sollwertspeicher.

Render pausiert den kostenlosen Dienst nach 15 Minuten ohne Anfragen. Beim nächsten Öffnen kann der Start etwa eine Minute dauern. Nach einem Neustart meldest du dich neu an. Der online gespeicherte Sollwert bleibt dabei erhalten und wird ab der ersten Heizpause über die Handy-App gefüllt. [Render Free](https://render.com/docs/free)
