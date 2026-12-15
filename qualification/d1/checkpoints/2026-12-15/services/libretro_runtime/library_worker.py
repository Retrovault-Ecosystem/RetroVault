"""Private D1 worker adapter. Only an independently admitted plan can be run."""

from .worker_persistence import SaveBinding, WorkerSaveSession
from .worker_save_transport import SaveSocketTransport, WorkerSocketSavePort


def run_admitted_worker(channel, save_socket, plan, template, *, expected_plan_sha256,
                        startup_deadline_ns, observations=None):
    """The protected entry owns both connected sockets for the full run.

    The manager authenticates both peers against one pidfd. The worker sees the
    root listener outside its private PID namespace. Never resolve a save path
    in this process or derive a save owner from a filename.
    """
    from .library_admission import CartridgeTemplate
    from .worker import run_profiled_worker

    if type(template) is not CartridgeTemplate:
        raise TypeError('A frozen Library cartridge is required')
    template.verify_plan(plan)
    if plan.sha256 != expected_plan_sha256:
        raise ValueError('Private Library approval differs')
    binding = SaveBinding(plan.request.run_id, expected_plan_sha256)
    transport = SaveSocketTransport(save_socket, binding, (0, 0, 0), role='worker')
    session = WorkerSaveSession(binding, WorkerSocketSavePort(transport))
    return run_profiled_worker(channel, plan, expected_plan_sha256=expected_plan_sha256,
                               persistence=session, startup_deadline_ns=startup_deadline_ns,
                               observations=observations)
