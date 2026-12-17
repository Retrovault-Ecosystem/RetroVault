"""Bounded kernel credential parsing and the D1 production admission check.

Read status in the controller's host view through a directory bound to the
owned, still-gated process. Keep the pidfd live while reading and comparing.
The caller supplies the frozen role assignments and the kernel-observed
release peer, bound independently to the run and authenticated controller.
"""

from dataclasses import dataclass
import re
import socket
import struct


MAX_STATUS_BYTES = 16 * 1024
_MAX_LINUX_ID = (1 << 32) - 2
_MAX_PID = (1 << 31) - 1
_CAP_FIELDS = (b'CapInh', b'CapPrm', b'CapEff', b'CapBnd', b'CapAmb')
_STATUS_FIELDS = frozenset((b'Uid', b'Gid', b'Groups', b'NoNewPrivs', *_CAP_FIELDS))
_UCRED = struct.Struct('=iII')


@dataclass(frozen=True)
class WorkloadCredentials:
    """UID and GID tuples in real, effective, saved, and filesystem order."""

    uids: tuple[int, int, int, int]
    gids: tuple[int, int, int, int]
    groups: tuple[int, ...]
    cap_inh: int
    cap_prm: int
    cap_eff: int
    cap_bnd: int
    cap_amb: int
    no_new_privs: bool


@dataclass(frozen=True)
class ProductionCredentialPolicy:
    controller_pid: int
    workload_uid: int
    workload_gid: int
    backup_uid: int
    backup_gid: int
    watchdog_uid: int
    watchdog_gid: int


@dataclass(frozen=True)
class ReleasePeer:
    """Host-visible kernel socket peer identity for the actual release channel."""

    pid: int
    uid: int
    gid: int


def _linux_id(value):
    return type(value) is int and 0 <= value <= _MAX_LINUX_ID


def observe_release_peer(channel: socket.socket) -> ReleasePeer:
    """Read the kernel peer for an already owned, connected AF_UNIX gate."""
    if type(channel) is not socket.socket or channel.family != socket.AF_UNIX:
        raise ValueError('Release credentials require an owned AF_UNIX socket.')
    raw = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size)
    if len(raw) != _UCRED.size:
        raise ValueError('Incomplete kernel release peer credentials.')
    pid, uid, gid = _UCRED.unpack(raw)
    if not 1 <= pid <= _MAX_PID or not _linux_id(uid) or not _linux_id(gid):
        raise ValueError('Invalid kernel release peer credentials.')
    return ReleasePeer(pid, uid, gid)


def _parse_ids(values, *, field, count=None):
    if count is not None and len(values) != count:
        raise ValueError(f'Wrong number of kernel IDs in {field}.')
    ids = []
    for value in values:
        if re.fullmatch(rb'[0-9]{1,10}', value) is None:
            raise ValueError(f'Invalid kernel ID in {field}.')
        number = int(value)
        if not _linux_id(number):
            raise ValueError(f'Invalid kernel ID in {field}.')
        ids.append(number)
    return tuple(ids)


def parse_proc_status(raw: bytes) -> WorkloadCredentials:
    """Parse the required credential fields from a bounded proc status read."""
    if (type(raw) is not bytes or not 0 < len(raw) <= MAX_STATUS_BYTES
            or not raw.endswith(b'\n') or b'\0' in raw):
        raise ValueError('Incomplete or oversized kernel credential status.')

    fields = {}
    for line in raw.split(b'\n'):
        name, delimiter, value = line.partition(b':')
        if not delimiter or name not in _STATUS_FIELDS:
            continue
        if name in fields:
            raise ValueError('Duplicate kernel credential field.')
        # Only the whitespace emitted by proc is meaningful here.
        value = value.strip(b' \t')
        fields[name] = re.split(rb'[ \t]+', value) if value else []
    if fields.keys() != _STATUS_FIELDS:
        raise ValueError('Missing kernel credential fields.')

    capabilities = []
    for name in _CAP_FIELDS:
        values = fields[name]
        if len(values) != 1 or re.fullmatch(rb'[0-9a-f]{16}', values[0]) is None:
            raise ValueError(f'Invalid capability mask in {name.decode("ascii")}.')
        capabilities.append(int(values[0], 16))
    flags = fields[b'NoNewPrivs']
    if flags not in ([b'0'], [b'1']):
        raise ValueError('Invalid kernel no-new-privileges flag.')
    return WorkloadCredentials(
        _parse_ids(fields[b'Uid'], field='Uid', count=4),
        _parse_ids(fields[b'Gid'], field='Gid', count=4),
        _parse_ids(fields[b'Groups'], field='Groups'),
        *capabilities, flags == [b'1'],
    )


def require_distinct_host_workload(actual: WorkloadCredentials, controller_uid: int,
                                   controller_gid: int) -> None:
    """Check the single host-role separation condition, independent of user namespaces."""
    if not _linux_id(controller_uid) or not _linux_id(controller_gid):
        raise ValueError('Invalid controller host UID or GID.')
    if type(actual) is not WorkloadCredentials:
        raise ValueError('A kernel workload credential observation is required.')
    if any(type(ids) is not tuple or len(ids) != 4 or not all(_linux_id(value) for value in ids)
           for ids in (actual.uids, actual.gids)):
        raise ValueError('Invalid workload host UID or GID.')
    if actual.uids[1] == controller_uid or actual.gids[1] == controller_gid:
        raise ValueError('Workload and controller share a host UID or GID.')


def verify_production_credentials(actual: WorkloadCredentials, policy: ProductionCredentialPolicy,
                                  peer: ReleasePeer) -> None:
    """Reject credential or release-peer drift before considering gate release."""
    if type(policy) is not ProductionCredentialPolicy:
        raise ValueError('A frozen production credential policy is required.')
    if type(policy.controller_pid) is not int or not 1 <= policy.controller_pid <= _MAX_PID:
        raise ValueError('Invalid pinned controller PID.')
    uids = (policy.workload_uid, policy.backup_uid, policy.watchdog_uid)
    gids = (policy.workload_gid, policy.backup_gid, policy.watchdog_gid)
    if (any(not _linux_id(value) or value == 0 for value in (*uids, *gids))
            or len(set(uids)) != 3 or len(set(gids)) != 3):
        raise ValueError('Workload, backup and watchdog require distinct nonroot host IDs.')

    if type(actual) is not WorkloadCredentials:
        raise ValueError('A kernel workload credential observation is required.')
    for name, values, expected in (
        ('UID', actual.uids, policy.workload_uid), ('GID', actual.gids, policy.workload_gid),
    ):
        if (type(values) is not tuple or len(values) != 4
                or any(type(value) is not int or value != expected for value in values)):
            raise ValueError(f'Workload {name} does not match its dedicated host identity.')
    if type(actual.groups) is not tuple or actual.groups:
        raise ValueError('Workload retained supplementary groups.')
    for mask in (actual.cap_inh, actual.cap_prm, actual.cap_eff, actual.cap_bnd, actual.cap_amb):
        if type(mask) is not int or mask != 0:
            raise ValueError('Workload retained capabilities.')
    if actual.no_new_privs is not True:
        raise ValueError('Workload is missing no-new-privileges.')
    if (type(peer) is not ReleasePeer or type(peer.pid) is not int or peer.pid != policy.controller_pid
            or type(peer.uid) is not int or peer.uid != 0 or not _linux_id(peer.gid)):
        raise ValueError('Release peer is missing or differs from the pinned root controller.')
