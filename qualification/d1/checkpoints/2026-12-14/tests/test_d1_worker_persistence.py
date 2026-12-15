from dataclasses import replace
from threading import Thread, get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.libretro_runtime.worker_clock import CoreClock
from services.libretro_runtime.worker_persistence import (
    SaveBinding, SavePayload, StartupSram, StartupSramReceipt, StateCommand, WorkerSaveSession,
)


BINDING = SaveBinding('library-run', 'a' * 64)


def setup(*commands, sram=None):
    core = Mock(phase='prepared', frames=0, failure=None)
    core.serialize_state.return_value = b'checkpoint'
    core.snapshot_sram.return_value = b'final SRAM'
    port = Mock()
    port.startup_sram.return_value = StartupSram(BINDING, sram)
    port.publish_startup.side_effect = lambda receipt: receipt.sha256
    port.receive_state.side_effect = commands
    port.publish_save.side_effect = lambda result: result.sha256
    return core, port, WorkerSaveSession(BINDING, port)


def test_pre_frame_restore_and_state_commands_have_exact_result_bindings():
    checkpoint = SavePayload.from_bytes(b'prior state')
    save = StateCommand(BINDING, 1, 'SAVE_STATE', 4, None)
    load = StateCommand(BINDING, 2, 'LOAD_STATE', 4, checkpoint)
    core, port, saves = setup(save, load, None, sram=SavePayload.from_bytes(b'prior SRAM'))
    saves.start(core)
    core.restore_sram.assert_called_once_with(b'prior SRAM')
    port.publish_startup.assert_called_once_with(
        StartupSramReceipt(BINDING, 'RESTORED', SavePayload.from_bytes(b'prior SRAM').sha256),
    )
    assert saves.service(core) is True
    assert saves.service(core) is True
    assert saves.service(core) is False
    saves.finish(core)

    core.unserialize_state.assert_called_once_with(checkpoint.data)
    a, b, final = [call.args[0] for call in port.publish_save.call_args_list]
    assert (a.operation, a.sequence, a.slot, a.request_sha256, a.payload.data) == (
        'SAVE_STATE', 1, 4, save.sha256, b'checkpoint',
    )
    assert (b.operation, b.sequence, b.slot, b.request_sha256, b.payload) == ('LOAD_STATE', 2, 4, load.sha256, None)
    assert (final.operation, final.sequence, final.slot, final.request_sha256, final.payload.data) == (
        'FINAL_SRAM', 3, None, None, b'final SRAM',
    )
    assert replace(b, request_sha256=replace(load, payload=SavePayload.from_bytes(b'other')).sha256).sha256 != b.sha256
    with pytest.raises(RuntimeError):
        saves.finish(core)
    core.snapshot_sram.assert_called_once()


@pytest.mark.parametrize('startup', [
    None, StartupSram(SaveBinding('other-run', 'a' * 64), None),
    StartupSram(BINDING, SavePayload(b'wrong digest', 12, 'b' * 64)),
])
def test_startup_refusal_leaves_core_untouched(startup):
    core, port, saves = setup()
    port.startup_sram.return_value = startup
    with pytest.raises(ValueError):
        saves.start(core)
    core.restore_sram.assert_not_called()
    port.publish_startup.assert_not_called()
    with pytest.raises(RuntimeError):
        saves.start(core)


@pytest.mark.parametrize('change', [
    {'sequence': 2}, {'sequence': True}, {'slot': 100},
    {'binding': SaveBinding('library-run', 'b' * 64)},
    {'payload': SavePayload(b'data', 4, 'x' * 64)},
])
def test_mutated_state_commands_never_reach_native_operations(change):
    command = StateCommand(BINDING, 1, 'LOAD_STATE', 0, SavePayload.from_bytes(b'data'))
    core, port, saves = setup(replace(command, **change))
    saves.start(core)
    with pytest.raises(ValueError):
        saves.service(core)
    core.unserialize_state.assert_not_called()
    port.publish_save.assert_not_called()


def test_replay_and_uncertain_ack_are_terminal():
    command = StateCommand(BINDING, 1, 'SAVE_STATE', 2, None)
    core, port, saves = setup(command, command)
    saves.start(core)
    saves.service(core)
    with pytest.raises(ValueError):
        saves.service(core)
    core.serialize_state.assert_called_once()

    core, port, saves = setup(command)
    port.publish_save.side_effect = None
    port.publish_save.return_value = '0' * 64
    saves.start(core)
    with pytest.raises(RuntimeError, match='acknowledgment'):
        saves.service(core)
    with pytest.raises(RuntimeError):
        saves.finish(core)
    core.snapshot_sram.assert_not_called()


def test_failed_restore_or_receipt_handoff_blocks_the_save_session():
    core, port, saves = setup(sram=SavePayload.from_bytes(b'initial SRAM'))
    core.restore_sram.side_effect = RuntimeError('uncertain SRAM restoration')
    with pytest.raises(RuntimeError, match='uncertain SRAM restoration'):
        saves.start(core)
    port.publish_startup.assert_not_called()
    with pytest.raises(RuntimeError):
        saves.service(core)

    core, port, saves = setup()
    port.publish_startup.side_effect = None
    port.publish_startup.return_value = '0' * 64
    with pytest.raises(RuntimeError, match='receipt handoff'):
        saves.start(core)
    with pytest.raises(RuntimeError):
        saves.finish(core)


def test_absent_sram_is_explicit_and_unavailable_finalization_does_not_store_bytes():
    core, port, saves = setup()
    core.snapshot_sram.side_effect = NotImplementedError
    saves.start(core)
    saves.finish(core)
    port.publish_startup.assert_called_once_with(StartupSramReceipt(BINDING, 'ABSENT', None))
    result = port.publish_save.call_args.args[0]
    assert (result.operation, result.status, result.payload) == ('FINAL_SRAM', 'UNAVAILABLE', None)
    core.restore_sram.assert_not_called()


def test_non_owner_cannot_service_persistence():
    core, port, saves = setup()
    saves.start(core)
    errors = []

    def foreign_service():
        try:
            saves.service(core)
        except RuntimeError as error:
            errors.append(error)

    foreign = Thread(target=foreign_service)
    foreign.start()
    foreign.join(2)
    assert not foreign.is_alive()
    assert len(errors) == 1
    port.receive_state.assert_not_called()


@pytest.mark.parametrize('termination', ['clean', 'failed', 'no audio'])
def test_core_clock_owns_restore_and_publishes_sram_only_on_clean_play(termination):
    command = StateCommand(BINDING, 1, 'SAVE_STATE', 2, None)
    core, port, saves = setup(command, sram=SavePayload.from_bytes(b'initial'))
    order = []
    owner_ids = []

    def trace(label, result=None):
        def call(*_):
            order.append(label)
            owner_ids.append(get_ident())
            return result
        return call

    av = SimpleNamespace(
        timing=SimpleNamespace(fps=60.0, sample_rate=48000),
        geometry=SimpleNamespace(base_width=256, base_height=224),
    )
    core.prepare.side_effect = trace('prepare', av)
    core.restore_sram.side_effect = trace('restore')
    core.serialize_state.side_effect = trace('state', b'checkpoint')
    core.snapshot_sram.side_effect = trace('snapshot', b'sram')
    core.close.side_effect = trace('close', ())
    clock = CoreClock(lambda _:core, None, lambda:None, persistence=saves)
    clock.start_at = 1.0

    def acknowledge_startup(receipt):
        trace('startup receipt')()
        assert clock.ready is None
        return receipt.sha256

    port.publish_startup.side_effect = acknowledge_startup

    def play(*_):
        order.append('play')
        core.frames = 1
        if termination == 'no audio':
            return 'STOPPED'
        clock.audio_started_at = 2.0
        saves.service(core)
        clock.stop(retain_sram=termination == 'clean')
        return 'STOPPED'

    clock._play = play
    clock.start()
    clock._thread.join(2)
    assert not clock._thread.is_alive()
    assert clock.terminal.failures == ()
    assert order == {
        'clean': ['prepare', 'restore', 'startup receipt', 'play', 'state', 'snapshot', 'close'],
        'failed': ['prepare', 'restore', 'startup receipt', 'play', 'state', 'close'],
        'no audio': ['prepare', 'restore', 'startup receipt', 'play', 'close'],
    }[termination]
    assert len(set(owner_ids)) == 1 and owner_ids[0] != get_ident()
