"""Production worker entrypoint: publish only after the real reconstruction quality gate passes."""
import json
import sys
import traceback
from pathlib import Path
if __package__:
    from .generate_video_twin import VastuDigitalTwinPipeline
else:
    from generate_video_twin import VastuDigitalTwinPipeline
from core.reconstruction.safety import ReconstructionSafetyError
from core.reconstruction.native_runtime import load_open3d


def main(video, output):
    load_open3d()  # Production never accepts diagnostic geometry, even with diagnostic flags.
    root = Path(output)
    pipeline = VastuDigitalTwinPipeline(video, str(root), allow_provisional=True)
    result = pipeline.run()
    require_publishable_reconstruction(root, result.get("quality_status"))
    print("[QUALITY PASS] Verified reconstruction ready for publication.")


def require_publishable_reconstruction(root, status):
    if status != "PASS":
        raise ReconstructionSafetyError(f"RECONSTRUCTION_UNVERIFIED: status={status}")
    gate_path = root / "quality_gate.json"
    if not gate_path.is_file():
        raise ReconstructionSafetyError("QUALITY_GATE_MISSING: quality_gate.json")
    try:
        gate = json.loads(gate_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ReconstructionSafetyError(f"QUALITY_GATE_INVALID: {exc}") from exc
    if gate.get("final_verdict") != "PASS":
        raise ReconstructionSafetyError(f"QUALITY_GATE_FAILED: verdict={gate.get('final_verdict')}")
    gates = gate.get("category_gates") or {}
    for required_gate in ("CAMERA", "PARALLAX", "MULTIVIEW_DEPTH"):
        if gates.get(required_gate) is not True:
            raise ReconstructionSafetyError(f"MANDATORY_GATE_FAILED: {required_gate}={gates.get(required_gate)}")
    required = [
        "index.html", "textured_mesh.obj", "textured_mesh.mtl", "texture_atlas.png",
    ]
    for name in required:
        artifact = root / name
        if not artifact.is_file() or artifact.stat().st_size == 0:
            raise ReconstructionSafetyError(f"ARTIFACT_MISSING: {name}")


if __name__ == '__main__':
    try:
        main(*sys.argv[1:3])
    except ReconstructionSafetyError:
        traceback.print_exc()
        sys.exit(42)  # Deterministic evidence failure; retry needs changed input/settings.
