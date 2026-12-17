"""D1 credential parsing and production policy checks without privileged setup."""

from dataclasses import replace
import os
import socket
import sys

import pytest

from services.libretro_runtime.workload_credentials import (
    MAX_STATUS_BYTES,
    ProductionCredentialPolicy,
    ReleasePeer,
    WorkloadCredentials,
    observe_release_peer,
    parse_proc_status,
    require_distinct_host_workload,
    verify_production_credentials,
)


STATUS = (
    b"Name:\tprobe\xff\n"
    b"Uid:\t3001\t3001\t3001\t3001\n"
    b"Gid:\t4001\t4001\t4001\t4001\n"
    b"Groups:\t \n"
    b"CapInh:\t0000000000000000\n"
    b"CapPrm:\t0000000000000000\n"
    b"CapEff:\t0000000000000000\n"
    b"CapBnd:\t0000000000000000\n"
    b"CapAmb:\t0000000000000000\n"
    b"NoNewPrivs:\t1\n"
)
POLICY = ProductionCredentialPolicy(21, 3001, 4001, 3002, 4002, 3003, 4003)
ROOT_PEER = ReleasePeer(21, 0, 0)


def test_parse_status_records_exact_kernel_values():
    raw = STATUS.replace(b"Groups:\t ", b"Groups:\t4001 4008 ")
    raw = raw.replace(b"CapBnd:\t0000000000000000", b"CapBnd:\t00000000000000ff")
    raw = raw.replace(b"NoNewPrivs:\t1", b"NoNewPrivs:\t0")

    assert parse_proc_status(raw) == WorkloadCredentials(
        (3001, 3001, 3001, 3001), (4001, 4001, 4001, 4001), (4001, 4008),
        0, 0, 0, 255, 0, False,
    )


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        bytearray(STATUS),
        STATUS[:-1],
        STATUS + b"\0\n",
        STATUS + b"x" * MAX_STATUS_BYTES + b"\n",
        STATUS + b"CapEff:\t0000000000000000\n",
        STATUS.replace(b"CapPrm:", b"Other:"),
        STATUS.replace(b"Groups:", b"Other:"),
        STATUS.replace(b"NoNewPrivs:", b"Other:"),
        STATUS.replace(b"3001\t3001\t3001\t3001", b"3001\t3001\t3001"),
        STATUS.replace(b"4001\t4001\t4001\t4001", b"4001\t4001\t4001\t4001\t4001"),
        STATUS.replace(b"3001\t", b"bad\t"),
        STATUS.replace(b"3001\t", b"4294967295\t"),
        STATUS.replace(b"4001\t", b"-4001\t"),
        STATUS.replace(b"Groups:\t ", b"Groups:\tbad"),
        STATUS.replace(b"CapInh:\t0000000000000000", b"CapInh:\t0"),
        STATUS.replace(b"CapBnd:\t0000000000000000", b"CapBnd:\t000000000000000x"),
        STATUS.replace(b"NoNewPrivs:\t1", b"NoNewPrivs:\t2"),
        STATUS.replace(b"NoNewPrivs:\t1", b"NoNewPrivs:\t1 1"),
    ],
)
def test_parser_rejects_missing_duplicate_oversized_and_malformed_status(raw):
    with pytest.raises(ValueError):
        parse_proc_status(raw)


def test_production_comparator_accepts_exact_distinct_roles_and_pinned_root_peer():
    verify_production_credentials(parse_proc_status(STATUS), POLICY, ROOT_PEER)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("controller_pid", True),
        ("controller_pid", 0),
        ("workload_uid", 0),
        ("workload_gid", 0),
        ("backup_uid", POLICY.workload_uid),
        ("backup_gid", POLICY.watchdog_gid),
        ("watchdog_uid", True),
        ("watchdog_gid", 2**32 - 1),
    ],
)
def test_production_policy_rejects_root_shared_and_invalid_assignments(field, value):
    with pytest.raises(ValueError):
        verify_production_credentials(parse_proc_status(STATUS), replace(POLICY, **{field: value}), ROOT_PEER)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("uids", (0, 0, 0, 0)),
        ("uids", (3001, 3001, 0, 3001)),
        ("uids", (3001, 3002, 3001, 3001)),
        ("uids", (3001, 3001, 3001, 3002)),
        ("gids", (4002, 4001, 4001, 4001)),
        ("groups", (4001,)),
        ("groups", []),
        ("cap_inh", 1),
        ("cap_prm", 1),
        ("cap_eff", 1),
        ("cap_bnd", 1),
        ("cap_amb", 1),
        ("cap_eff", False),
        ("no_new_privs", False),
        ("no_new_privs", 1),
    ],
)
def test_production_comparator_rejects_identity_or_privilege_drift(field, value):
    altered = replace(parse_proc_status(STATUS), **{field: value})
    with pytest.raises(ValueError):
        verify_production_credentials(altered, POLICY, ROOT_PEER)


@pytest.mark.parametrize(
    "peer",
    [None, ReleasePeer(22, 0, 0), ReleasePeer(21, 3001, 4001),
     ReleasePeer(21, False, 0), ReleasePeer(21, 0, -1)],
)
def test_production_comparator_requires_the_pinned_root_release_peer(peer):
    with pytest.raises(ValueError, match="Release peer"):
        verify_production_credentials(parse_proc_status(STATUS), POLICY, peer)


def test_host_role_condition_uses_effective_kernel_ids():
    actual = replace(parse_proc_status(STATUS), uids=(3010, 3001, 3011, 3012))
    require_distinct_host_workload(actual, 3010, 4003)
    for controller in ((3001, 4003), (3003, 4001)):
        with pytest.raises(ValueError, match="share a host UID or GID"):
            require_distinct_host_workload(actual, *controller)


def test_host_role_condition_rejects_incomplete_or_invalid_observation():
    actual = replace(parse_proc_status(STATUS), uids=(3001,))
    with pytest.raises(ValueError, match="Invalid workload host UID or GID"):
        require_distinct_host_workload(actual, 3003, 4003)
    with pytest.raises(ValueError, match="Invalid controller host UID or GID"):
        require_distinct_host_workload(parse_proc_status(STATUS), False, 4003)


@pytest.mark.skipif(sys.platform != 'linux' or os.geteuid() == 0,
                    reason='requires an unprivileged Linux kernel peer')
def test_kernel_nonroot_peer_cannot_satisfy_root_peer_check():
    controller, worker = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with controller, worker:
        peer = observe_release_peer(worker)
        assert peer == ReleasePeer(os.getpid(), os.geteuid(), os.getegid())
        with pytest.raises(ValueError, match='pinned root controller'):
            verify_production_credentials(parse_proc_status(STATUS),
                                          replace(POLICY, controller_pid=os.getpid()), peer)
