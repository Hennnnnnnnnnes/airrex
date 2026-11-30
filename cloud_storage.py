"""Persist the saved thermostat setting while the hosted app is stopped."""

from hashlib import sha256
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError
from urllib import request

from restore_state import MAX_STATE_LENGTH, _validate


_UNREAD = object()
_RESPONSE_LIMIT = 4 * MAX_STATE_LENGTH
_ENDPOINT = re.compile(r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.upstash\.io/?')
_SAVE_IF_UNCHANGED = '''
local expected = false
if ARGV[1] == "present" then expected = ARGV[2] end
if redis.call("GET", KEYS[1]) ~= expected then return 0 end
redis.call("SET", KEYS[1], ARGV[3])
return 1
'''


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new_url):
        return None


class RedisRestoreState:
    def __init__(self, url, token, device_id):
        if not isinstance(url, str) or not _ENDPOINT.fullmatch(url):
            raise ValueError('Die Upstash-Adresse muss eine HTTPS-REST-Adresse sein.')
        if not isinstance(token, str) or not re.fullmatch(r'[!-~]+', token):
            raise ValueError('Der Upstash-Zugang fehlt oder ist ungültig.')
        self._url = url.rstrip('/') + '/'
        self._token = token
        self._key = 'airrex:restore:v1:' + sha256(device_id.encode('utf-8')).hexdigest()
        self._opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
        self._last_value = _UNREAD

    def _command(self, *parts):
        req = request.Request(
            self._url, method='POST', data=json.dumps(parts).encode('utf-8'),
            headers={'Authorization': 'Bearer ' + self._token, 'Content-Type': 'application/json',
                     'Accept': 'application/json'},
        )
        try:
            with self._opener.open(req, timeout=4) as response:
                raw = response.read(_RESPONSE_LIMIT + 1)
        except HTTPError as exc:
            exc.close()
            raise OSError('Der Sollwertspeicher hat die Anfrage abgelehnt.') from None
        except (OSError, HTTPException):
            raise OSError('Der Sollwertspeicher ist nicht erreichbar.') from None
        if len(raw) > _RESPONSE_LIMIT:
            raise ValueError('Antwort des Sollwertspeichers ist zu groß.')
        try:
            reply = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError('Antwort des Sollwertspeichers ist ungültig.') from None
        if not isinstance(reply, dict) or 'result' not in reply or 'error' in reply:
            raise OSError('Der Sollwertspeicher konnte die Anfrage nicht ausführen.')
        return reply['result']

    def load(self):
        raw = self._command('GET', self._key)
        if raw is None:
            self._last_value = None
            return None
        if not isinstance(raw, str) or len(raw) > MAX_STATE_LENGTH:
            raise ValueError('Gespeicherter Sollwert ist ungültig.')
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError('Gespeicherter Sollwert ist ungültig.') from None
        if not isinstance(record, dict) or type(record.get('version')) is not int or record['version'] != 1:
            raise ValueError('Unbekanntes Format für gespeicherte Sollwerte.')
        if 'state' not in record or (record['state'] is not None and not isinstance(record['state'], list)):
            raise ValueError('Gespeicherter Sollwert ist ungültig.')
        state = None if record['state'] is None else tuple(record['state'])
        _validate(state)
        self._last_value = raw
        return state

    def save(self, state):
        _validate(state)
        if self._last_value is _UNREAD:
            self.load()
        previous = self._last_value
        updated = json.dumps({'version': 1, 'state': state}, separators=(',', ':'))
        presence = 'missing' if previous is None else 'present'
        result = self._command('EVAL', _SAVE_IF_UNCHANGED, '1', self._key, presence, previous or '', updated)
        if type(result) is not int or result != 1:
            raise OSError('Der gespeicherte Sollwert wurde zwischenzeitlich geändert.')
        self._last_value = updated
