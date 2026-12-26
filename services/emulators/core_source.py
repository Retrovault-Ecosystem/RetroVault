"""Optional private source for the user's independent Managed Libretro repository.

Only the active HTTPS connection needs the client key. Library browsing reads
local metadata only. The application's approved artifact always wins.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import re

from config.paths import data_home
from services import file_guard


def access_home():
    return data_home() / 'retrovault-core-access'


def _protected(info):
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError('The private core connection must be accessible to your account only.')


def _read(folder, name, limit=8192):
    info = folder.info(name)
    if info is None:
        raise ValueError('Incomplete private core connection. Repair your private source.')
    _protected(info)
    return folder.read(name, limit=limit, expected=info)


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('Duplicate private core connection field.')
    return value


@dataclass(frozen=True, slots=True)
class Connection:
    port: int
    server: str
    client: str
    inventory: str

    @property
    def base(self):
        return f'https://127.0.0.1:{self.port}/cores'

    @classmethod
    def load(cls, folder):
        _protected(os.fstat(folder.fd))
        try:
            value = json.loads(_read(folder, 'connection.json', 512), object_pairs_hook=_unique)
        except (ValueError, RecursionError) as exc:
            raise ValueError('Invalid private core connection.') from exc
        keys = ('server', 'client', 'inventory')
        if (type(value) is not dict or value.keys() != {'port', *keys}
                or type(value['port']) is not int or not 1024 <= value['port'] <= 65535
                or any(type(value[k]) is not str or not re.fullmatch('[a-f0-9]{64}', value[k]) for k in keys)):
            raise ValueError('Invalid private core connection.')
        return cls(**value)

    def credentials(self):
        """Read the private key only after explicit consent for this endpoint."""
        with file_guard.directory(access_home()) as folder:
            if self.load(folder) != self:
                raise ValueError('The private core connection changed during setup.')
            server = _read(folder, 'server.pem')
            client = _read(folder, 'client.pem')
            if sha256(server).hexdigest() != self.server or sha256(client).hexdigest() != self.client:
                raise ValueError('The private core certificates have changed.')
            key = _read(folder, 'client-key.pem')
            return server, client, key


def paired(artifact):
    """A server cannot promote an unknown build to an approved one."""
    try:
        with file_guard.directory(access_home()) as folder:
            connection = Connection.load(folder)
            encoded = _read(folder, 'inventory.json', limit=256 * 1024)
    except FileNotFoundError:
        return None
    if sha256(encoded).hexdigest() != connection.inventory:
        raise ValueError('The private core inventory changed. Check the source.')
    try:
        entries = json.loads(encoded, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError('Invalid private core inventory.') from exc
    if type(entries) is not dict:
        raise ValueError('Invalid private core inventory.')
    row = entries.get(artifact.sha256)
    if row is None:
        return None
    if row != [artifact.filename, artifact.size] or type(row[1]) is not int:
        raise ValueError('The private core inventory differs from the approved build.')
    return connection
