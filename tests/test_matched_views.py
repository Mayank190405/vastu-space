import cv2
import numpy as np
import pytest

pytest.importorskip("open3d")

from core.packaging.glb_exporter import GLBExporter
from core.reconstruction.alignment import transform_points
from core.reconstruction.matched_views import write_matched_views


def test_matched_view_projects_exported_mesh_in_aligned_coordinates(tmp_path):
    # A square two units in front of the original camera occupies 20 x 20 pixels.
    vertices = np.array([[-1, -1, 2], [1, -1, 2], [1, 1, 2], [-1, 1, 2]])
    rotation = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])
    translation = np.array([3, 2, 1])
    model = tmp_path / "model.glb"
    GLBExporter.export(
        transform_points(vertices, rotation, translation),
        np.array([[0, 1, 2], [0, 2, 3]]),
        output_path=str(model),
    )
    frame = np.full((40, 60, 3), 100, dtype=np.uint8)
    pose = {"R": np.eye(3), "t": np.zeros(3)}
    intrinsics = np.array([[20, 0, 34.5], [0, 20, 16.5], [0, 0, 1]])
    report = write_matched_views(
        model, tmp_path, [frame, frame], [dict(pose, is_tracked=False), pose],
        intrinsics, rotation, translation,
    )

    view, = report["views"]
    assert view["frame_index"] == 1
    assert view["mesh_pixel_fraction"] == pytest.approx(400 / 2400, abs=0.0001)
    strip = cv2.imread(str(tmp_path / view["image"]))
    np.testing.assert_array_equal(strip[:, :60], frame)
    mask = np.any(strip[:, 60:] != 24, axis=2)
    expected = np.zeros((40, 60), dtype=bool)
    expected[7:27, 25:45] = True
    np.testing.assert_array_equal(mask, expected)
