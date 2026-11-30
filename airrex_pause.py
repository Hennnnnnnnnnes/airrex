"""One thermostat transition at a time, driven by device status confirmations."""

import re
import threading
import time


MANUAL_STEPS = {'up': 1, 'down': -1}


def read_heater_status(data):
    if not isinstance(data, dict):
        return None
    compact = '0' in data
    if compact and data.get('104') != 'ESMLNOX':
        return None

    values = []
    for field in (2, 3, 5, 6, 8, 14):
        keys = (str(1000 + field), str(field)) if compact else (str(1000 + field),)
        candidates = set()
        for key in keys:
            if key not in data:
                continue
            value = data[key]
            if field == 14:
                if not isinstance(value, str) or value not in ('C', 'F'):
                    return None
            elif type(value) is str and re.fullmatch(r'-?[0-9]{1,4}', value):
                value = int(value)
            elif type(value) is not int:
                return None
            candidates.add(value)
        if len(candidates) != 1:
            return None
        values.append(candidates.pop())
    return tuple(values)


def eligible(status):
    if status is None:
        return False
    power, mode, target, locked, error, unit = status
    return (power, mode, locked, error, unit) == (1, 0, 0, 0, 'C') and 0 <= target <= 40


class PauseController:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._connected = False
        self._storage = None
        self._saved = None
        self._seed = None
        self._latest = None
        self._latest_at = 0
        self._phase = 'idle'
        self._message = ''
        self._action = None
        self._goal = None
        self._current = None
        self._pending_from = None
        self._wait_started = 0
        self._refresh_sent = False
        self._send_after = 0

    def configure(self, storage, seed=None):
        with self._lock:
            try:
                self._saved = storage.load()
                self._seed = seed if seed is not None and not storage.path.exists() else None
            except (OSError, ValueError):
                self._stop('Der vorherige Sollwert konnte nicht gelesen werden.')
                return False
            self._storage = storage
            return True

    def _save(self, record):
        try:
            self._storage.save(record)
        except (OSError, ValueError):
            self._storage = None
            self._stop('Der vorherige Sollwert konnte nicht gespeichert werden. Vorgang gestoppt.')
            return False
        self._saved = record
        return True

    def _reconcile(self, target):
        if self._storage is None:
            return False
        if self._seed is not None:
            seed = self._seed
            self._seed = None
            return self._save((seed, 0, None) if target == 0 else None)
        if self._saved is None:
            return True
        restore, confirmed, pending = self._saved[:3]
        if target == restore and confirmed == restore and pending is not None:
            return True  # First decrement may still be in flight.
        if target == restore or target not in (confirmed, pending):
            return self._save(None)
        if target == pending:
            if len(self._saved) == 4:
                return self._save(None)
            return self._save((restore, target, None))
        return True

    def connect(self):
        with self._lock:
            self._connected = True

    def disconnect(self):
        with self._lock:
            self._connected = False
            self._latest = None
            if self._phase == 'running':
                self._stop('Verbindung getrennt. Bitte den Sollwert am Gerät prüfen.')

    def _fresh_status(self):
        return self._latest if self._clock() - self._latest_at <= 30 else None

    def snapshot(self):
        with self._lock:
            status = self._fresh_status()
            restore = self._saved[0] if self._saved is not None else None
            available = self._storage is not None and self._connected and self._phase != 'running' and (
                status is None or eligible(status)
            )
            can_start = available and (status is None or status[2] > 0)
            can_resume = available and restore is not None and (status is None or status[2] < restore)
            can_raise = available and (status is None or status[2] < 40)
            can_lower = available and (status is None or status[2] > 0)
            message = self._message
            if self._phase == 'idle' and self._connected and status is not None and not eligible(status):
                message = ('Zum Start am Bedienfeld einschalten.' if status[0] == 0 else
                           'Für die Sollwertsteuerung braucht die Heizung den störungsfreien, entsperrten Thermostatmodus in °C.')
            return {'phase': self._phase, 'message': message, 'action': self._action,
                    'canStart': can_start, 'canResume': can_resume, 'canRaise': can_raise,
                    'canLower': can_lower, 'restoreTarget': restore}

    def start(self, action='pause'):
        with self._lock:
            if action not in ('pause', 'resume', 'up', 'down'):
                return 400, 'Unbekannte Aktion.'
            if not self._connected or self._storage is None:
                return 409, 'Keine Verbindung zum Gerätestatus.'
            if self._phase == 'running':
                return 409, 'Eine Sollwertänderung läuft bereits.'
            if action == 'resume' and self._saved is None:
                return 409, 'Es ist kein vorheriger Sollwert gespeichert.'
            goal = self._saved[0] if action == 'resume' else None if action in MANUAL_STEPS else 0
            status = self._fresh_status()
            if status is not None:
                if not eligible(status):
                    return 409, 'Das Gerät muss eingeschaltet, entsperrt und im störungsfreien Thermostatmodus sein.'
                if action == 'resume' and status[2] >= goal:
                    return 409, 'Der gespeicherte Wert liegt nicht über dem aktuellen Sollwert.'
                if action in MANUAL_STEPS and not 0 <= status[2] + MANUAL_STEPS[action] <= 40:
                    return 409, 'Die Temperaturgrenze ist erreicht.'
                if action == 'pause' and status[2] == 0:
                    self._action, self._goal = action, goal
                    self._done()
                    return 200, self._message
            self._action, self._goal = action, goal
            self._phase = 'running'
            self._message = 'Prüfe den aktuellen Gerätestatus.'
            self._current = self._pending_from = None
            self._wait_started = self._clock()
            self._refresh_sent = False
            return 202, self._message

    def _stop(self, message):
        self._phase = 'stopped'
        self._message = message

    def _done(self):
        self._phase = 'done'
        if self._action == 'pause':
            self._message = 'Heizpause aktiv. Das Gerät meldet 0 °C. Frostschutz bleibt aktiv.'
        elif self._action == 'resume':
            self._message = f'Vorheriger Sollwert wiederhergestellt. Das Gerät meldet {self._goal} °C.'
        else:
            self._message = f'Das Gerät bestätigt den Sollwert von {self._goal} °C.'

    def update_status(self, status):
        with self._lock:
            if not self._connected:
                return
            now = self._clock()
            self._latest = status
            self._latest_at = now
            if self._phase != 'running':
                if eligible(status):
                    self._reconcile(status[2])
                if self._phase == 'done' and (not eligible(status) or status[2] != self._goal):
                    self._phase = 'idle'
                    self._action = self._goal = None
                    self._message = ''
                return
            if ((self._current is None or self._pending_from is not None)
                    and now - self._wait_started >= 20):
                self._stop('Bestätigung ist zu spät eingetroffen. Vorgang gestoppt.')
                return
            if not eligible(status):
                self._stop('Gerätestatus unvollständig oder Betriebsbedingungen geändert. Vorgang gestoppt.')
                return

            target = status[2]
            if self._current is None:
                if not self._reconcile(target):
                    return
                if self._action in MANUAL_STEPS:
                    self._goal = target + MANUAL_STEPS[self._action]
                    if not 0 <= self._goal <= 40:
                        self._stop('Die Temperaturgrenze ist erreicht.')
                        return
                    if self._saved is not None and self._goal > self._saved[0]:
                        if not self._save(None):
                            return
                if self._action == 'resume':
                    if target != self._goal and (self._saved is None or self._saved[0] != self._goal):
                        self._stop('Der Sollwert wurde zwischenzeitlich geändert. Vorgang gestoppt.')
                        return
                elif self._goal == 0 and target > 0 and self._saved is None:
                    if not self._save((target, target, None)):
                        return
            elif self._pending_from is not None:
                if target == self._pending_from:
                    return
                if target != self._pending_from + self._direction():
                    self._stop(f'Unerwarteter Sollwert {target} °C. Vorgang gestoppt.')
                    return
                if self._saved is not None:
                    end_pause = (self._action == 'resume' and target == self._goal) or (self._action in MANUAL_STEPS and target > 0)
                    record = None if end_pause else (self._saved[0], target, None)
                    if not self._save(record):
                        return
                self._pending_from = None
            elif self._current is not None and target != self._current:
                self._stop(f'Sollwert wurde auf {target} °C geändert. Vorgang gestoppt.')
                return
            elif self._current is not None:
                return

            self._current = target
            if target == self._goal:
                self._done()
                return
            self._send_after = now + 0.5
            self._message = f'Ziel {self._goal} °C. Zuletzt bestätigt: {target} °C.'

    def _direction(self):
        return 1 if self._action in ('resume', 'up') else -1

    def step(self, publish, refresh):
        with self._lock:
            if not self._connected or self._phase != 'running':
                return
            now = self._clock()
            if self._current is None or self._pending_from is not None:
                waited = now - self._wait_started
                if waited >= 20:
                    self._stop('Kein passender neuer Gerätestatus empfangen. Vorgang gestoppt.')
                    return
                refresh_delay = 0 if self._current is None else 3
                if not self._refresh_sent and waited >= refresh_delay:
                    self._refresh_sent = True
                    if not refresh():
                        self._stop('Statusabfrage fehlgeschlagen. Vorgang gestoppt.')
                return

            if now < self._send_after:
                return
            if not eligible(self._fresh_status()):
                self._stop('Gerätestatus zu alt. Vorgang gestoppt.')
                return

            direction = self._direction()
            if self._saved is not None:
                next_target = self._current + direction
                record = (self._saved[0], self._current, next_target)
                if self._action in MANUAL_STEPS and next_target > 0:
                    record += (True,)
                if not self._save(record):
                    return
            self._pending_from = self._current
            self._wait_started = now
            self._refresh_sent = False
            if not publish(direction):
                self._stop('Temperaturschritt konnte nicht bestätigt werden. Vorgang gestoppt.')
