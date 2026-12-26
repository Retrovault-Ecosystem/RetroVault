"""Durable Linux storage for bytes from one direct Libretro edition.

The host caller supplies verified launch identities and an existing private
root outside the core's write authority. The store assumes a local filesystem
with atomic rename, fsync and advisory locking. Each operation is independent
of the core and of the RetroArch and standalone save routes.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import struct

from services import file_guard as guard
from .save_limits import MAX_SRAM_BYTES, MAX_STATE_BYTES, MAX_STATE_SLOT
from .core_selection import DirectCoreCandidate
from .launch_boundary import LaunchPlan, digest, hex_digest
from .profiled_request import ProfiledWorkerPlan


_MAGIC = b'RVD1SAV1'
_HEADER = struct.Struct('!8s32sQ32s')
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

# Only exact, reviewed desktop successors can read earlier slots. Neither the
# playtime nor the console expansions changed Nintendo save formats. Edition,
# platform, core, options and content must still match at every step. Writes
# always target the actual admitted runtime.
_DESKTOP_SAVE_PREDECESSORS = {
    ('9b78843d41ec4f84629a0e27e988357f30747ca4a1303bb4d970403d789ac1ce',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '197e7ebe2f1cbea1ae37404746ca6852ae22b617474e975b2dee313225efdbd6',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('197e7ebe2f1cbea1ae37404746ca6852ae22b617474e975b2dee313225efdbd6',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '9b67b5c93cccacb53ba6109b30ce0c3a27275efd760105d0d3753059dd0aa388',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('9b67b5c93cccacb53ba6109b30ce0c3a27275efd760105d0d3753059dd0aa388',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '184dad9f7c267df4c6dcf889631643a8ef8fdd6e7404110450e0abb29ab3461c',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('184dad9f7c267df4c6dcf889631643a8ef8fdd6e7404110450e0abb29ab3461c',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '2aa964bc3705eeb565ea24980f5cb6f4bbaabea1a6830bee2944cdf717143a85',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('2aa964bc3705eeb565ea24980f5cb6f4bbaabea1a6830bee2944cdf717143a85',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'acb2b2020aaed9c1048f50a8f90752be5efbfded10d08adaa0adfe417e72197e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('acb2b2020aaed9c1048f50a8f90752be5efbfded10d08adaa0adfe417e72197e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '01593c8e0126f32cbd84edc9db9775ab0ec67489cec2d67d9193f5e349b49b1f',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('01593c8e0126f32cbd84edc9db9775ab0ec67489cec2d67d9193f5e349b49b1f',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '24653777d7a0793a44f32a7a984fe73d611e96c868df826b88b2f55ed99fc161',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('24653777d7a0793a44f32a7a984fe73d611e96c868df826b88b2f55ed99fc161',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '499ebf6c5bda2f765f111ada2bcb108f83276c89328b874d8157ceb45d019f5d',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('499ebf6c5bda2f765f111ada2bcb108f83276c89328b874d8157ceb45d019f5d',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '68efb3be5ad52988816210f1b67628ffd891c93e546fbc860b88138e99a79ac7',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('68efb3be5ad52988816210f1b67628ffd891c93e546fbc860b88138e99a79ac7',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'ca0012200ac9a690a96d1e74d35167f3dc0e2fb3629d131d887c841ba6cdbfcf',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('ca0012200ac9a690a96d1e74d35167f3dc0e2fb3629d131d887c841ba6cdbfcf',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '8fbbd54554889c57d05211fd8027b08971b616abfd5524f5e4990082f08a6278',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('8fbbd54554889c57d05211fd8027b08971b616abfd5524f5e4990082f08a6278',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'fe530acfa4daf6715144503331db8b1a023cb9d34648fb84ddd80fc3b5c9475b',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('fe530acfa4daf6715144503331db8b1a023cb9d34648fb84ddd80fc3b5c9475b',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '132bc454d738df771f46e825491f870e7c0e4617cf3b5a50099643193f5f212e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('132bc454d738df771f46e825491f870e7c0e4617cf3b5a50099643193f5f212e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '5aeb5dc0322324e54ba1d5ce1d8fac0f944c38dab97e5ed36f64240e6d4488a6',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('5aeb5dc0322324e54ba1d5ce1d8fac0f944c38dab97e5ed36f64240e6d4488a6',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'cb82d7936c5f59be1d15da39df18c5cb6184bf7d49fcc2c454534bab12c4f05e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('cb82d7936c5f59be1d15da39df18c5cb6184bf7d49fcc2c454534bab12c4f05e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '37492f0d2f4d4e17af21769e39c7ebd5a340fe5268f0e3e3f1b41dbb31736af7',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('37492f0d2f4d4e17af21769e39c7ebd5a340fe5268f0e3e3f1b41dbb31736af7',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '84ebd66a2a0e2439221c9828318b417f47ba014b8c71f36177df426a4a3c2350',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('84ebd66a2a0e2439221c9828318b417f47ba014b8c71f36177df426a4a3c2350',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '7103206d8ef0f9d84c3bdeedd14471f3532c2c5d54eb03f4d59f74d452486b93',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('7103206d8ef0f9d84c3bdeedd14471f3532c2c5d54eb03f4d59f74d452486b93',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'a5192150ea166eb945abe5d53f754a056b697c3ef4706784755e5b470128d48b',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('a5192150ea166eb945abe5d53f754a056b697c3ef4706784755e5b470128d48b',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'd472b1248a196c349e12ecbc8aa21b04adcee1174aab5e73aac05e33bd0398c3',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('d472b1248a196c349e12ecbc8aa21b04adcee1174aab5e73aac05e33bd0398c3',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '08e1b6b4043affc7ad0995739677409ab5a213375b3c6d298022bff0cf9c9529',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('08e1b6b4043affc7ad0995739677409ab5a213375b3c6d298022bff0cf9c9529',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '2dcc6c28d08cfe94bffb17fe45b2d5b712701bb9d12e291a48100fe9c4fc4019',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('2dcc6c28d08cfe94bffb17fe45b2d5b712701bb9d12e291a48100fe9c4fc4019',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '03a63af90e564a693d6dcdf1d2b886ca8c52a6d1422199efcbcab79330efb176',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('03a63af90e564a693d6dcdf1d2b886ca8c52a6d1422199efcbcab79330efb176',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '937b6c11cfaa731cb82b4ed504011b75cbc6386c6f9ea31ae2f26d714db090fb',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('937b6c11cfaa731cb82b4ed504011b75cbc6386c6f9ea31ae2f26d714db090fb',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '36cb73d681ca09d92784c760544c214e78d13867b0304cbf4394e65afdb8eb3c',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('36cb73d681ca09d92784c760544c214e78d13867b0304cbf4394e65afdb8eb3c',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '2b3d8d12002df6ed12a165d7e6fb301a0bc375063bf5807f3ba7aa0d0081de00',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('2b3d8d12002df6ed12a165d7e6fb301a0bc375063bf5807f3ba7aa0d0081de00',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '47017d71ab16e42350db72eff1dadb22e9263b0e334b4dd0988de4659606db74',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('47017d71ab16e42350db72eff1dadb22e9263b0e334b4dd0988de4659606db74',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'f18fe53ea17db664e76df1fd4406922066dea67a3da782a330139bb9f053a980',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('f18fe53ea17db664e76df1fd4406922066dea67a3da782a330139bb9f053a980',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '3f23ec650f559755dbe8b4dc87eeebd4c940e93ccec79fc1123e583e3c2b1a54',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('3f23ec650f559755dbe8b4dc87eeebd4c940e93ccec79fc1123e583e3c2b1a54',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '8d792266241caf7c84efd56316495c8e1e84e71d3271a1438b2939ea8bdc464b',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('8d792266241caf7c84efd56316495c8e1e84e71d3271a1438b2939ea8bdc464b',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'e3dd33f4487ed7af0eb0b5d06689d31cd25c4f6dd9427e75107edeecdc4485c1',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('e3dd33f4487ed7af0eb0b5d06689d31cd25c4f6dd9427e75107edeecdc4485c1',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '715f9b991bab944dcc5e33088729f4046acec2dc4f91d73830d698354a254adb',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('715f9b991bab944dcc5e33088729f4046acec2dc4f91d73830d698354a254adb',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'e38c4c38f9ba2fc8ebcdbbbd1ce091e6444521efd7fb2f5097599be4ed69934e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('e38c4c38f9ba2fc8ebcdbbbd1ce091e6444521efd7fb2f5097599be4ed69934e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'd03b85053f513597e29381c5eb0f01e8d8c2c688c47d5ae6d0fe60ade83f9c82',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('d03b85053f513597e29381c5eb0f01e8d8c2c688c47d5ae6d0fe60ade83f9c82',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '30893f2082ffae532598964e7a9a911f71ce525b5e1f8fa93d5e58511b648d2a',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('30893f2082ffae532598964e7a9a911f71ce525b5e1f8fa93d5e58511b648d2a',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'bb9e33d5ab389364f60f5a7a86551f66b552aae8d2d117553b912207268ad485',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('bb9e33d5ab389364f60f5a7a86551f66b552aae8d2d117553b912207268ad485',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'f561f0e80072c7a60aa1243995aebf1e7c7bee1eb6727edae5b3531b47a72041',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('f561f0e80072c7a60aa1243995aebf1e7c7bee1eb6727edae5b3531b47a72041',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '287435adf74b9f595565cb3ce4c4769701db48a251d4c2299faf982e2557fb86',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('287435adf74b9f595565cb3ce4c4769701db48a251d4c2299faf982e2557fb86',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '971e70b96f4e7dd519f19ce31ef5ba508079e30359a246a993c8a2fab5298f3e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('971e70b96f4e7dd519f19ce31ef5ba508079e30359a246a993c8a2fab5298f3e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '223e20f88d98cb380d794f6f3720d00c8fb1451cfe455f9c77f0c03094d77fe6',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('223e20f88d98cb380d794f6f3720d00c8fb1451cfe455f9c77f0c03094d77fe6',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '8d5700f48a49a9785a14fe538d0416c1026cbc45903370d020d54fb39ebf1f70',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('8d5700f48a49a9785a14fe538d0416c1026cbc45903370d020d54fb39ebf1f70',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'c6936cd82a58ef67985e2d972700884f1e5b33fbdf083cea5d30c23df9076c9f',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('c6936cd82a58ef67985e2d972700884f1e5b33fbdf083cea5d30c23df9076c9f',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'dcfe2f1f7c6f45f15aec6b44dbe98e7189fd1e1e69658d01b46586e844e7ddd5',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('dcfe2f1f7c6f45f15aec6b44dbe98e7189fd1e1e69658d01b46586e844e7ddd5',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'fa1242c2ee53dc9663a37013c39564af40f58b66c8be7f605b9ae641b1a0c7b0',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('fa1242c2ee53dc9663a37013c39564af40f58b66c8be7f605b9ae641b1a0c7b0',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '2c24af17a1d30f9221e266d5020b2b4126382a9a5365ed5b6ab274099cf8ce04',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('2c24af17a1d30f9221e266d5020b2b4126382a9a5365ed5b6ab274099cf8ce04',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'f685b0b31ee9e736951f60791e239318688a954320fd6f34218b71c24a324d79',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('f685b0b31ee9e736951f60791e239318688a954320fd6f34218b71c24a324d79',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '309f15b5fd7f3174ccb61ea67d72bafc22d91b1b1fa251504870ff3fa7d62d47',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('309f15b5fd7f3174ccb61ea67d72bafc22d91b1b1fa251504870ff3fa7d62d47',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '75ec1de58135d5c8bd7f62045d3f61524b405b21e547ff93a00c355cc20881b3',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('75ec1de58135d5c8bd7f62045d3f61524b405b21e547ff93a00c355cc20881b3',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '5e447fb2981edd57f2297245a667dd7d79f45827dd04abebfb8e3616878c1a66',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('5e447fb2981edd57f2297245a667dd7d79f45827dd04abebfb8e3616878c1a66',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'ced44555b7c179de6b4ed0ba53eca967d743bc7fcaef7b5ec8f39d05cbcf71da',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('ced44555b7c179de6b4ed0ba53eca967d743bc7fcaef7b5ec8f39d05cbcf71da',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'b312d03091ecb731103530a2f7d0035753b01c74b5be0efa7ee5a301b2623ce5',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('b312d03091ecb731103530a2f7d0035753b01c74b5be0efa7ee5a301b2623ce5',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '0c3e36471ff426d11faea2a00f0332b1e24c8e4df0b942698f08a6998a57cf1a',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('0c3e36471ff426d11faea2a00f0332b1e24c8e4df0b942698f08a6998a57cf1a',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '999900074766324b5d214aa61e1ebaf2f4d7988128ac5d9bac96a96988a2e5b4',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('999900074766324b5d214aa61e1ebaf2f4d7988128ac5d9bac96a96988a2e5b4',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '5c31bd5941b727b2adc50abf4b5fa7abf941db6dd25209a073140725695f385a',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('5c31bd5941b727b2adc50abf4b5fa7abf941db6dd25209a073140725695f385a',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '5908f0bf732c9af4ec3a4d9748fb95026c97cf2a583288d136dfc6933fad296c',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('5908f0bf732c9af4ec3a4d9748fb95026c97cf2a583288d136dfc6933fad296c',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '0d43b30aefb16b3c55402cd8a11ededc5026f49389691deb78949d53204d007f',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('0d43b30aefb16b3c55402cd8a11ededc5026f49389691deb78949d53204d007f',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'a17543b6881e466283ad73b9f95640d367de122a33ba2979fb380146d4a29c3e',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('a17543b6881e466283ad73b9f95640d367de122a33ba2979fb380146d4a29c3e',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        'e5b07f10ac2a68d8cf9bafb8a1de2837031716bc24c2c4437d16fb7d14d7c2e6',
        '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe',
    ),
    ('e5b07f10ac2a68d8cf9bafb8a1de2837031716bc24c2c4437d16fb7d14d7c2e6',
     '4e5957970919c10d07673c469b1a99949fefbcf63796a25c9f2cb41ddd425cbe'): (
        '4005bbe6449b24ed16e5e214ec0b97e7c834db420c1b1170944fae972a247360',
        '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46',
    ),
    ('4005bbe6449b24ed16e5e214ec0b97e7c834db420c1b1170944fae972a247360',
     '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46'): (
        '3f9f6e706b5aab98b118641828a58d787a66106d2a8d7a91a7df86b42eb26973',
        '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46',
    ),
    ('3f9f6e706b5aab98b118641828a58d787a66106d2a8d7a91a7df86b42eb26973',
     '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46'): (
        '41159ab4864beb52800509b2960d9f21a5b704fa5c1f259470bf7b5aa2af3c39',
        '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46',
    ),
    ('41159ab4864beb52800509b2960d9f21a5b704fa5c1f259470bf7b5aa2af3c39',
     '67d4e0fd513317ad337b91f6268fc423bf146fe204194d5ef4d99e83d7a04c46'): (
        '71216efe75248acde231a1d1821c260d06826e01f068ee301ee610d58ce73a21',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('71216efe75248acde231a1d1821c260d06826e01f068ee301ee610d58ce73a21',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '5521d11b1e932c6616a97b9190f8437b4f0ed57067a29a7fa9dda5c7e06cdf7d',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('5521d11b1e932c6616a97b9190f8437b4f0ed57067a29a7fa9dda5c7e06cdf7d',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '3dbf143dfb1a7765425c296ee64c6c0488041cc646702ad9e8d9da2884aa34a3',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('3dbf143dfb1a7765425c296ee64c6c0488041cc646702ad9e8d9da2884aa34a3',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '17589b06461b573096247a4f2309014e9482abf9f884d9c92c7fb80d59396d8c',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('17589b06461b573096247a4f2309014e9482abf9f884d9c92c7fb80d59396d8c',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '20fb88039ff8ed60a1e4a09c5e9c889db5ea5294845b69130c4dc2cf6ef5b0b3',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('20fb88039ff8ed60a1e4a09c5e9c889db5ea5294845b69130c4dc2cf6ef5b0b3',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'd870fb486c06ec6ac08661e861358904dc2740b81547cd85a026960bc58bb6fa',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('d870fb486c06ec6ac08661e861358904dc2740b81547cd85a026960bc58bb6fa',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'b7ed5a94ee96ade360d60c95840e001c5f8f8ec56c2226747d867c67c768e463',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('b7ed5a94ee96ade360d60c95840e001c5f8f8ec56c2226747d867c67c768e463',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '8c5b3b8810b7585a13cea4455c443b941a5ba815a0e67bd9d956a6e76166cccf',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('8c5b3b8810b7585a13cea4455c443b941a5ba815a0e67bd9d956a6e76166cccf',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '1a93fe5f433ce85f4eb40fed9afb1c8d57b8e52ed6639598d8fe0871b1fe13aa',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('1a93fe5f433ce85f4eb40fed9afb1c8d57b8e52ed6639598d8fe0871b1fe13aa',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '676209cb22f90a825672d43f13d86afe384d5d2ea3a705b6120863859d534f3b',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('676209cb22f90a825672d43f13d86afe384d5d2ea3a705b6120863859d534f3b',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '564719dd2aa667147026d57cd5a3aec9936cf266dc6fe1b62081e013553af24d',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('564719dd2aa667147026d57cd5a3aec9936cf266dc6fe1b62081e013553af24d',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'cc5ca288f7b8e2225a95f8ff0e0f61fa6102488ce149ee636a61ac9970c979af',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('cc5ca288f7b8e2225a95f8ff0e0f61fa6102488ce149ee636a61ac9970c979af',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'fa2b43754002de2c3bf7965f0913b2a4c87cb4cf3d2315288eb0e59861336f9a',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('fa2b43754002de2c3bf7965f0913b2a4c87cb4cf3d2315288eb0e59861336f9a',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '771ba8764618f978f234f14252472a5dca6e229eb49c9af08d629c6b0b3ab12f',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('771ba8764618f978f234f14252472a5dca6e229eb49c9af08d629c6b0b3ab12f',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'e93e1d16cd17c3ca8f1372816a37e8696e969af3846b185230e44e136e1357ee',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('e93e1d16cd17c3ca8f1372816a37e8696e969af3846b185230e44e136e1357ee',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '5240995264b2839aa0758ea0d16d1ebb58f77ed1d51d508840d2df0054059860',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('5240995264b2839aa0758ea0d16d1ebb58f77ed1d51d508840d2df0054059860',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'd31b86ee09c476e118e2b961236e1cfe89ed7cc782c359a54b1b7453b70fecdf',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('d31b86ee09c476e118e2b961236e1cfe89ed7cc782c359a54b1b7453b70fecdf',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'ccd05b5871fe5143c69f01af8af42f39d13d65d37b908de586ae136e771ba52a',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('ccd05b5871fe5143c69f01af8af42f39d13d65d37b908de586ae136e771ba52a',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '418714a238aaf2be012060165d3135c51275531211df29ecdc4fb35da97ab777',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('418714a238aaf2be012060165d3135c51275531211df29ecdc4fb35da97ab777',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '091b4da66b1513f6f17067714b5aa7fa8e9b491996459c3a1234d2c162410a9b',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('091b4da66b1513f6f17067714b5aa7fa8e9b491996459c3a1234d2c162410a9b',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'b863c7b6fdcdc74dcee3eaf5bd4a4b216c547fcb000ae62672e33fd30c884512',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('b863c7b6fdcdc74dcee3eaf5bd4a4b216c547fcb000ae62672e33fd30c884512',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '83930f024ad78046c1e71e9f79879ffc7370580214ac254969105342f58b5ce6',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('83930f024ad78046c1e71e9f79879ffc7370580214ac254969105342f58b5ce6',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'cdd0417bf118695e84c1d81e0b988f190aac2602b9a525e847b4cf9f332f201c',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('cdd0417bf118695e84c1d81e0b988f190aac2602b9a525e847b4cf9f332f201c',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'd7edbafc2fd5343da333aa14ecd4efeebf389e477c55f61f4bed75c684f57fb0',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('d7edbafc2fd5343da333aa14ecd4efeebf389e477c55f61f4bed75c684f57fb0',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '2118e2c0d3cc6805a6789bfaf47a9cc56410149f30dba3e573842a58d8181fed',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('2118e2c0d3cc6805a6789bfaf47a9cc56410149f30dba3e573842a58d8181fed',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '874bbcf6c6038c86d2932d6fc10b287af911088f171d8159b97b4085892e7d97',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('874bbcf6c6038c86d2932d6fc10b287af911088f171d8159b97b4085892e7d97',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'cc5206aabc9aaf2eb7ed01fec2324dcf606a3e7fbb59415118752787f4dc2fe2',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('cc5206aabc9aaf2eb7ed01fec2324dcf606a3e7fbb59415118752787f4dc2fe2',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '848e0cbc7d615c428f371c48b255942dbca29a6c6bee4e85da5079b2281df5e2',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('848e0cbc7d615c428f371c48b255942dbca29a6c6bee4e85da5079b2281df5e2',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '960d2b2da5d136c1ae14d0db32116f600be7a441ef32f55f0a71dfd06617cd19',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('960d2b2da5d136c1ae14d0db32116f600be7a441ef32f55f0a71dfd06617cd19',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '2c11a911a6a672ec7437178317134a6fe9f3c45a5dd8f106109be04f13e14a81',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('2c11a911a6a672ec7437178317134a6fe9f3c45a5dd8f106109be04f13e14a81',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        'df2e1a79c0ae5f94a09b53284503435eaad224c0352bd85ef97a5726561b6fec',
        '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b',
    ),
    ('df2e1a79c0ae5f94a09b53284503435eaad224c0352bd85ef97a5726561b6fec',
     '3eb0c09d22eaeb0ad6c78c0788676dbddaa63df3bcfe4aa074cb7e6ff238f05b'): (
        '6f1389703cc399d8b3f279ce1e00e40c05319306bf876cd2e1bcc755cbbbf325',
        '1d194d542b20411c5366be38f1a8c374d59c665da7b0c5d96cec1e0c92172f96',
    ),
    ('6f1389703cc399d8b3f279ce1e00e40c05319306bf876cd2e1bcc755cbbbf325',
     '1d194d542b20411c5366be38f1a8c374d59c665da7b0c5d96cec1e0c92172f96'): (
        '12505eeaf551e1369ec0e53a5ac65d6624f0ce00e598ee73041b7ca041627b5d',
        'fdce145960c9f9bf95731ec4898ea8b6f3e91613a120299b27d996e28bdf1048',
    ),
}


class SaveIntegrityError(ValueError):
    """An existing direct save failed its format, binding or integrity check."""


class SavePublicationUncertain(OSError):
    """The complete replacement is visible, with durability unconfirmed."""

    published = True


@dataclass(frozen=True, slots=True)
class DirectSaveBinding:
    edition_id: str
    content_sha256: str
    core_sha256: str
    runtime_sha256: str

    def __post_init__(self) -> None:
        if (type(self.edition_id) is not str or not self.edition_id.strip()
                or len(self.edition_id) > 256 or '\0' in self.edition_id):
            raise ValueError('A registered edition identity is required.')
        if not all(hex_digest(value) for value in
                   (self.content_sha256, self.core_sha256, self.runtime_sha256)):
            raise ValueError('Expected exact content, core and runtime SHA-256 bindings.')

    @classmethod
    def from_plan(cls, edition_id: str, plan: LaunchPlan) -> 'DirectSaveBinding':
        """The selected edition comes from the same trusted handoff as the plan."""
        if type(plan) is not LaunchPlan:
            raise TypeError('Expected an exact Libretro launch plan.')
        plan.validate()
        runtime = digest({
            'domain': 'retrovault-direct-save-runtime-v1',
            'runtime_tree_sha256': plan.runtime_tree_sha256,
            'worker_source_sha256': plan.worker_source_sha256,
        })
        return cls(edition_id, plan.library_content_sha256, plan.request.core_sha256, runtime)

    @classmethod
    def from_profiled_plan(
        cls, candidate: DirectCoreCandidate, plan: ProfiledWorkerPlan, *, expected_plan_sha256: str,
    ) -> 'DirectSaveBinding':
        """Derive a cross-run save key from a separately pinned, selected plan."""
        if type(candidate) is not DirectCoreCandidate or type(plan) is not ProfiledWorkerPlan:
            raise TypeError('Expected an exact selected candidate and profiled worker plan.')
        if not hex_digest(expected_plan_sha256) or plan.sha256 != expected_plan_sha256:
            raise ValueError('Profiled save plan differs from the independently approved digest.')
        if plan.candidate_sha256 != candidate.sha256:
            raise ValueError('Profiled save plan does not bind the selected candidate.')
        candidate.verify_profiled_request(plan.request)
        return cls._profiled_key(candidate, plan, plan.runtime_tree_sha256, plan.worker_source_sha256)

    @classmethod
    def _profiled_key(cls, candidate, plan, tree, worker):
        request = plan.request
        runtime = digest({
            'domain': 'retrovault-direct-save-runtime-v2',
            'runtime_tree_sha256': tree,
            'worker_source_sha256': worker,
            'header_sha256': plan.header_sha256,
            'platform_id': request.platform_id,
            'archive_member': candidate.content.archive_member,
            'build_manifest_sha256': request.approved_build.manifest_sha256,
            'library_version': request.expected_library_version,
            'effective_options': dict(request.expected_options),
        })
        return cls(candidate.local_file_id, candidate.content.sha256, candidate.core.sha256, runtime)


def _entry(binding: DirectSaveBinding, kind: str, slot: int | None) -> tuple[str, str, bytes, int]:
    if type(binding) is not DirectSaveBinding:
        raise TypeError('Expected a DirectSaveBinding.')
    if type(kind) is not str:
        raise ValueError('Expected save kind sram or state.')
    if kind == 'sram' and slot is None:
        name, cap = 'sram.bin', MAX_SRAM_BYTES
    elif kind == 'state' and type(slot) is int and 0 <= slot <= MAX_STATE_SLOT:
        name, cap = f'state-{slot}.bin', MAX_STATE_BYTES
    else:
        raise ValueError('Use SRAM without a slot, or a state with slot 0 through 99.')
    edition = digest({'domain': 'retrovault-direct-save-edition-v1', **asdict(binding)})
    entry = digest({'domain': 'retrovault-direct-save-entry-v1', 'edition': edition, 'name': name})
    return edition, name, bytes.fromhex(entry), cap


@contextmanager
def _root_directory(root: Path):
    directory = os.open('/', _DIRECTORY | os.O_PATH)
    uid = os.geteuid()
    try:
        for index, part in enumerate(root.parts[1:], start=1):
            ancestor = os.fstat(directory)
            sticky_root = ancestor.st_uid == 0 and ancestor.st_mode & stat.S_ISVTX
            if ancestor.st_uid not in (0, uid) or (ancestor.st_mode & 0o022 and not sticky_root):
                raise PermissionError('Save root has an untrusted ancestor.')
            flags = os.O_RDONLY if index == len(root.parts) - 1 else os.O_PATH
            child = os.open(part, _DIRECTORY | flags, dir_fd=directory)
            os.close(directory)
            directory = child
        _require_private(os.fstat(directory), uid)
        location = guard.Directory(directory, root)
        location.check()
        yield directory
        location.check()
    finally:
        os.close(directory)


def _require_private(info: os.stat_result, uid: int) -> None:
    if info.st_uid != uid or info.st_mode & 0o077:
        raise PermissionError('Direct save storage must be private and owned by the host caller.')


@contextmanager
def _edition_directory(root: int, edition: str, *, writing: bool):
    if not edition or edition in ('.', '..') or '/' in edition:
        raise ValueError('Expected one edition directory name.')
    if writing:
        try:
            os.mkdir(edition, 0o700, dir_fd=root)
        except FileExistsError:
            pass
    try:
        directory = os.open(edition, _DIRECTORY | os.O_RDONLY, dir_fd=root)
    except FileNotFoundError:
        if writing:
            raise
        yield None
        guard.require(edition, None, guard.info_at(root, edition))
        return
    try:
        _require_private(os.fstat(directory), os.geteuid())
        fcntl.flock(directory, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        expected = guard.inode(os.fstat(directory))
        yield directory
        current = guard.info_at(root, edition)
        if current is None or guard.inode(current) != expected:
            raise SaveIntegrityError('Save directory changed during the operation.')
    finally:
        os.close(directory)


def _read_record(directory: int, name: str, entry: bytes, cap: int) -> bytes | None:
    try:
        listed = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(listed.st_mode) or listed.st_nlink != 1:
        raise SaveIntegrityError('Direct save must be a single-link regular file.')
    _require_private(listed, os.geteuid())
    if not _HEADER.size < listed.st_size <= _HEADER.size + cap:
        raise SaveIntegrityError('Direct save size is outside the supported bound.')

    with guard.regular(directory, name, expected=listed) as (saved, _):
        header = saved.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise SaveIntegrityError('Direct save header is truncated.')
        magic, stored_entry, size, checksum = _HEADER.unpack(header)
        if magic != _MAGIC or stored_entry != entry or size != listed.st_size - _HEADER.size:
            raise SaveIntegrityError('Direct save format, length or identity does not match.')
        payload = saved.read(size)
        if len(payload) != size or saved.read(1) or hashlib.sha256(payload).digest() != checksum:
            raise SaveIntegrityError('Direct save contents or backing identity changed.')
        return payload


@dataclass(frozen=True)
class _Version:
    root: tuple
    edition: tuple | None
    record: tuple | None
    predecessors: tuple[tuple[str, '_Version'], ...] = ()

    def check(self, root, directory, current):
        # Another slot from the same session can create a previously absent
        # directory. It must still be private and this entry must remain absent.
        if (self.root != guard.inode(os.fstat(root))
                or self.edition is not None and (directory is None or self.edition != guard.inode(os.fstat(directory)))
                or self.record != guard.identity(current)):
            raise SaveIntegrityError('The save changed in another session. The newer copy was preserved.')

    def check_predecessor(self, root, name):
        # A first write to this runtime must not conceal newer progress that
        # appeared in the compatible predecessor after the game opened.
        for previous, observed in self.predecessors:
            with _edition_directory(root, previous, writing=False) as directory:
                observed.check(root, directory, None if directory is None else guard.info_at(directory, name))


class DirectSaveStore:
    """Store one SRAM image and numbered states for each exact compatibility identity.

    An unused entry returns None. Other read failures must reach the caller.
    Replacement checks the existing entry and flushes a private temporary file
    before atomic publication. A post-publication sync error is reported as
    SavePublicationUncertain, so callers can inspect before attempting a retry.
    """

    def __init__(self, root: Path):
        self._root = Path(root)
        if self._root.anchor != '/' or len(self._root.parts) < 2 or '..' in self._root.parts:
            raise ValueError('Expected an absolute private direct-save directory.')

    def snapshot(self, binding, kind, *, slot=None):
        edition, name, entry, cap = _entry(binding, kind, slot)
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=False) as directory,
        ):
            origin = guard.inode(os.fstat(root))
            if directory is None:
                return None, _Version(origin, None, None)
            current = guard.info_at(directory, name)
            data = _read_record(directory, name, entry, cap)
            guard.require(name, current, guard.info_at(directory, name))
            return data, _Version(origin, guard.inode(os.fstat(directory)), guard.identity(current))

    def load(self, binding: DirectSaveBinding, kind: str, *, slot: int | None = None) -> bytes | None:
        return self.snapshot(binding, kind, slot=slot)[0]

    def store(self, binding: DirectSaveBinding, kind: str, payload: bytes, *, slot: int | None = None,
              expected: _Version | None = None) -> _Version:
        edition, name, entry, cap = _entry(binding, kind, slot)
        if type(payload) is not bytes or not 0 < len(payload) <= cap:
            raise ValueError('Expected nonempty immutable save bytes within the size bound.')
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=True) as directory,
        ):
            folder = guard.Directory(directory, self._root / edition)
            current = folder.info(name)
            if expected is not None:
                expected.check(root, directory, current)
            _read_record(directory, name, entry, cap)
            header = _HEADER.pack(_MAGIC, entry, len(payload), hashlib.sha256(payload).digest())
            digest = hashlib.sha256(header)
            digest.update(payload)
            try:
                check = None if expected is None else lambda: expected.check_predecessor(root, name)
                with folder.writer(name, expected=current, mode=0o600, check=check,
                                   digest=digest.digest(), prefix='.save-') as pending:
                    output = pending.stream
                    if output.write(header) != len(header) or output.write(payload) != len(payload):
                        raise OSError('Direct save temporary write was incomplete.')
            except guard.PublicationUncertain as error:
                raise SavePublicationUncertain(error.errno, str(error), name) from error
            published = pending.published
            try:
                os.fsync(root)
                folder.check()
                folder.verify(name, published)
            except (OSError, ValueError) as error:
                raise SavePublicationUncertain(
                    getattr(error, 'errno', None), 'Direct save is visible with durability unconfirmed.', name,
                ) from error
            return _Version(guard.inode(os.fstat(root)), folder.original, guard.identity(published))


class DirectSaveSession:
    """Host-side save I/O for one admitted profiled run.

    The trusted caller authenticates the worker and enforces when bytes may be
    loaded or collected. This class compares identities supplied by that caller
    and exchanges save bytes. The save directory stays inside the host store.
    """

    def __init__(
        self, store: DirectSaveStore, candidate: DirectCoreCandidate, plan: ProfiledWorkerPlan, *,
        expected_plan_sha256: str,
    ):
        self._binding = DirectSaveBinding.from_profiled_plan(
            candidate, plan, expected_plan_sha256=expected_plan_sha256,
        )
        self._previous = []
        pair = (plan.runtime_tree_sha256, plan.worker_source_sha256)
        seen = set()
        while pair in _DESKTOP_SAVE_PREDECESSORS:
            if pair in seen:
                raise SaveIntegrityError('Cyclic desktop save compatibility record.')
            seen.add(pair)
            pair = _DESKTOP_SAVE_PREDECESSORS[pair]
            self._previous.append(DirectSaveBinding._profiled_key(candidate, plan, *pair))
        self._store = store
        self._run_id = plan.request.run_id
        self._plan_sha256 = expected_plan_sha256
        self._versions = {}

    def _require_run(self, run_id: str, plan_sha256: str) -> None:
        if type(run_id) is not str or run_id != self._run_id:
            raise ValueError('Save operation does not match the admitted run.')
        if not hex_digest(plan_sha256) or plan_sha256 != self._plan_sha256:
            raise ValueError('Save operation does not match the admitted plan.')

    def load(self, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None) -> bytes | None:
        self._require_run(run_id, plan_sha256)
        data, version = self._store.snapshot(self._binding, kind, slot=slot)
        # An integrity or I/O error must propagate, never select an older save.
        checked = []
        for binding in self._previous:
            if data is not None:
                break
            data, previous = self._store.snapshot(binding, kind, slot=slot)
            # Guard empty intermediate slots too. An older client may create
            # one while the current session is open.
            checked.append((_entry(binding, kind, slot)[0], previous))
        self._versions[kind, slot] = replace(version, predecessors=tuple(checked)) if checked else version
        return data

    def prepare_state(self, *, run_id: str, plan_sha256: str, kind: str, slot: int) -> None:
        """Observe a slot before asking the asynchronous worker to serialize."""
        self._require_run(run_id, plan_sha256)
        if kind != 'state':
            raise ValueError('Expected a state slot.')
        if (kind, slot) not in self._versions:
            self.load(run_id=run_id, plan_sha256=plan_sha256, kind=kind, slot=slot)

    def publish(
        self, payload: bytes, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None,
    ) -> None:
        self._require_run(run_id, plan_sha256)
        current = self._versions.get((kind, slot))
        options = {} if current is None else {'expected': current}
        self._versions[kind, slot] = self._store.store(self._binding, kind, payload, slot=slot, **options)
