"""Offline regression for the Library observer in a verified assembly's check tree."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch


def check(observer):
    pid = 103
    binding = dict(control_group=observer.SLICE_GROUP, device=8, inode=80, mount_id=22)
    counters = dict(usage_usec=500, nr_periods=7, nr_throttled=1, throttled_usec=900)
    growth = dict(usage_usec=100, nr_periods=2, nr_throttled=1, throttled_usec=400)
    live = dict(control_group=binding['control_group'], device=8, inode=80, kernel_mount=True,
                limits_match=True, cpu_period=100000, sample_started_ns=100, sample_finished_ns=110,
                processes=(pid,), members=(('.', ()), (observer.WORKLOAD, (pid,))),
                tasks=3, populated=True, empty=False, cpu_stat=tuple(counters.items()))
    empty = dict(live, sample_started_ns=200, sample_finished_ns=210, processes=(), members=(('.', ()),),
                 populated=False, tasks=0, empty=True,
                 cpu_stat=tuple((k, v + growth[k]) for k, v in counters.items()))
    rows = {}

    def case(name, *, first=live, final=empty, failure=None, times=(1, 1, 1), deadline=3,
             reads=1, unavailable=None, delta=None, current=binding, replaced=False):
        def observe():
            if replaced:
                group.binding = dict(binding, mount_id=77)
            if failure is not None:
                raise failure
            return SimpleNamespace(**final)

        group = SimpleNamespace(binding=current, observe=Mock(side_effect=observe))
        with patch.object(observer, 'monotonic', side_effect=times):
            row = observer.failure_cpu_window(group, binding, SimpleNamespace(**first) if first else None,
                                              pid, deadline)
        assert group.observe.call_count == reads, name
        assert row['unavailable'] == (unavailable or {}) and row['delta'] == delta, (name, row)
        for key, data in [('last_live', first), ('after_failure', final)]:
            if key in row['unavailable']:
                assert row[key] is None, name
            else:
                assert row[key] == dict(started_ns=data['sample_started_ns'], finished_ns=data['sample_finished_ns'],
                                        cpu_stat=dict(data['cpu_stat'])), name
        rows[name] = row

    # A pre-stop sample can legitimately retain the original worker.
    active = dict(live, sample_started_ns=200, sample_finished_ns=210, cpu_stat=empty['cpu_stat'])
    case('same worker before stop', final=active, delta=growth)
    case('foreign worker before stop', final=dict(active, processes=(pid + 1,),
         members=(('.', ()), (observer.WORKLOAD, (pid + 1,)))), unavailable={'after_failure': 'ValueError'})
    case('replaced during read', final=active, replaced=True, unavailable={'after_failure': 'ValueError'})
    case('cutoff during read', final=active, times=(1, 1, 1.01), deadline=1.01,
         unavailable={'after_failure': 'TimeoutError'})
    case('pruned', delta=growth)
    case('empty leaf', final=dict(empty, members=(('.', ()), (observer.WORKLOAD, ()))), delta=growth)
    case('unchanged', final=dict(live, sample_started_ns=200, sample_finished_ns=210),
         delta=dict.fromkeys(counters, 0))
    case('no baseline', first=None, unavailable={'last_live': 'no verified live sample'})
    case('missing initial counter', first=dict(live, cpu_stat=live['cpu_stat'][:-1]),
         unavailable={'last_live': 'ValueError'})
    case('read error', failure=OSError('unavailable'), unavailable={'after_failure': 'OSError'})
    case('sample changed', failure=observer.CgroupSampleChanged('unstable'),
         unavailable={'after_failure': 'CgroupSampleChanged'})
    case('expired', deadline=1, reads=0, unavailable={'after_failure': 'TimeoutError'})
    case('late return', times=(1, 1, 1.25), unavailable={'after_failure': 'TimeoutError'})
    case('run cutoff', times=(1, 1, 1.1), deadline=1.1, unavailable={'after_failure': 'TimeoutError'})
    case('replaced mount', current=dict(binding, mount_id=77), reads=0, unavailable={'after_failure': 'ValueError'})
    for name, change in [
        ('other slice', dict(inode=81)), ('changed limits', dict(limits_match=False)),
        ('foreign process', dict(processes=(pid + 1,))), ('foreign leaf', dict(members=(('other', ()),))),
        ('missing final counter', dict(cpu_stat=empty['cpu_stat'][:-1])),
        ('negative counter', dict(cpu_stat=tuple(dict(counters, usage_usec=-1).items()))),
    ]:
        case(name, final=dict(empty, **change), unavailable={'after_failure': 'ValueError'})
    for name, change in [
        ('overlap', dict(sample_started_ns=109)),
        ('regression', dict(cpu_stat=tuple(dict(counters, nr_throttled=0).items()))),
    ]:
        case(name, final=dict(empty, **change), unavailable={'delta': 'overlap or counter regression'})
    return rows


if __name__ == '__main__':
    if not sys.flags.isolated or not __debug__:
        raise SystemExit('Use isolated Python with assertions')
    root = Path(sys.argv[1]) / 'snapshot'
    sys.path[:0] = [str(root / 'qualification/d1/managed-deployment'), str(root)]
    import managed_run
    print(json.dumps(check(managed_run), sort_keys=True))
