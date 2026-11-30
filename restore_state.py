"""Atomic local storage of the saved thermostat setting for one device."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional, Tuple, Union


SavedTarget = Union[Tuple[int, int, Optional[int]], Tuple[int, int, int, bool]]
MAX_STATE_LENGTH = 1024


def _validate(state):
    if state is None:
        return
    if not isinstance(state, tuple) or len(state) not in (3, 4):
        raise ValueError('Ungültiger gespeicherter Sollwert.')
    target, confirmed, pending = state[:3]
    if (type(target) is not int or type(confirmed) is not int
            or not 1 <= target <= 40 or not 0 <= confirmed <= target):
        raise ValueError('Ungültiger gespeicherter Sollwert.')
    if pending is not None and (type(pending) is not int or not 0 <= pending <= target
                                or abs(pending - confirmed) != 1):
        raise ValueError('Ungültiger gespeicherter Temperaturschritt.')
    if len(state) == 4 and (state[3] is not True or pending is None or pending == 0):
        raise ValueError('Ungültige Kennzeichnung für die Temperaturwahl.')


class RestoreState:
    def __init__(self, directory: Path, device_id: str):
        device_hash = sha256(device_id.encode('utf-8')).hexdigest()
        self._path = directory / f'restore-{device_hash}.json'

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> Optional[SavedTarget]:
        try:
            with self.path.open('r', encoding='utf-8') as file:
                content = file.read(MAX_STATE_LENGTH + 1)
        except FileNotFoundError:
            return None
        if len(content) > MAX_STATE_LENGTH:
            raise ValueError('Datei für gespeicherte Sollwerte ist zu groß.')
        stored = json.loads(content)
        if not isinstance(stored, dict) or type(stored.get('version')) is not int or stored['version'] != 1:
            raise ValueError('Unbekanntes Format für gespeicherte Sollwerte.')
        if 'state' not in stored:
            raise ValueError('Gespeicherter Sollwert fehlt.')
        state = stored['state']
        if isinstance(state, list):
            if len(state) != 3:
                raise ValueError('Ungültiger gespeicherter Sollwert.')
            state = tuple(state)
        if 'clear_after_step' in stored:
            if not isinstance(state, tuple) or stored['clear_after_step'] is not True:
                raise ValueError('Ungültige Kennzeichnung für die Temperaturwahl.')
            state += (True,)
        _validate(state)
        return state

    def save(self, state: Optional[SavedTarget]) -> None:
        _validate(state)
        self.load()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                    prefix='.airrex-', suffix='.tmp', delete=False) as file:
                temporary = Path(file.name)
                stored = {'version': 1, 'state': state if state is None else state[:3]}
                if state is not None and len(state) == 4:
                    stored['clear_after_step'] = True
                json.dump(stored, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
