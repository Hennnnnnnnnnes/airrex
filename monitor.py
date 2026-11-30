"""Local Airrex app for status, heating pause and restoring the previous setpoint."""

import argparse
from datetime import datetime, timezone
import getpass
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import warnings
import webbrowser

from airrex_pause import PauseController, read_heater_status
from restore_state import RestoreState


HOST = 'airrexiot.rexnordic.com'
LOGIN_URL = f'https://{HOST}:4100/api/v1/login/loginV2'
DEVICES_URL = f'https://{HOST}:4102/api/v1/device/lists'
MODEL_BASES = {'ESMHEATERF': 700, 'ESMLNOX': 1000}
UI_DIRECTORY = Path(__file__).resolve().parent / 'ui'
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/monitor.js': ('monitor.js', 'text/javascript; charset=utf-8'),
    '/icons/icon-192.png': ('icons/icon-192.png', 'image/png'),
}
READ_STATE = '{"app_req_type":9,"request":{"address":"01"}}'
LOWER_ONE_DEGREE = '{"app_req_type":1,"request":{"address":"01","command":"4","value":"1"}}'
RAISE_ONE_DEGREE = '{"app_req_type":1,"request":{"address":"01","command":"3","value":"1"}}'
ACTION_ROUTES = {
    '/api/heizpause': 'pause',
    '/api/heizen': 'resume',
    '/api/temperatur/hoch': 'up',
    '/api/temperatur/runter': 'down',
}


def raw_number(value):
    if type(value) not in (str, int, float):
        return None
    number = str(value).replace(',', '.')
    if re.fullmatch(r'[+-]?[0-9]{1,8}(?:\.[0-9]{1,4})?', number):
        return float(number) if '.' in number else int(number)
    return None


def load_status(payload):
    if len(payload) > 65536:
        return None
    try:
        data = json.loads(payload)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def decode_status(data):
    if data is None:
        return None
    # In the compact format, field 0 and the model identify unprefixed keys.
    model = data.get('104')
    compact_base = MODEL_BASES.get(model) if '0' in data and isinstance(model, str) else None

    def read_field(base, offset):
        keys = (str(base + offset), str(offset)) if compact_base else (str(base + offset),)
        values = {raw_number(data[key]) for key in keys if key in data}
        return values.pop() if len(values) == 1 else None

    candidates = []
    for base in (compact_base,) if compact_base else MODEL_BASES.values():
        room, target, tank, error = (read_field(base, key) for key in (4, 5, 7, 8))
        if room is not None and target is not None and error is not None:
            candidates.append({'room': room, 'target': target, 'tank': tank, 'error': error})
    return candidates[0] if len(candidates) == 1 else None


class StatusStore:
    def __init__(self, example=False, pause=None):
        self._lock = threading.Lock()
        self.pause = pause if pause is not None else PauseController()
        self._connection = 'example' if example else 'waiting'
        self._connection_note = '' if example else 'Bitte im Startfenster anmelden.'
        self._latest = (
            {'room': 18, 'target': 20, 'tank': 2, 'error': 0, 'receivedAt': self.timestamp()}
            if example else None
        )

    @staticmethod
    def timestamp():
        return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')

    def set_connection(self, connection, note=''):
        with self._lock:
            self._connection = connection
            self._connection_note = note
            if self._connection == 'subscribed':
                self.pause.connect()
            else:
                self.pause.disconnect()

    def receive(self, payload, retained):
        if retained:
            return False
        received_at = self.timestamp()
        data = load_status(payload)
        status = decode_status(data)
        with self._lock:
            if self._connection == 'subscribed':
                if status is not None:
                    self._latest = {**status, 'receivedAt': received_at}
                self.pause.update_status(read_heater_status(data))
                return status is not None
        return False

    def snapshot(self):
        with self._lock:
            return {'connection': self._connection, 'connectionNote': self._connection_note,
                    'status': self._latest, 'pause': self.pause.snapshot()}


def load_assets():
    directory = UI_DIRECTORY if UI_DIRECTORY.is_dir() else UI_DIRECTORY.parent
    return {path: ((directory / filename).read_bytes(), content_type)
            for path, (filename, content_type) in ASSETS.items()}


class LocalHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def serve(store, port, assets):
    class LocalHandler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format, *args):
            pass

        def local_request(self, require_origin=False):
            hosts = self.headers.get_all('Host', [])
            origins = self.headers.get_all('Origin', [])
            port = self.server.server_port
            if len(hosts) != 1 or hosts[0].lower() not in (f'127.0.0.1:{port}', f'localhost:{port}'):
                return False
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                return False
            return origins == [f'http://{hosts[0].lower()}'] if require_origin or origins else True

        def send_payload(self, code, body, content_type):
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, code, data):
            self.send_payload(code, json.dumps(data).encode('utf-8'), 'application/json; charset=utf-8')

        def do_GET(self):
            if not self.local_request():
                self.send_error(403)
            elif self.path == '/api/status':
                self.send_json(200, store.snapshot())
            elif self.path in assets:
                self.send_payload(200, *assets[self.path])
            else:
                self.send_error(404)

        def do_POST(self):
            if not self.local_request(require_origin=True):
                self.send_json(403, {'message': 'Sollwertänderungen erfolgen über diese lokale Web-App.'})
            elif self.path not in ACTION_ROUTES:
                self.send_error(404)
            elif (self.headers.get_all('Content-Type', []) != ['application/json']
                  or self.headers.get_all('Content-Length', []) != ['2']
                  or self.headers.get_all('Transfer-Encoding', [])):
                self.send_json(400, {'message': 'Ungültige Anfrage.'})
            elif self.rfile.read(2) != b'{}':
                self.send_json(400, {'message': 'Ungültige Anfrage.'})
            else:
                code, message = store.pause.start(ACTION_ROUTES[self.path])
                self.send_json(code, {'message': message})

    return LocalHTTPServer(('127.0.0.1', port), LocalHandler)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AccessDenied(Exception):
    pass


def request_json(opener, url, body, token=None):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if token:
        headers['Authorization'] = token
    request = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    with opener.open(request, timeout=12) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('Antwort zu groß.')
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError('Unbekanntes Antwortformat.')
    return result


def select_device(devices, name, *, allow_prompt=True):
    choices = []
    for device in devices:
        if not isinstance(device, dict):
            continue
        label, device_id = device.get('dn'), device.get('mid')
        if (isinstance(label, str) and label.strip() and isinstance(device_id, str)
                and re.fullmatch(r'[A-Za-z0-9:_-]{1,128}', device_id)):
            choices.append((label, device_id))

    if name is not None:
        choices = [choice for choice in choices if choice[0] == name]
        if len(choices) != 1:
            raise AccessDenied('Das angegebene Gerät ist in der Kontoliste nicht eindeutig vorhanden.')
    if not choices:
        raise AccessDenied('Im Konto wurde kein Gerät für die Auswahl gefunden.')
    if len(choices) == 1:
        return choices[0][1]
    if not allow_prompt:
        raise AccessDenied('Für mehrere Geräte muss der Gerätename auf dem Server hinterlegt sein.')

    print('Wähle die Heizung aus deinem Konto.', flush=True)
    for number, (label, device_id) in enumerate(choices, start=1):
        displayed_label = ''.join(character for character in label[:100] if character.isprintable())
        print(f'{number}. {displayed_label} (…{device_id[-4:]})', flush=True)
    while True:
        selected = input('Gerätenummer eingeben oder Q zum Beenden: ').strip()
        if selected.upper() == 'Q':
            raise EOFError
        if re.fullmatch(r'[0-9]{1,3}', selected) and 1 <= int(selected) <= len(choices):
            return choices[int(selected) - 1][1]
        print('Bitte eine Nummer aus der Liste eingeben.', flush=True)


def authenticate(email, password):
    if not email or not password:
        raise AccessDenied('Anmeldedaten fehlen.')

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
    )
    login = request_json(opener, LOGIN_URL, {'email': email, 'pw': password})
    del password
    session = login.get('result')
    if login.get('rc') != 0 or not isinstance(session, dict):
        raise AccessDenied('Anmeldung nicht bestätigt.')
    token, broker_password = session.get('utk'), session.get('apw')
    if not all(isinstance(value, str) and value for value in (token, broker_password)):
        raise AccessDenied('Anmeldung enthält keine vollständigen Sitzungsdaten.')

    listing = request_json(opener, DEVICES_URL, {'index': 0, 'read_count': 20}, token)
    devices = listing.get('result')
    if listing.get('rc') != 0 or not isinstance(devices, list):
        raise AccessDenied('Geräteliste nicht bestätigt.')
    return broker_password, devices


def device_access(name):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        email = getpass.getpass('Rex-Nordic E-Mail (verdeckt): ').strip()
        password = getpass.getpass('Passwort (verdeckt): ')
    broker_password, devices = authenticate(email, password)
    return email, broker_password, select_device(devices, name)


def sign_in(store, name):
    while True:
        store.set_connection('waiting', 'Bitte im Startfenster anmelden.')
        try:
            account = device_access(name)
        except AccessDenied as exc:
            note = str(exc)
        except urllib.error.HTTPError as exc:
            exc.close()
            note = f'Kontoabfrage fehlgeschlagen (HTTP {exc.code}).'
        except (OSError, ValueError, RecursionError, getpass.GetPassWarning) as exc:
            note = f'Kontoabfrage fehlgeschlagen ({type(exc).__name__}).'
        else:
            print('Anmeldung erfolgreich. Verbinde mit dem Gerätestatus.', flush=True)
            return account
        store.set_connection('denied', note)
        print(note, flush=True)
        if sys.stdin is None or not sys.stdin.isatty():
            return None
        if input('Enter für eine erneute Anmeldung, Q zum Beenden: ').strip():
            return None


def listen(mqtt, store, stop, account):
    email, broker_password, device_id = account
    topic = f'hebsiba/device/state/{device_id}'
    command_topic = f'hebsiba/app/{device_id}'
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id='airrex-view-' + uuid.uuid4().hex[:10],
        protocol=mqtt.MQTTv311, clean_session=True, reconnect_on_failure=False,
    )
    client.connect_timeout = 12
    subscribed = False
    subscription_id = None
    finished = False
    denied = False
    have_status = False
    next_status_query = 0
    status_queries = 0
    failure = 'Die Verbindung zum Gerätestatus wurde getrennt.'

    def on_connect(connection, userdata, flags, reason, properties):
        nonlocal subscription_id, finished, denied, failure
        if reason.is_failure:
            denied = finished = True
            failure = f'Der Broker hat die Anmeldung abgelehnt ({reason}).'
            return
        result, message_id = connection.subscribe(topic, qos=0)
        if result != mqtt.MQTT_ERR_SUCCESS:
            finished = True
            failure = f'Statusabonnement fehlgeschlagen (MQTT {result}).'
            return
        subscription_id = message_id

    def on_subscribe(connection, userdata, message_id, reasons, properties):
        nonlocal subscribed, finished, denied, failure, status_queries, next_status_query
        if message_id != subscription_id:
            return
        if len(reasons) != 1 or reasons[0].is_failure:
            denied = finished = True
            failure = 'Der Broker hat das Statusabonnement nicht freigegeben.'
            return
        subscribed = True
        store.set_connection('subscribed', 'Verbindung steht. Gerätestatus wird abgefragt.')
        print('Mit Gerätestatus verbunden.', flush=True)
        send(READ_STATE)
        status_queries = 1
        next_status_query = time.monotonic() + 4

    def on_message(connection, userdata, message):
        nonlocal have_status
        if message.topic == topic:
            have_status = store.receive(message.payload, message.retain) or have_status

    def send(payload):
        if stop.is_set():
            return False
        info = client.publish(command_topic, payload, qos=1, retain=False)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    try:
        client.username_pw_set(email, broker_password)
        client.tls_set_context(ssl.create_default_context())
        result = client.connect(HOST, 8883, keepalive=60)
        if result != mqtt.MQTT_ERR_SUCCESS:
            failure = f'Verbindung konnte nicht aufgebaut werden (MQTT {result}).'
            return True
        deadline = time.monotonic() + 15
        while not stop.is_set() and not finished:
            now = time.monotonic()
            if not subscribed and now >= deadline:
                failure = 'Der Broker hat das Statusabonnement nicht rechtzeitig bestätigt.'
                break
            result = client.loop(timeout=0.5)
            if result != mqtt.MQTT_ERR_SUCCESS:
                if not denied:
                    failure = f'Verbindung zum Gerätestatus getrennt (MQTT {result}).'
                break
            if subscribed and not stop.is_set():
                if (not have_status and status_queries < 3 and now >= next_status_query
                        and store.pause.snapshot()['phase'] != 'running'):
                    send(READ_STATE)
                    status_queries += 1
                    next_status_query = now + 4
                store.pause.step(lambda direction: send(RAISE_ONE_DEGREE if direction == 1 else LOWER_ONE_DEGREE),
                                 lambda: send(READ_STATE))
    except (OSError, ValueError) as exc:
        failure = f'Verbindung zum Gerätestatus fehlgeschlagen ({type(exc).__name__}).'
    finally:
        store.set_connection('denied' if denied else 'disconnected', failure)
        client.disconnect()
        if not stop.is_set():
            print(failure, flush=True)
    return not denied and not stop.is_set()


def keep_listening(mqtt, store, stop, account):
    for delay in (0, 2, 5, 10):
        if stop.wait(delay):
            return
        note = 'Der Gerätestatus wird verbunden.' if delay == 0 else 'Die Verbindung wird erneut aufgebaut.'
        store.set_connection('waiting', note)
        if not listen(mqtt, store, stop, account):
            return


def main():
    parser = argparse.ArgumentParser(description='Lokale Airrex-Web-App für den Thermostat')
    parser.add_argument('--beispiel', action='store_true', help='Offline mit fiktiven Beispielwerten')
    parser.add_argument('--geraet', help='Exakter Gerätename in der Kontoliste')
    parser.add_argument('--port', type=int, metavar='PORT', default=8765)
    parser.add_argument('--browser', action='store_true', help='Lokale Web-App im Browser öffnen')
    parser.add_argument('--vorheriger-sollwert', type=int, metavar='GRAD',
                        help='Einmaliger Wert für eine bereits bestehende Heizpause')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('--port muss zwischen 1024 und 65535 liegen')
    if args.vorheriger_sollwert is not None and not 1 <= args.vorheriger_sollwert <= 40:
        parser.error('--vorheriger-sollwert muss zwischen 1 und 40 liegen')

    store = StatusStore(example=args.beispiel)
    stop = threading.Event()
    worker = None
    try:
        assets = load_assets()
    except OSError:
        print('Die Dateien der Web-App fehlen. Bitte zuerst die ZIP-Datei vollständig entpacken.')
        return 1
    try:
        server = serve(store, args.port, assets)
    except OSError:
        print('Der lokale Port kann nicht geöffnet werden.')
        return 1
    with server:
        http_thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.2}, daemon=True)
        http_thread.start()
        try:
            if not args.beispiel:
                try:
                    import paho.mqtt.client as mqtt
                    if not hasattr(mqtt, 'CallbackAPIVersion'):
                        raise ImportError
                except ImportError:
                    print('Bitte zuerst die Abhängigkeiten installieren. Unter Windows: py -m pip install -r requirements.txt')
                    return 1

                account = sign_in(store, args.geraet)
                if account is None:
                    return 1
                app_data = Path(os.environ.get('LOCALAPPDATA') or Path(__file__).resolve().parent)
                path = app_data / 'AirrexHeizpause'
                store.pause.configure(RestoreState(path, account[2]), args.vorheriger_sollwert)
                worker = threading.Thread(target=keep_listening, args=(mqtt, store, stop, account), daemon=True)
                worker.start()
                del account
            url = f'http://127.0.0.1:{args.port}/'
            print(f'Im Browser öffnen: {url}', flush=True)
            if args.browser:
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            while http_thread.is_alive():
                http_thread.join(timeout=0.5)
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            stop.set()
            store.pause.disconnect()
            server.shutdown()
            if worker is not None:
                worker.join(timeout=1)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
