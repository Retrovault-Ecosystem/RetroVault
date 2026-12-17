"""Explicit offline delivery. Producer validation stays in RVDB; activation is atomic.

The checkpoint is published before activation. It records intent, not proof that
activation finished. Rollback never swaps copies, so retries are idempotent.
"""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import re

from services import file_guard as guard
from services.rvdb import RVDBService, RVDBError

PRODUCER_REPOSITORY = 'https://github.com/Retrovault-Ecosystem/RVDB'


def _sha(payload):
    return hashlib.sha256(payload).hexdigest()


def _publish(path, payload, *, parent, expected, check):
    return parent.write(path.name, payload, expected=expected, check=check, prefix='.rvdb-stage-')


def _paths(destination):
    destination = Path(destination).expanduser().absolute()
    return destination, destination.with_name(destination.name + '.rollback.json')


@contextmanager
def _locked(destination):
    lock = destination.name + '.delivery.lock'
    with guard.directory(destination.parent, create=True, lock=fcntl.LOCK_EX) as parent:
        with guard.locked_file(parent, lock, create=True) as check:
            yield parent, check
            check()


def install_bundle(source, destination, *, expected_sha256, producer_commit):
    """Caller obtains the pin from the trusted producer, independently of the file."""
    if not re.fullmatch(r'[0-9a-f]{64}', expected_sha256 or ''):
        raise ValueError('Expected SHA-256 must be 64 lowercase hexadecimal characters.')
    if not re.fullmatch(r'[0-9a-f]{40}', producer_commit or ''):
        raise ValueError('Producer commit must be a full 40-character hexadecimal commit ID.')
    payload = guard.read(Path(source).expanduser(), single=False)
    if _sha(payload) != expected_sha256:
        raise ValueError('Candidate does not match the independently approved SHA-256.')
    RVDBService.validate_payload(payload)
    destination, checkpoint = _paths(destination)
    with _locked(destination) as (parent, check_lock):
        active = parent.info(destination.name)
        rollback = parent.info(checkpoint.name)
        previous = parent.read(destination.name, expected=active) if active is not None else None
        if previous == payload:
            return expected_sha256  # Do not replace the useful rollback point.
        if previous is not None:
            RVDBService.validate_payload(previous)
        record = {'version': 1, 'destination': str(destination),
                  'producer_repository': PRODUCER_REPOSITORY, 'producer_commit': producer_commit,
                  'candidate_sha256': expected_sha256,
                  'previous_sha256': _sha(previous) if previous is not None else None,
                  'previous_payload': base64.b64encode(previous).decode('ascii') if previous is not None else None}

        def check_previous():
            check_lock()
            parent.verify(destination.name, active)

        saved = _publish(checkpoint, (json.dumps(record, sort_keys=True, indent=2)+'\n').encode(),
                         parent=parent, expected=rollback, check=check_previous)

        def check_backup():
            check_lock()
            parent.verify(checkpoint.name, saved)

        _publish(destination, payload, parent=parent, expected=active, check=check_backup)
    return expected_sha256


def rollback_bundle(destination):
    destination, checkpoint = _paths(destination)
    with _locked(destination) as (parent, check_lock):
        active = parent.info(destination.name)
        rollback = parent.info(checkpoint.name)
        record = json.loads(parent.read(checkpoint.name, expected=rollback))
        if not isinstance(record, dict) or record.get('version') != 1 or record.get('destination') != str(destination):
            raise ValueError('Rollback checkpoint does not match this destination.')
        if record.get('previous_payload') is None:
            raise ValueError('No previous bundle exists for rollback.')
        try:
            payload = base64.b64decode(record['previous_payload'], validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError('Invalid rollback payload.') from exc
        if _sha(payload) != record.get('previous_sha256'):
            raise ValueError('Rollback checksum mismatch.')
        RVDBService.validate_payload(payload)
        current = parent.read(destination.name, expected=active) if active is not None else None
        if current == payload:
            return _sha(payload)
        if current is not None and _sha(current) != record.get('candidate_sha256'):
            try:
                RVDBService.validate_payload(current)
            except RVDBError:
                pass  # Explicit rollback can recover an unreadable active bundle.
            else:
                raise ValueError('Installed bundle changed outside this delivery checkpoint; refusing rollback.')

        def check_backup():
            check_lock()
            parent.verify(checkpoint.name, rollback)

        _publish(destination, payload, parent=parent, expected=active, check=check_backup)
    return _sha(payload)
