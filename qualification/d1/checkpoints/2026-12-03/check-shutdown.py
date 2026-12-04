def check_shutdown(closed, exchange, run_id):
    """Reconcile role-specific relay bytes against validated wire evidence."""
    require(closed.keys() == {'status', 'reason', 'worker', 'frontend', 'backend', 'accepted_connections',
                              'received_bytes', 'worker_bytes', 'backend_bytes', 'configure_handoff', 'failure',
                              'cleanup_failures', 'shutdown'}, 'Unexpected closed-relay fields')
    shutdown = closed['shutdown']
    require(type(shutdown) is dict and shutdown.keys() == {
        'stop_sequence', 'terminal_sequence', 'backend_epipe_connections', 'backend_discarded_bytes',
        'worker_pending_bytes', 'backend_pending_bytes',
    }, 'Unexpected relay shutdown receipt fields')
    rows = exchange['transcript']
    steps = [(i, row) for i, row in enumerate(rows) if row['message']['type'] in ('STOP', 'TERMINAL')]
    require(len(steps) == 2, 'Relay shutdown requires one STOP and one terminal record')
    (_, stop), (terminal_index, terminal) = steps
    sent, observed = stop['message'], terminal['message']
    require(stop['direction'] == 'parent' and stop.get('delivery', 'confirmed') == 'confirmed'
            and sent['type'] == 'STOP' and sent['payload'] == {}
            and terminal_index == len(rows) - 1 and terminal['direction'] == 'worker' and observed['type'] == 'TERMINAL'
            and sent['run_id'] == observed['run_id'] == run_id
            and observed['payload'] == exchange['terminal'] and observed['payload']['primary'] == 'STOPPED'
            and observed['payload']['cleanup'] == [], 'Relay shutdown is not bound to confirmed STOP and clean terminal')
    for key, message in (('stop_sequence', sent), ('terminal_sequence', observed)):
        require(type(shutdown[key]) is int and shutdown[key] == message['sequence'] > 0,
                'Relay shutdown sequence differs from the retained transcript')
    accepted = closed['accepted_connections']
    routes = shutdown['backend_epipe_connections']
    discarded = shutdown['backend_discarded_bytes']
    byte_cap = 16 * 1024 * 1024
    require(type(accepted) is int and 1 <= accepted <= 8 and type(routes) is list and len(routes) <= accepted
            and all(type(route) is int and 1 <= route <= accepted for route in routes)
            and routes == sorted(set(routes)) and type(discarded) is int
            and len(routes) <= discarded <= min(len(routes) * 64 * 1024, byte_cap),
            'Discarded backend bytes do not identify bounded EPIPE routes')
    require(all(type(shutdown[key]) is int and shutdown[key] == 0
                for key in ('worker_pending_bytes', 'backend_pending_bytes'))
            and all(type(closed[key]) is int and 0 < closed[key] <= byte_cap
                    for key in ('received_bytes', 'worker_bytes', 'backend_bytes'))
            and closed['received_bytes'] == closed['worker_bytes'] + closed['backend_bytes'] + discarded,
            'Relay shutdown has pending or unaccounted traffic')
