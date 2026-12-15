"""Check the actual installed Python import closures. No core or helper calls."""
from pathlib import Path
import sys

stage = Path(sys.argv[1])
if sys.argv[2] == 'worker':
    sys.path.insert(0, str(stage/'runtime/sdk'))
    from services.libretro_runtime.library_worker import run_admitted_worker
    from services.libretro_runtime.library_trace import Trace
    from services.libretro_runtime.profiled_plan_context import read_template
    from services.libretro_runtime.profiled_protocol import ProfiledTranscript
    if sys.argv[3] == 'relay':
        assert not (stage/'runtime/sdk/services/libretro_runtime/core.py').exists()
    else:
        from services.libretro_runtime.core import CoreSession
        from services.libretro_runtime.pcm_resample import PCMRateAdapter
    request = read_template((stage.parent/'TEMPLATE.json').read_bytes())
    plan = request.bind(run_id='b'*32, runtime_tree_sha256='2'*64,
                        worker_source_sha256='3'*64, admission_receipt_sha256='4'*64)
    ProfiledTranscript(plan, plan.sha256)
else:
    import json
    from hashlib import sha256
    root = stage/'snapshot'
    package = root/'qualification/d1/managed-deployment'
    sys.path[:0] = [str(package), str(root)]
    import deploy
    manifest = package/'PAYLOAD-SHA256.json'
    control = json.loads((stage.parent/'FREEZE.json').read_bytes())
    assert control['manifest_sha256'] == sha256(manifest.read_bytes()).hexdigest()
    deploy.load_payload(root, manifest, control['manifest_sha256'])
    import managed_run
    import library_server
    from services.libretro_runtime.profiled_plan_context import read_template
    template = read_template((stage.parent/'TEMPLATE.json').read_bytes())
    assert template.private_objects() == (managed_run.native_stage.CORE, managed_run.native_stage.CONTENT)
print('PASS')
