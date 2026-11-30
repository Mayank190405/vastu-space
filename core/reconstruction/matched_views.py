"""Compare the exported GLB with posed source frames at the same pixel coordinates."""

from pathlib import Path

import cv2
import numpy as np
import open3d as o3d

from core.reconstruction.alignment import aligned_camera


def write_matched_views(model_path, output_dir, frames, poses, intrinsics, rotation, translation):
    tracked = [
        index for index, pose in enumerate(poses[:len(frames)])
        if pose is not None and pose.get("is_tracked", True) and pose.get("R") is not None
    ]
    if not tracked:
        return {"status": "unavailable", "reason": "No tracked source frames", "views": []}

    mesh = o3d.io.read_triangle_mesh(str(model_path))
    if not mesh.has_triangles():
        raise ValueError(f"No triangles in {model_path}")
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(mesh))
    triangles = np.asarray(mesh.triangles)
    colors = np.asarray(mesh.vertex_colors) if mesh.has_vertex_colors() else None

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    views = []
    for sample in np.linspace(0, len(tracked) - 1, min(5, len(tracked)), dtype=int):
        index = tracked[sample]
        pose = aligned_camera(poses[index], rotation, translation)
        extrinsic = np.eye(4)
        extrinsic[:3, :3] = pose["R"]
        extrinsic[:3, 3] = pose["t"].ravel()

        frame = frames[index]
        height, width = frame.shape[:2]
        scale = min(1.0, 960 / max(width, height))
        render_width, render_height = max(1, round(width * scale)), max(1, round(height * scale))
        # OpenCV calibrates at integer pixel centers. Open3D casts at x + 0.5, y + 0.5.
        camera = np.asarray(intrinsics, dtype=float).copy()
        camera[:2, 2] += 0.5
        camera[0] *= render_width / width
        camera[1] *= render_height / height
        rays = scene.create_rays_pinhole(
            o3d.core.Tensor(camera), o3d.core.Tensor(extrinsic), render_width, render_height
        )
        hits = scene.cast_rays(rays)
        mask = np.isfinite(hits["t_hit"].numpy())
        render = np.full((render_height, render_width, 3), 24, dtype=np.uint8)
        directions = rays.numpy()[..., 3:][mask]
        directions /= np.linalg.norm(directions, axis=1, keepdims=True)
        normals = hits["primitive_normals"].numpy()[mask]
        shade = 0.35 + 0.65 * np.clip(np.abs(np.sum(normals * directions, axis=1)), 0, 1)
        if colors is None:
            render[mask] = (shade[:, None] * 220).astype(np.uint8)
        else:
            face_ids = hits["primitive_ids"].numpy()[mask]
            uv = hits["primitive_uvs"].numpy()[mask]
            weights = np.column_stack((1 - uv.sum(axis=1), uv))
            rgb = np.sum(colors[triangles[face_ids]] * weights[..., None], axis=1)
            render[mask] = np.round(np.clip(rgb[:, ::-1] * shade[:, None], 0, 1) * 255).astype(np.uint8)

        photo = cv2.resize(frame, (render_width, render_height), interpolation=cv2.INTER_AREA)
        panels = np.hstack((photo, render))
        filename = f"matched_frame_{index:04d}.png"
        if not cv2.imwrite(str(output_dir / filename), panels):
            raise OSError(f"Could not write {filename}")
        views.append({
            "frame_index": index,
            "image": filename,
            "width_per_panel": render_width,
            "height": render_height,
            "mesh_pixel_fraction": round(float(mask.mean()), 4),
        })

    return {
        "status": "ready",
        "model": Path(model_path).name,
        "panels": ["source frame", "GLB geometry with headlight shading"],
        "frame_selection": "Up to five evenly spaced tracked reconstruction keyframes",
        "mesh_pixel_fraction_semantics": "Fraction of camera rays hitting the mesh, independent of accuracy",
        "views": views,
    }
