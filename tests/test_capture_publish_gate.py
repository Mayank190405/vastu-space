import json

import pytest

from scripts.capture_reconstruct import require_publishable_reconstruction
from scripts.generate_video_twin import VastuDigitalTwinPipeline
from core.reconstruction.safety import ReconstructionSafetyError


@pytest.mark.parametrize("status", [None, "NEEDS_RESCAN", "DEGRADED", "WARNING", "FAIL"])
def test_unverified_summary_cannot_publish(tmp_path, status):
    with pytest.raises(ReconstructionSafetyError):
        require_publishable_reconstruction(tmp_path, status)


@pytest.mark.parametrize("report", [
    None,
    "{",
    '{"final_verdict":"PASS","category_gates":{"CAMERA":true}}',
    '{"final_verdict":"PASS","category_gates":{"CAMERA":true,"PARALLAX":true,"MULTIVIEW_DEPTH":false}}',
])
def test_pass_requires_verified_quality_report(tmp_path, report):
    if report is not None:
        (tmp_path / "quality_gate.json").write_text(report)
    with pytest.raises(ReconstructionSafetyError):
        require_publishable_reconstruction(tmp_path, "PASS")


def test_verified_artifacts_can_publish(tmp_path):
    gates = {"CAMERA": True, "PARALLAX": True, "MULTIVIEW_DEPTH": True}
    (tmp_path / "quality_gate.json").write_text(json.dumps({"final_verdict": "PASS", "category_gates": gates}))
    for name in ("index.html", "textured_mesh.obj", "textured_mesh.mtl", "texture_atlas.png"):
        (tmp_path / name).write_text("fixture")
    require_publishable_reconstruction(tmp_path, "PASS")


def test_high_confidence_does_not_hide_sparse_tracking():
    poses = [{"is_tracked": index < 4, "confidence": 0.95} for index in range(16)]
    assert not VastuDigitalTwinPipeline._has_tracking_coverage(poses)
    assert VastuDigitalTwinPipeline._has_tracking_coverage(poses[:5])
