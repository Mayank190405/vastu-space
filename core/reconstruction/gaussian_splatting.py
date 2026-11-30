"""
VĀSTU Gaussian Splatting Pipeline (Phase 8)
Initializes and optimizes 3D Gaussian Splat primitives from fused pointclouds and multi-view RGB frames (gsplat compatible).
Computes 3D means, anisotropic covariance scales, rotation quaternions, opacities, and spherical harmonics (SH).
Exports standard 3DGS binary PLY format compatible with WebGL/WebGPU Gaussian viewers.
"""

import json
import os
import shutil
from bisect import bisect_right
from pathlib import Path
import struct
import logging
from typing import Dict, Any, List, Optional
import numpy as np

logger = logging.getLogger("vastu.reconstruction.gaussian_splatting")

SH_C0 = 0.28209479177387814


class GaussianSplattingPipeline:
    """
    Constructs 3D Gaussian Splats for photorealistic radiance field rendering.
    """

    def __init__(
        self,
        initial_scale_m: float = 0.04,
        min_opacity: float = 0.75,
        sh_degree: int = 0
    ):
        self.initial_scale_m = initial_scale_m
        self.min_opacity = min_opacity
        self.sh_degree = sh_degree

    def initialize_gaussians(
        self,
        points: np.ndarray,
        colors: np.ndarray,
        normals: Optional[np.ndarray] = None
    ) -> Dict[str, Any]:
        """
        Initializes 3D Gaussians from fused point cloud.
        
        Args:
            points: [N, 3] float32 3D coordinates.
            colors: [N, 3] float32 RGB values in [0, 1] or uint8 [0, 255].
            normals: Optional [N, 3] surface normals.
            
        Returns:
            Dict containing splat parameters:
                - positions: [N, 3]
                - scales: [N, 3] log-space scale
                - rotations: [N, 4] quaternions [w, x, y, z]
                - opacities: [N, 1] logit-space opacity
                - sh_dc: [N, 3] spherical harmonic base color
        """
        n_points = len(points)
        if n_points == 0:
            return {"splat_count": 0}

        # Normalize colors to [0, 1]
        col = colors.astype(np.float32)
        if col.max() > 1.0:
            col /= 255.0

        # SH DC term: f_dc = (color - 0.5) / SH_C0
        sh_dc = (col - 0.5) / SH_C0

        # Initial scale in log-space: log(scale)
        scales = np.full((n_points, 3), np.log(self.initial_scale_m), dtype=np.float32)

        # Orientations: identity quaternion [1, 0, 0, 0] or aligned to normal
        rotations = np.zeros((n_points, 4), dtype=np.float32)
        rotations[:, 0] = 1.0  # w = 1.0

        # Opacity in logit space: logit(p) = log(p / (1 - p))
        p = np.clip(self.min_opacity, 0.01, 0.99)
        logit_opacity = np.log(p / (1.0 - p))
        opacities = np.full((n_points, 1), logit_opacity, dtype=np.float32)

        return {
            "splat_count": n_points,
            "positions": points.astype(np.float32),
            "scales": scales,
            "rotations": rotations,
            "opacities": opacities,
            "sh_dc": sh_dc.astype(np.float32),
            "colors_rgb": col
        }

    def export_ply(self, gaussians: Dict[str, Any], output_ply_path: str) -> bool:
        """
        Exports Gaussian splats to standard binary PLY format.
        """
        os.makedirs(os.path.dirname(os.path.abspath(output_ply_path)), exist_ok=True)
        positions = gaussians["positions"]
        scales = gaussians["scales"]
        rotations = gaussians["rotations"]
        opacities = gaussians["opacities"]
        sh_dc = gaussians["sh_dc"]

        n_splats = len(positions)

        header = f"""ply
format binary_little_endian 1.0
element vertex {n_splats}
property float x
property float y
property float z
property float nx
property float ny
property float nz
property float f_dc_0
property float f_dc_1
property float f_dc_2
property float opacity
property float scale_0
property float scale_1
property float scale_2
property float rot_0
property float rot_1
property float rot_2
property float rot_3
end_header
"""
        with open(output_ply_path, "wb") as f:
            f.write(header.encode("ascii"))
            for i in range(n_splats):
                # x, y, z
                f.write(struct.pack("<fff", positions[i, 0], positions[i, 1], positions[i, 2]))
                # nx, ny, nz (zeros)
                f.write(struct.pack("<fff", 0.0, 0.0, 1.0))
                # f_dc_0, f_dc_1, f_dc_2
                f.write(struct.pack("<fff", sh_dc[i, 0], sh_dc[i, 1], sh_dc[i, 2]))
                # opacity
                f.write(struct.pack("<f", opacities[i, 0]))
                # scale_0, scale_1, scale_2
                f.write(struct.pack("<fff", scales[i, 0], scales[i, 1], scales[i, 2]))
                # rot_0 (w), rot_1 (x), rot_2 (y), rot_3 (z)
                f.write(struct.pack("<ffff", rotations[i, 0], rotations[i, 1], rotations[i, 2], rotations[i, 3]))

        logger.info(f"Exported {n_splats} 3D Gaussians to {output_ply_path}")
        return True



def export_capture_training_dataset(package: Path, destination: Path) -> Path:
    """Export sensor-native iOS images with their matching ARKit camera-to-world poses."""
    import cv2

    calibration = json.loads((package / "calibration.json").read_text(encoding="utf-8"))
    width, height = int(calibration["imageWidth"]), int(calibration["imageHeight"])
    intrinsics = {key: float(calibration[key]) for key in ("fx", "fy", "cx", "cy")}
    if width <= 0 or height <= 0 or not np.isfinite(list(intrinsics.values())).all():
        raise ValueError("The capture package has invalid intrinsics or image dimensions")
    if intrinsics["fx"] <= 0 or intrinsics["fy"] <= 0:
        raise ValueError("The capture package needs measured focal lengths")

    events = package / "tracking_events.jsonl"
    step_events = []
    if events.is_file():
        with events.open(encoding="utf-8") as event_file:
            for line in event_file:
                event = json.loads(line)
                if event.get("event_type") == "GUIDED_CAPTURE_STEP":
                    step_events.append((float(event["timestamp_sec"]), event))
        step_events.sort(key=lambda pair: pair[0])
    step_times = [timestamp for timestamp, _ in step_events]

    records = []
    source_images = []
    with (package / "camera_poses.jsonl").open(encoding="utf-8") as poses:
        for line in poses:
            pose = json.loads(line)
            if pose.get("trackingState") != "NORMAL":
                continue
            frame_id = pose["frameId"]
            if Path(frame_id).name != frame_id or not frame_id.endswith(".jpg"):
                raise ValueError("Invalid capture frame filename")
            source = package / "frames" / frame_id
            if not source.is_file():
                continue  # A backpressured encoder can drop an image after its pose is logged.
            frame = cv2.imread(str(source), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
            if frame is None or frame.shape[:2] != (height, width):
                raise ValueError(f"Capture image does not match sensor calibration: {frame_id}")

            transform = np.asarray(pose["transformMatrix"], dtype=float)
            if (transform.shape != (4, 4) or not np.isfinite(transform).all()
                    or not np.allclose(transform[3], [0, 0, 0, 1])):
                raise ValueError(f"Invalid ARKit transform for {frame_id}")
            rotation = transform[:3, :3]
            if (not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-4)
                    or not np.isclose(np.linalg.det(rotation), 1, atol=1e-4)):
                raise ValueError(f"Invalid ARKit camera rotation for {frame_id}")

            # Both ARKit and the training format use right, up and backwards camera axes.
            record = {"file_path": f"images/{frame_id}", "transform_matrix": transform.tolist()}
            step_index = bisect_right(step_times, float(pose["timestampSec"])) - 1
            if step_index >= 0:
                _, step = step_events[step_index]
                if step["status"] == "started":
                    record["capture_step"] = {
                        key: step[key] for key in ("step_id", "room_id", "surface", "plan_revision")
                        if key in step
                    }
            source_images.append(source)
            records.append(record)

    if len(records) < 2:
        raise ValueError("The package needs at least two readable images with normal ARKit tracking")
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "images").mkdir()
    for source, record in zip(source_images, records):
        shutil.copyfile(source, destination / record["file_path"])
    manifest = {
        "camera_model": "OPENCV",
        "fl_x": intrinsics["fx"],
        "fl_y": intrinsics["fy"],
        "cx": intrinsics["cx"],
        "cy": intrinsics["cy"],
        "w": width,
        "h": height,
        "frames": records,
    }
    manifest_path = destination / "transforms.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Export an iOS capture package for splat training")
    parser.add_argument("package", type=Path, help="Unpacked iOS capture package directory")
    parser.add_argument("destination", type=Path, help="New training dataset directory")
    args = parser.parse_args()
    print(export_capture_training_dataset(args.package, args.destination))
