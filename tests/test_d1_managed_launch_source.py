"""Review the native launcher control flow without compiling or running it."""

from pathlib import Path
import re

import pytest


SOURCE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment/launch-gate.c'
CHECKS = (
    ('argc != 1 || !exact_identity()', 'BAD_ENTRY'),
    ('!exact_capabilities(SETUP_CAPS)', 'BAD_ENTRY_CAPS'),
    ('prctl(PR_SET_DUMPABLE, 0L, 0L, 0L, 0L) != 0', 'BAD_DUMPABILITY'),
    ('close_range(3, ~0U, 0) != 0', 'BAD_DESCRIPTORS'),
    ('setgroups(0, NULL) != 0 || getgroups(0, NULL) != 0', 'BAD_GROUPS'),
    ('prctl(PR_CAP_AMBIENT, (unsigned long)PR_CAP_AMBIENT_CLEAR_ALL, 0L, 0L, 0L) != 0', 'BAD_AMBIENT_DROP'),
    ('prctl(PR_CAPBSET_DROP, (unsigned long)CAP_SETGID, 0L, 0L, 0L) != 0', 'BAD_BOUNDING_DROP'),
    ('prctl(PR_CAPBSET_DROP, (unsigned long)CAP_SETPCAP, 0L, 0L, 0L) != 0', 'BAD_BOUNDING_DROP'),
    ('syscall(SYS_capset, &header, zero) != 0', 'BAD_CAPSET'),
    ('!exact_identity() || getgroups(0, NULL) != 0 || !exact_capabilities(0)', 'BAD_FINAL_STATE'),
)


@pytest.fixture
def launcher_source():
    return re.sub(r'/\*.*?\*/', '', SOURCE.read_text(), flags=re.DOTALL)


def test_privileged_transition_precedes_fixed_gate_exec(launcher_source):
    body = launcher_source.split('int main(int argc, char **argv) {', 1)[1]
    guards = re.findall(r'if \((.*?)\)\s*_exit\((\w+)\);', body, flags=re.DOTALL)
    assert tuple(guards) == CHECKS
    after_checks = body.rsplit('_exit(BAD_FINAL_STATE);', 1)[1]
    assert after_checks.strip() == (
        'char *const gate_args[] = { "/gate", NULL };\n'
        '    char *const gate_env[] = { NULL };\n'
        '    execve(gate_args[0], gate_args, gate_env);\n'
        '    _exit(BAD_GATE_EXEC);\n}'
    )
    assert len(re.findall(r'\bexecve\(', launcher_source)) == 1
    assert not re.search(r'\b(?:fork|socket|connect|send|fexecve|execv)\(', launcher_source)


def test_initial_and_terminal_checks_cover_credential_state(launcher_source):
    assert 'SETUP_CAPS = (1U << CAP_SETGID) | (1U << CAP_SETPCAP)' in launcher_source
    assert 'WORKLOAD_ID = 60321' in launcher_source
    for group in ('uid', 'gid'):
        for role in ('real', 'effective', 'saved'):
            assert f'{role}_{group} == WORKLOAD_ID' in launcher_source
        assert f'setfs{group}(({group}_t)-1) == WORKLOAD_ID' in launcher_source
    assert 'prctl(PR_GET_NO_NEW_PRIVS, 0L, 0L, 0L, 0L) == 1' in launcher_source
    assert 'prctl(PR_GET_SECUREBITS, 0L, 0L, 0L, 0L) == 0' in launcher_source
    for field in ('effective', 'permitted', 'inheritable'):
        assert f'data[0].{field} != expected' in launcher_source
        assert f'data[1].{field}' in launcher_source
    assert 'const struct __user_cap_data_struct zero[_LINUX_CAPABILITY_U32S_3] = {0};' in launcher_source
    assert 'bound != wanted' in launcher_source
    assert 'PR_CAPBSET_READ, capability' in launcher_source
    assert 'PR_CAP_AMBIENT_IS_SET, capability, 0L, 0L) != wanted' in launcher_source
    assert 'bound < 0 && errno == EINVAL && capability > CAP_LAST_CAP' in launcher_source
