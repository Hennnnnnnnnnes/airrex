"""Authenticated same-origin API for the hosted thermostat."""

from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
import json
import os
import re
import secrets
import signal
import threading
import time
from urllib.error import HTTPError

import monitor


COOKIE = '__Host-airrex'
SESSION_SECONDS = 12 * 60 * 60
MAX_LOGIN_BYTES = 4096
SIGN_IN_MESSAGE = 'Bitte mit dem Rex-Nordic-Konto anmelden.'


class CloudApp:
    def __init__(self, origin, email, store, connect, disconnect):
        if not re.fullmatch(r'https://[a-z0-9][a-z0-9.-]*\.[a-z]{2,}', origin):
            raise ValueError('AIRREX_WEB_ORIGIN muss eine HTTPS-Adresse ohne Pfad sein.')
        if not email or '@' not in email:
            raise ValueError('AIRREX_LOGIN_EMAIL fehlt.')
        self.origin = origin
        self.email = email.casefold()
        self.store = store
        self.connect = connect
        self.disconnect = disconnect
        self.session_lock = threading.Lock()
        self.login_lock = threading.Lock()
        self.token = ''
        self.expires = 0
        self.next_login = 0

    def __call__(self, request, start_response):
        code, data, extra = self.dispatch(request)
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        headers = [('Content-Type', 'application/json; charset=utf-8'),
                   ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                   ('X-Content-Type-Options', 'nosniff'), *extra]
        start_response(f'{code} {HTTPStatus(code).phrase}', headers)
        return [body]

    def dispatch(self, request):
        method, path = request['REQUEST_METHOD'], request['PATH_INFO']
        if method == 'GET' and path == '/healthz':
            return 200, {'ready': True}, []

        origin = request.get('HTTP_ORIGIN')
        if origin not in (None, self.origin) or request.get('HTTP_SEC_FETCH_SITE') == 'cross-site':
            return self.message(403, 'Diese Anfrage gehört nicht zur Airrex-Web-App.')

        if method == 'POST' and path == '/api/anmelden':
            return self.sign_in(request)

        with self.session_lock:
            if not self.signed_in(request):
                return self.message(401, SIGN_IN_MESSAGE)
            if method == 'GET' and path == '/api/status':
                return 200, self.store.snapshot(), []
            if method != 'POST' or path not in (*monitor.ACTION_ROUTES, '/api/abmelden'):
                return self.message(404, 'Diese Seite gibt es nicht.')
            if origin != self.origin:
                return self.message(403, 'Steuere die Heizung über die Airrex-Web-App.')
            if self.read_json_body(request, 2) != b'{}':
                return self.message(400, 'Ungültige Anfrage.')
            if path == '/api/abmelden':
                if not self.login_lock.acquire(blocking=False):
                    return self.message(429, 'Eine Anmeldung läuft. Versuche es gleich erneut.')
                try:
                    self.token = ''
                    self.expires = 0
                    self.disconnect()
                finally:
                    self.login_lock.release()
                return 200, {'message': 'Abgemeldet.'}, [self.cookie('', 0)]
            code, message = self.store.pause.start(monitor.ACTION_ROUTES[path])
            return self.message(code, message)

    @staticmethod
    def message(code, text):
        return code, {'message': text}, []

    @staticmethod
    def read_json_body(request, maximum):
        length = request.get('CONTENT_LENGTH', '')
        if (request.get('CONTENT_TYPE') != 'application/json'
                or not re.fullmatch(r'[0-9]{1,5}', length)
                or not 1 <= int(length) <= maximum):
            return b''
        return request['wsgi.input'].read(int(length))

    @staticmethod
    def cookie(token, seconds):
        return ('Set-Cookie', f'{COOKIE}={token}; Path=/; Max-Age={seconds}; Secure; HttpOnly; SameSite=Strict')

    def signed_in(self, request):
        if not self.token or time.monotonic() >= self.expires:
            return False
        try:
            cookie = SimpleCookie(request.get('HTTP_COOKIE', '')).get(COOKIE)
        except CookieError:
            return False
        return bool(cookie and re.fullmatch(r'[A-Za-z0-9_-]{43}', cookie.value)
                    and secrets.compare_digest(cookie.value, self.token))

    def sign_in(self, request):
        if request.get('HTTP_ORIGIN') != self.origin:
            return self.message(403, 'Öffne die Anmeldung in der Airrex-Web-App.')
        try:
            data = json.loads(self.read_json_body(request, MAX_LOGIN_BYTES))
        except (ValueError, RecursionError):
            return self.message(400, 'Die Anmeldedaten konnten nicht gelesen werden.')
        if not isinstance(data, dict):
            return self.message(400, 'Die Anmeldedaten konnten nicht gelesen werden.')
        email, password = data.get('email'), data.get('password')
        if (not isinstance(email, str) or not isinstance(password, str)
                or not 1 <= len(email) <= 254 or not 1 <= len(password) <= 512
                or email.strip().casefold() != self.email):
            return self.message(401, 'Anmeldung nicht bestätigt.')
        if not self.login_lock.acquire(blocking=False):
            return self.message(429, 'Eine Anmeldung läuft. Warte kurz und versuche es erneut.')
        try:
            if time.monotonic() < self.next_login:
                return self.message(429, 'Bitte warte einen Moment und versuche es erneut.')
            self.next_login = time.monotonic() + 4
            try:
                self.connect(email.strip(), password)
            except HTTPError as error:
                error.close()
                if error.code in (401, 403):
                    return self.message(401, 'Anmeldung nicht bestätigt.')
                return self.message(503, 'Rex Nordic antwortet gerade nicht wie erwartet. Versuche es erneut.')
            except monitor.AccessDenied:
                return self.message(401, 'Anmeldung oder Geräteauswahl nicht bestätigt.')
            except (OSError, ValueError):
                return self.message(503, 'Die Verbindung konnte noch nicht aufgebaut werden. Versuche es erneut.')
            with self.session_lock:
                self.token = secrets.token_urlsafe(32)
                self.expires = time.monotonic() + SESSION_SECONDS
                return 200, {'message': 'Angemeldet.'}, [self.cookie(self.token, SESSION_SECONDS)]
        finally:
            self.login_lock.release()


class CloudDevice:
    def __init__(self, mqtt, store, storage_for, name):
        self.mqtt = mqtt
        self.store = store
        self.storage_for = storage_for
        self.name = name
        self.lock = threading.Lock()
        self.worker = None
        self.stop = threading.Event()
        self.device = None

    def connect(self, email, password):
        broker_password, devices = monitor.authenticate(email, password)
        device = monitor.select_device(devices, self.name, allow_prompt=False)
        with self.lock:
            if self.worker and self.worker.is_alive():
                if self.device == device and not self.stop.is_set():
                    return
                raise OSError('Die vorangegangene Verbindung wird noch beendet.')
            if not self.store.pause.configure(self.storage_for(device)):
                raise OSError('Der gespeicherte Sollwert kann gerade nicht gelesen werden.')
            self.device = device
            self.stop = threading.Event()
            self.worker = threading.Thread(target=monitor.keep_listening,
                                           args=(self.mqtt, self.store, self.stop, (email, broker_password, device)),
                                           daemon=True)
            self.worker.start()

    def disconnect(self):
        with self.lock:
            self.stop.set()
            self.store.set_connection('disconnected', 'Die Sitzung wurde beendet.')


def main():
    import paho.mqtt.client as mqtt
    from waitress import serve
    from cloud_storage import RedisRestoreState

    redis_url = os.environ.get('UPSTASH_REDIS_REST_URL', '')
    redis_token = os.environ.get('UPSTASH_REDIS_REST_TOKEN', '')
    if not redis_url or not redis_token:
        raise SystemExit('Der Upstash-Sollwertspeicher ist noch nicht konfiguriert.')
    store = monitor.StatusStore()
    device = CloudDevice(mqtt, store, lambda device_id: RedisRestoreState(redis_url, redis_token, device_id),
                         os.environ.get('AIRREX_DEVICE_NAME') or None)
    app = CloudApp(os.environ.get('AIRREX_WEB_ORIGIN', ''), os.environ.get('AIRREX_LOGIN_EMAIL', '').strip(),
                   store, device.connect, device.disconnect)

    def shutdown(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    try:
        serve(app, host='0.0.0.0', port=int(os.environ.get('PORT', '10000')), threads=8, connection_limit=80,
              max_request_body_size=MAX_LOGIN_BYTES, max_request_header_size=16384, channel_timeout=30)
    finally:
        device.disconnect()


if __name__ == '__main__':
    main()
