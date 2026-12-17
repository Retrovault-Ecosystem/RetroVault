"""Resumable identity migration through the existing persistence services.

The registry commits first. Each backed-up store then commits independently;
repeating after interruption uses the same IDs and retains unresolved keys.
"""
import json


def write_store(source, data, *, migrate=False):
    """Publish against the exact bytes decoded by this edit."""
    backup = source.path.name + '.pre-identity.bak' if migrate else None
    payload = (json.dumps(data, indent=2, sort_keys=True) + '\n').encode('utf-8')
    source.publish(payload, backup=backup)


def mapped_list(values, mapping):
    return list(dict.fromkeys(mapping.get(value, value) for value in values))


def migrate_stores(mapping, *stores):
    # Validate every input before changing any store. Later I/O failures are
    # recoverable by retry; this is intentionally not a cross-file transaction.
    for store in stores:
        store.validate_identity_migration()
    for store in stores:
        store.migrate_identities(mapping)
