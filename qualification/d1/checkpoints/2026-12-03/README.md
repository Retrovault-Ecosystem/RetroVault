# D1 reviewed source checkpoint

These source files capture the reviewed Libretro worker presentation, private
Pulse endpoint and shutdown-handshake changes as of December 3, 2026. They
are qualification inputs for the existing D1 build and are not application
entry points.

The shutdown handshake binds a confirmed STOP and clean worker terminal to
the relay receipt. Backend-to-worker replies refused during that shutdown are
accounted for separately. Early, foreign and worker-to-daemon failures remain
fatal.

Focused mocks and offline archive readback passed. Live verification of the
corrected shutdown still needs the inert rehearsal. The SDK and release gates
remain open.
