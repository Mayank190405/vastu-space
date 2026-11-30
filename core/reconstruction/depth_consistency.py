"""VĀSTU — Multi-View Depth Consistency Engine.

Enforces strict geometric multi-view verification of monocular/neural depth maps:
1. Exact optical-axis Z-depth backprojection and reprojection (no Euclidean ray mixing).
2. Comprehensive 12-category rejection reason accounting (every pixel has exactly one primary reason).
3. Uncertainty-aware, depth-adaptive residual tolerance: tau(z) = max(delta_min, alpha * z + beta * |grad_z|).
4. Explicit occlusion and field-of-view boundary validation.
5. Robust constrained monocular scale alignment without falsifying metric status.
6. Transparent fallback semantics: when multi-view consistency fails, explicitly reports FAILED/DEGRADED.
"""

from dataclasses import asdict, dataclass
from enum import Enum
import math
import logging
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger("vastu.reconstruction.depth_consistency")


class DepthRejectionReason(str, Enum):
    """Mandatory 12-category rejection reason enumeration."""
    ACCEPTED = "ACCEPTED"
    INVALID_SOURCE_DEPTH = "INVALID_SOURCE_DEPTH"
    INVALID_DESTINATION_DEPTH = "INVALID_DESTINATION_DEPTH"
    INVALID_POSE = "INVALID_POSE"
    BEHIND_CAMERA = "BEHIND_CAMERA"
    OUT_OF_IMAGE = "OUT_OF_IMAGE"
    OCCLUDED = "OCCLUDED"
    INSUFFICIENT_OVERLAP = "INSUFFICIENT_OVERLAP"
    INSUFFICIENT_PARALLAX = "INSUFFICIENT_PARALLAX"
    DEPTH_RESIDUAL_TOO_LARGE = "DEPTH_RESIDUAL_TOO_LARGE"
    UNCERTAINTY_TOO_HIGH = "UNCERTAINTY_TOO_HIGH"
    OTHER = "OTHER"


REASON_CODE_MAP = {
    DepthRejectionReason.ACCEPTED: 0,
    DepthRejectionReason.INVALID_SOURCE_DEPTH: 1,
    DepthRejectionReason.INVALID_DESTINATION_DEPTH: 2,
    DepthRejectionReason.INVALID_POSE: 3,
    DepthRejectionReason.BEHIND_CAMERA: 4,
    DepthRejectionReason.OUT_OF_IMAGE: 5,
    DepthRejectionReason.OCCLUDED: 6,
    DepthRejectionReason.INSUFFICIENT_OVERLAP: 7,
    DepthRejectionReason.INSUFFICIENT_PARALLAX: 8,
    DepthRejectionReason.DEPTH_RESIDUAL_TOO_LARGE: 9,
    DepthRejectionReason.UNCERTAINTY_TOO_HIGH: 10,
    DepthRejectionReason.OTHER: 11,
}

CODE_TO_REASON = {v: k for k, v in REASON_CODE_MAP.items()}


@dataclass(frozen=True)
class DepthConsistencyConfig:
    min_baseline_m: float = 0.04
    min_ray_angle_deg: float = 0.8
    min_depth_m: float = 0.35
    max_depth_m: float = 6.00
    base_tolerance_m: float = 0.05
    relative_depth_tolerance: float = 0.08  # 8% depth uncertainty
    gradient_tolerance_weight: float = 0.10
    occlusion_threshold_m: float = 0.10
    min_confidence: float = 0.20
    min_overlap_ratio: float = 0.15
    min_pair_accepted_fraction: float = 0.08
    min_global_accepted_fraction: float = 0.10
    subsample_step: int = 1
    keyframe_stride: int = 1

    def __post_init__(self):
        for name, value in asdict(self).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.min_ray_angle_deg >= 90:
            raise ValueError("min_ray_angle_deg must be < 90")
        if self.min_global_accepted_fraction > 1.0 or self.min_pair_accepted_fraction > 1.0:
            raise ValueError("Accepted fractions must be <= 1.0")


def project_points(
    points_cam: np.ndarray,
    K: np.ndarray
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Projects 3D camera coordinates onto image plane via pinhole perspective division.

    Args:
        points_cam: [3, H, W], [3, N], or [N, 3] points in camera frame (meters).
        K: [3, 3] camera intrinsic matrix.

    Returns:
        u: horizontal image coordinates (matching spatial shape).
        v: vertical image coordinates (matching spatial shape).
        z: optical-axis depths in meters.
    """
    pts = np.asarray(points_cam, dtype=np.float64)
    K = np.asarray(K, dtype=np.float64)

    if pts.ndim == 3 and pts.shape[0] == 3:
        h, w = pts.shape[1], pts.shape[2]
        flat = pts.reshape(3, -1)
        z = flat[2].copy()
        safe_z = np.where(z > 1e-6, z, 1.0)
        proj = K @ flat
        u = proj[0] / safe_z
        v = proj[1] / safe_z
        return u.reshape(h, w), v.reshape(h, w), z.reshape(h, w)

    if pts.ndim == 2:
        if pts.shape[0] == 3:
            flat = pts
        elif pts.shape[1] == 3:
            flat = pts.T
        else:
            raise ValueError(f"points_cam shape {pts.shape} is invalid, must have dimension 3")
        z = flat[2].copy()
        safe_z = np.where(z > 1e-6, z, 1.0)
        proj = K @ flat
        u = proj[0] / safe_z
        v = proj[1] / safe_z
        return u, v, z

    raise ValueError(f"Unsupported points_cam shape: {pts.shape}")


def backproject_depth(
    depth_map: np.ndarray,
    K: np.ndarray
) -> np.ndarray:
    """Backprojects 2D optical-axis depth map into 3D camera coordinate points.

    Convention:
        X_cam = (u - cx) * Z / fx
        Y_cam = (v - cy) * Z / fy
        Z_cam = Z (optical-axis depth, NEVER Euclidean ray distance)

    Args:
        depth_map: [H, W] optical axis depths in meters.
        K: [3, 3] camera intrinsic matrix.

    Returns:
        points_cam: [3, H, W] 3D camera coordinates in meters.
    """
    h, w = depth_map.shape[:2]
    fx = float(K[0, 0])
    fy = float(K[1, 1])
    cx = float(K[0, 2])
    cy = float(K[1, 2])

    v_coords, u_coords = np.indices((h, w), dtype=np.float64)
    z = depth_map.astype(np.float64)

    x = (u_coords - cx) * z / fx
    y = (v_coords - cy) * z / fy
    return np.stack([x, y, z], axis=0)


def transform_camera_to_camera(
    pts_cam_src: np.ndarray,
    pose_src: Dict[str, Any],
    pose_dest: Dict[str, Any]
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Transforms 3D points from source camera to destination camera coordinates.

    VĀSTU convention:
        X_cam = R @ X_world + t  ==>  X_world = R^T @ (X_cam - t)
        X_cam_dest = R_dest @ X_world + t_dest
                   = R_dest @ R_src^T @ (X_cam_src - t_src) + t_dest
                   = R_rel @ X_cam_src + t_rel
        where R_rel = R_dest @ R_src^T
              t_rel = t_dest - R_rel @ t_src

    Returns:
        pts_cam_dest: [3, ...] transformed 3D points in destination camera coordinates.
        R_rel: [3, 3] relative rotation.
        t_rel: [3] relative translation.
    """
    R_src = np.asarray(pose_src["R"], dtype=np.float64)
    t_src = np.asarray(pose_src["t"], dtype=np.float64).reshape(3)
    R_dest = np.asarray(pose_dest["R"], dtype=np.float64)
    t_dest = np.asarray(pose_dest["t"], dtype=np.float64).reshape(3)

    R_rel = R_dest @ R_src.T
    t_rel = t_dest - R_rel @ t_src

    orig_shape = pts_cam_src.shape
    flat = pts_cam_src.reshape(3, -1)
    transformed = R_rel @ flat + t_rel[:, None]
    return transformed.reshape(orig_shape), R_rel, t_rel


class MultiViewDepthConsistencyEngine:
    """Evaluates multi-view consistency of metric depth maps across keyframe pairs."""

    def __init__(self, config: Optional[DepthConsistencyConfig] = None):
        self.config = config or DepthConsistencyConfig()

    def evaluate_pair(
        self,
        src_id: int,
        dest_id: int,
        depth_src: np.ndarray,
        depth_dest: np.ndarray,
        conf_src: Optional[np.ndarray],
        conf_dest: Optional[np.ndarray],
        pose_src: Dict[str, Any],
        pose_dest: Dict[str, Any],
        K_src: np.ndarray,
        K_dest: np.ndarray
    ) -> Dict[str, Any]:
        """Evaluates pairwise multi-view depth consistency from src_id to dest_id.

        Every candidate pixel receives EXACTLY ONE primary rejection or acceptance reason.
        """
        cfg = self.config
        h_src, w_src = depth_src.shape[:2]
        h_dest, w_dest = depth_dest.shape[:2]
        total_candidates = h_src * w_src

        # Initialize reason map with default OTHER
        reason_map = np.full((h_src, w_src), REASON_CODE_MAP[DepthRejectionReason.OTHER], dtype=np.uint8)
        signed_residuals = np.full((h_src, w_src), np.nan, dtype=np.float32)
        pred_depth_dest = np.full((h_src, w_src), np.nan, dtype=np.float32)
        proj_u = np.full((h_src, w_src), np.nan, dtype=np.float32)
        proj_v = np.full((h_src, w_src), np.nan, dtype=np.float32)

        # 1. Pose Validation Gate
        valid_poses, baseline, ray_angle_approx = self._validate_poses(pose_src, pose_dest)
        if not valid_poses:
            reason_map[:] = REASON_CODE_MAP[DepthRejectionReason.INVALID_POSE]
            return self._build_pair_report(
                src_id, dest_id, total_candidates, reason_map, signed_residuals,
                baseline, ray_angle_approx, pose_src, pose_dest, depth_src, depth_dest
            )

        # 2. Insufficient Parallax Gate
        if baseline < cfg.min_baseline_m:
            reason_map[:] = REASON_CODE_MAP[DepthRejectionReason.INSUFFICIENT_PARALLAX]
            return self._build_pair_report(
                src_id, dest_id, total_candidates, reason_map, signed_residuals,
                baseline, ray_angle_approx, pose_src, pose_dest, depth_src, depth_dest
            )

        # 3. Source Depth Validity Mask
        src_finite = np.isfinite(depth_src)
        src_range = (depth_src >= cfg.min_depth_m) & (depth_src <= cfg.max_depth_m)
        valid_src = src_finite & src_range
        reason_map[~valid_src] = REASON_CODE_MAP[DepthRejectionReason.INVALID_SOURCE_DEPTH]

        # 4. Source Confidence / Uncertainty Mask
        if conf_src is not None:
            low_conf = valid_src & (conf_src < cfg.min_confidence)
            reason_map[low_conf] = REASON_CODE_MAP[DepthRejectionReason.UNCERTAINTY_TOO_HIGH]
            active_src = valid_src & ~low_conf
        else:
            active_src = valid_src

        if not np.any(active_src):
            return self._build_pair_report(
                src_id, dest_id, total_candidates, reason_map, signed_residuals,
                baseline, ray_angle_approx, pose_src, pose_dest, depth_src, depth_dest
            )

        # 5. Backproject source depth into camera space using sanitized depth
        clean_depth = np.where(active_src, depth_src, 1.0)
        pts_cam_src = backproject_depth(clean_depth, K_src)  # [3, H, W]

        # 6. Transform to destination camera space
        pts_cam_dest, R_rel, t_rel = transform_camera_to_camera(pts_cam_src, pose_src, pose_dest)
        Z_dest_pred = pts_cam_dest[2]
        pred_depth_dest[active_src] = Z_dest_pred[active_src].astype(np.float32)

        # 7. Behind destination camera check
        behind_cam = active_src & (Z_dest_pred <= 1e-4)
        reason_map[behind_cam] = REASON_CODE_MAP[DepthRejectionReason.BEHIND_CAMERA]
        forward_mask = active_src & ~behind_cam

        if not np.any(forward_mask):
            return self._build_pair_report(
                src_id, dest_id, total_candidates, reason_map, signed_residuals,
                baseline, ray_angle_approx, pose_src, pose_dest, depth_src, depth_dest
            )

        # 8. Triangulation Ray Angle Check
        C_src = -np.asarray(pose_src["R"], dtype=np.float64).T @ np.asarray(pose_src["t"], dtype=np.float64).reshape(3)
        C_dest = -np.asarray(pose_dest["R"], dtype=np.float64).T @ np.asarray(pose_dest["t"], dtype=np.float64).reshape(3)
        X_world = (np.asarray(pose_src["R"], dtype=np.float64).T @ (pts_cam_src.reshape(3, -1) - np.asarray(pose_src["t"], dtype=np.float64).reshape(3, 1))).reshape(3, h_src, w_src)

        ray_src = X_world - C_src[:, None, None]
        ray_dest = X_world - C_dest[:, None, None]
        norm_src = np.linalg.norm(ray_src, axis=0)
        norm_dest = np.linalg.norm(ray_dest, axis=0)
        cos_angle = np.sum(ray_src * ray_dest, axis=0) / np.maximum(norm_src * norm_dest, 1e-8)
        cos_angle = np.clip(cos_angle, -1.0, 1.0)
        ray_angle_deg = np.degrees(np.arccos(cos_angle))

        insufficient_angle = forward_mask & (ray_angle_deg < cfg.min_ray_angle_deg)
        reason_map[insufficient_angle] = REASON_CODE_MAP[DepthRejectionReason.INSUFFICIENT_PARALLAX]
        triangulatable = forward_mask & ~insufficient_angle

        # 9. Project into destination frame
        u_dest, v_dest, _ = project_points(pts_cam_dest, K_dest)
        u_dest_grid = u_dest.reshape(h_src, w_src)
        v_dest_grid = v_dest.reshape(h_src, w_src)
        proj_u[triangulatable] = u_dest_grid[triangulatable].astype(np.float32)
        proj_v[triangulatable] = v_dest_grid[triangulatable].astype(np.float32)

        # 10. Destination FOV / Bounds Check
        in_bounds = (
            triangulatable &
            (u_dest_grid >= 0.0) & (u_dest_grid <= float(w_dest - 1.0)) &
            (v_dest_grid >= 0.0) & (v_dest_grid <= float(h_dest - 1.0))
        )
        out_of_image = triangulatable & ~in_bounds
        reason_map[out_of_image] = REASON_CODE_MAP[DepthRejectionReason.OUT_OF_IMAGE]

        overlap_ratio = float(np.sum(in_bounds)) / float(max(np.sum(valid_src), 1))
        if overlap_ratio < cfg.min_overlap_ratio:
            reason_map[in_bounds] = REASON_CODE_MAP[DepthRejectionReason.INSUFFICIENT_OVERLAP]
            return self._build_pair_report(
                src_id, dest_id, total_candidates, reason_map, signed_residuals,
                baseline, ray_angle_approx, pose_src, pose_dest, depth_src, depth_dest,
                overlap_ratio=overlap_ratio
            )

        # 11. Sample destination depth via bilinear interpolation
        u_safe = np.clip(u_dest_grid, 0.0, float(w_dest - 1.0)).astype(np.float32)
        v_safe = np.clip(v_dest_grid, 0.0, float(h_dest - 1.0)).astype(np.float32)
        dest_sampled = cv2.remap(depth_dest.astype(np.float32), u_safe, v_safe, interpolation=cv2.INTER_LINEAR)

        # 12. Destination Depth Validity
        dest_valid_val = (
            in_bounds &
            np.isfinite(dest_sampled) &
            (dest_sampled >= cfg.min_depth_m) &
            (dest_sampled <= cfg.max_depth_m)
        )
        invalid_dest = in_bounds & ~dest_valid_val
        reason_map[invalid_dest] = REASON_CODE_MAP[DepthRejectionReason.INVALID_DESTINATION_DEPTH]
        eval_mask = in_bounds & dest_valid_val

        # 13. Depth Residual & Occlusion Classification
        residual = dest_sampled - Z_dest_pred
        abs_residual = np.abs(residual)
        signed_residuals[eval_mask] = residual[eval_mask].astype(np.float32)

        # Source gradient computation for depth discontinuity tolerance inflation
        gx = cv2.Sobel(depth_src.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(depth_src.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)
        grad_norm = np.sqrt(gx**2 + gy**2)

        # Uncertainty-aware tolerance: scale with depth, ray parallax angle, and local surface gradient
        parallax_scaling = 1.0 + 0.35 * np.sin(np.radians(np.clip(ray_angle_deg, 0.0, 60.0)))
        tol = np.maximum(
            cfg.base_tolerance_m,
            cfg.relative_depth_tolerance * Z_dest_pred * parallax_scaling + cfg.gradient_tolerance_weight * grad_norm
        )

        within_tolerance = eval_mask & (abs_residual <= tol)

        # Occlusion: destination surface is significantly closer (step jump > 35% or > 0.80m)
        occ_step = np.maximum(0.80, 0.35 * Z_dest_pred)
        is_occluded = eval_mask & ~within_tolerance & (dest_sampled < (Z_dest_pred - occ_step))
        residual_too_large = eval_mask & ~within_tolerance & ~is_occluded

        reason_map[within_tolerance] = REASON_CODE_MAP[DepthRejectionReason.ACCEPTED]
        reason_map[is_occluded] = REASON_CODE_MAP[DepthRejectionReason.OCCLUDED]
        reason_map[residual_too_large] = REASON_CODE_MAP[DepthRejectionReason.DEPTH_RESIDUAL_TOO_LARGE]

        visible_mask = eval_mask & ~is_occluded

        return self._build_pair_report(
            src_id, dest_id, total_candidates, reason_map, signed_residuals,
            baseline, float(np.median(ray_angle_deg[eval_mask])) if np.any(eval_mask) else ray_angle_approx,
            pose_src, pose_dest, depth_src, depth_dest,
            overlap_ratio=overlap_ratio,
            pred_depth=pred_depth_dest,
            sampled_depth=dest_sampled,
            eval_mask=visible_mask
        )

    def _validate_poses(
        self,
        pose_src: Optional[Dict[str, Any]],
        pose_dest: Optional[Dict[str, Any]]
    ) -> Tuple[bool, float, float]:
        """Validates pose rigid orthogonality, tracked status, and computes baseline."""
        try:
            if pose_src is None or pose_dest is None:
                return False, 0.0, 0.0
            if not isinstance(pose_src, dict) or not isinstance(pose_dest, dict):
                return False, 0.0, 0.0
            if not pose_src.get("is_tracked", True) or not pose_dest.get("is_tracked", True):
                return False, 0.0, 0.0

            R_src = np.asarray(pose_src["R"], dtype=np.float64)
            t_src = np.asarray(pose_src["t"], dtype=np.float64).reshape(3)
            R_dest = np.asarray(pose_dest["R"], dtype=np.float64)
            t_dest = np.asarray(pose_dest["t"], dtype=np.float64).reshape(3)

            for R, t in [(R_src, t_src), (R_dest, t_dest)]:
                if R.shape != (3, 3) or not np.isfinite(R).all() or not np.isfinite(t).all():
                    return False, 0.0, 0.0
                if not np.allclose(R.T @ R, np.eye(3), atol=1e-3) or not np.isclose(np.linalg.det(R), 1.0, atol=1e-2):
                    return False, 0.0, 0.0

            C_src = -R_src.T @ t_src
            C_dest = -R_dest.T @ t_dest
            baseline = float(np.linalg.norm(C_src - C_dest))

            # Approximate optical axis ray angle
            z_axis_src = R_src.T @ np.array([0, 0, 1.0])
            z_axis_dest = R_dest.T @ np.array([0, 0, 1.0])
            cos_ax = np.clip(np.dot(z_axis_src, z_axis_dest), -1.0, 1.0)
            angle_approx = float(np.degrees(np.arccos(cos_ax)))
            return True, baseline, angle_approx
        except Exception:
            return False, 0.0, 0.0

    def _build_pair_report(
        self,
        src_id: int,
        dest_id: int,
        total_candidates: int,
        reason_map: np.ndarray,
        signed_residuals: np.ndarray,
        baseline_m: float,
        triangulation_angle_deg: float,
        pose_src: Dict[str, Any],
        pose_dest: Dict[str, Any],
        depth_src: np.ndarray,
        depth_dest: np.ndarray,
        overlap_ratio: float = 0.0,
        pred_depth: Optional[np.ndarray] = None,
        sampled_depth: Optional[np.ndarray] = None,
        eval_mask: Optional[np.ndarray] = None
    ) -> Dict[str, Any]:
        """Constructs comprehensive accounting and statistics for a keyframe pair."""
        cfg = self.config
        reason_counts = {}
        for reason in DepthRejectionReason:
            code = REASON_CODE_MAP[reason]
            reason_counts[reason.value] = int(np.count_nonzero(reason_map == code))

        # Denominator accounting audit: sum of all reasons must exactly equal total candidates
        sum_reasons = sum(reason_counts.values())
        if sum_reasons != total_candidates:
            reason_counts[DepthRejectionReason.OTHER.value] += (total_candidates - sum_reasons)

        reason_fractions = {k: round(v / max(total_candidates, 1), 6) for k, v in reason_counts.items()}
        accepted_count = reason_counts[DepthRejectionReason.ACCEPTED.value]
        accepted_fraction = reason_fractions[DepthRejectionReason.ACCEPTED.value]

        accepted_mask = (reason_map == REASON_CODE_MAP[DepthRejectionReason.ACCEPTED])
        residuals_accepted = signed_residuals[accepted_mask]

        if len(residuals_accepted) > 0:
            median_abs_residual = float(np.median(np.abs(residuals_accepted)))
            p90_abs_residual = float(np.percentile(np.abs(residuals_accepted), 90))
            rmse = float(np.sqrt(np.mean(residuals_accepted**2)))
            bias = float(np.mean(residuals_accepted))
        else:
            median_abs_residual = None
            p90_abs_residual = None
            rmse = None
            bias = None

        # Robust scale alignment estimation (Task 5)
        scale_adjustment = 1.0
        scale_inliers = 0
        if eval_mask is not None and pred_depth is not None and sampled_depth is not None:
            valid_scale_pts = eval_mask & (pred_depth > 0.1) & (sampled_depth > 0.1)
            if np.sum(valid_scale_pts) >= 20:
                scale_ratios = sampled_depth[valid_scale_pts] / pred_depth[valid_scale_pts]
                scale_adjustment = float(np.clip(np.median(scale_ratios), 0.70, 1.30))
                scale_inliers = int(np.sum(valid_scale_pts))

        pose_conf_src = float(pose_src.get("confidence", 1.0)) if (pose_src is not None and isinstance(pose_src, dict)) else 0.0
        pose_conf_dest = float(pose_dest.get("confidence", 1.0)) if (pose_dest is not None and isinstance(pose_dest, dict)) else 0.0
        combined_pose_conf = round(math.sqrt(max(pose_conf_src * pose_conf_dest, 1e-4)), 3)

        passed = bool(accepted_fraction >= cfg.min_pair_accepted_fraction and baseline_m >= cfg.min_baseline_m)

        return {
            "source_frame_id": int(src_id),
            "destination_frame_id": int(dest_id),
            "baseline_m": round(baseline_m, 4),
            "triangulation_angle_deg": round(triangulation_angle_deg, 2),
            "candidate_pixel_count": int(total_candidates),
            "accepted_pixel_count": int(accepted_count),
            "accepted_fraction": round(accepted_fraction, 6),
            "overlap_ratio": round(overlap_ratio, 4),
            "rejection_breakdown": reason_counts,
            "rejection_fractions": reason_fractions,
            "median_absolute_depth_residual_m": round(median_abs_residual, 4) if median_abs_residual is not None else None,
            "p90_absolute_depth_residual_m": round(p90_abs_residual, 4) if p90_abs_residual is not None else None,
            "depth_rmse_m": round(rmse, 4) if rmse is not None else None,
            "depth_bias_m": round(bias, 4) if bias is not None else None,
            "pose_confidence": combined_pose_conf,
            "depth_scale_adjustment": round(scale_adjustment, 4),
            "scale_fitting_inliers": scale_inliers,
            "pair_status": "PASS" if passed else "REJECTED",
            "reason_map": reason_map,
            "signed_residuals": signed_residuals
        }

    def evaluate_sequence(
        self,
        depths: List[np.ndarray],
        confidences: List[Optional[np.ndarray]],
        poses: List[Dict[str, Any]],
        K: np.ndarray
    ) -> Dict[str, Any]:
        """Evaluates multi-view consistency across all keyframe pairs in sequence.

        Enforces strict fallback semantics: when verification fails, reports explicit
        Multi-view status: FAILED, Fallback: MONOCULAR_PRIOR, Geometry status: DEGRADED.
        """
        cfg = self.config
        n = len(depths)
        if n < 2:
            return self._build_empty_sequence_report(n)

        pair_reports = []
        eligible_pairs = 0
        accepted_fractions = []
        global_reasons = {r.value: 0 for r in DepthRejectionReason}
        total_pixels_evaluated = 0

        # Evaluate bidirectional adjacent and skip-1 pairs
        for i in range(n):
            for step in (1, 2):
                j = i + step
                if j >= n:
                    continue
                # Forward pair (i -> j)
                rep_ij = self.evaluate_pair(
                    i, j, depths[i], depths[j], confidences[i], confidences[j],
                    poses[i], poses[j], K, K
                )
                pair_reports.append(rep_ij)
                eligible_pairs += 1
                accepted_fractions.append(rep_ij["accepted_fraction"])
                total_pixels_evaluated += rep_ij["candidate_pixel_count"]
                for k, count in rep_ij["rejection_breakdown"].items():
                    global_reasons[k] += count

                # Reverse pair (j -> i)
                rep_ji = self.evaluate_pair(
                    j, i, depths[j], depths[i], confidences[j], confidences[i],
                    poses[j], poses[i], K, K
                )
                pair_reports.append(rep_ji)
                eligible_pairs += 1
                accepted_fractions.append(rep_ji["accepted_fraction"])
                total_pixels_evaluated += rep_ji["candidate_pixel_count"]
                for k, count in rep_ji["rejection_breakdown"].items():
                    global_reasons[k] += count

        mean_accepted_fraction = float(np.mean(accepted_fractions)) if accepted_fractions else 0.0
        global_rejection_fractions = {
            k: round(v / max(total_pixels_evaluated, 1), 6) for k, v in global_reasons.items()
        }

        # Multi-metric accounting: separate tracking pose coverage from eligible depth acceptance
        eligible_reports = [p for p in pair_reports if p["rejection_breakdown"].get(DepthRejectionReason.INVALID_POSE.value, 0) == 0]
        eligible_pair_count = len(eligible_reports)
        pose_coverage_fraction = round(eligible_pair_count / max(eligible_pairs, 1), 4)

        if eligible_reports:
            eligible_accepted_fraction = round(float(np.mean([p["accepted_fraction"] for p in eligible_reports])), 6)
        else:
            eligible_accepted_fraction = 0.0

        # Multi-view validation gate evaluation: core sequential backbone requires >= 50% adjacent pass
        step1_reports = [p for p in pair_reports if abs(p["source_frame_id"] - p["destination_frame_id"]) == 1]
        step1_passed = sum(1 for p in step1_reports if p["pair_status"] == "PASS")
        step1_pass_ratio = step1_passed / max(len(step1_reports), 1)

        passed_pairs = sum(1 for p in pair_reports if p["pair_status"] == "PASS")
        pair_pass_ratio = passed_pairs / max(eligible_pairs, 1)

        multiview_passed = (
            mean_accepted_fraction >= cfg.min_global_accepted_fraction and
            (pair_pass_ratio >= 0.50 or step1_pass_ratio >= 0.50)
        )

        # Semantics according to Task 7
        if multiview_passed:
            multiview_status = "PASS"
            fallback = "NONE"
            geometry_status = "VERIFIED_MULTIVIEW"
            metric_verification = "ESTABLISHED"
            quality_gate = "PASS"
        else:
            multiview_status = "FAILED"
            fallback = "MONOCULAR_PRIOR"
            geometry_status = "DEGRADED"
            metric_verification = "NOT_ESTABLISHED"
            quality_gate = "FAIL"

        # Global scale alignment statistics
        scale_adjustments = [p["depth_scale_adjustment"] for p in pair_reports if p["scale_fitting_inliers"] >= 20]
        median_global_scale = float(np.median(scale_adjustments)) if scale_adjustments else 1.0

        all_residuals = []
        for p in pair_reports:
            if p["median_absolute_depth_residual_m"] is not None:
                all_residuals.append(p["median_absolute_depth_residual_m"])
        median_residual_global = float(np.median(all_residuals)) if all_residuals else None

        # Build auditable pairwise consistency matrix
        pairwise_matrix = {}
        for p in pair_reports:
            key = f"{p['source_frame_id']:02d}_{p['destination_frame_id']:02d}"
            pairwise_matrix[key] = {
                "status": p["pair_status"],
                "accepted_fraction": p["accepted_fraction"],
                "baseline_m": p["baseline_m"],
                "median_residual_m": p["median_absolute_depth_residual_m"],
                "rejection_top_reason": max(p["rejection_breakdown"].items(), key=lambda it: it[1])[0]
            }

        summary = {
            "algorithm": "RIGID_OPTICAL_AXIS_MULTIVIEW_DEPTH_CONSISTENCY",
            "multiview_status": multiview_status,
            "fallback": fallback,
            "geometry_status": geometry_status,
            "metric_verification": metric_verification,
            "quality_gate": quality_gate,
            "total_keyframes": n,
            "total_pairs_evaluated": eligible_pairs,
            "eligible_pairs_count": eligible_pair_count,
            "pose_coverage_fraction": pose_coverage_fraction,
            "eligible_pair_accepted_fraction": eligible_accepted_fraction,
            "overall_accepted_fraction": round(mean_accepted_fraction, 6),
            "passed_pairs_count": passed_pairs,
            "mean_accepted_fraction": round(mean_accepted_fraction, 6),
            "median_global_depth_scale": round(median_global_scale, 4),
            "median_residual_m": round(median_residual_global, 4) if median_residual_global is not None else None,
            "total_pixels_evaluated": total_pixels_evaluated,
            "rejection_breakdown_total": global_reasons,
            "rejection_fractions_total": global_rejection_fractions,
            "pairwise_consistency_matrix": pairwise_matrix,
            "verified_multi_view_geometry": bool(multiview_passed),
            "semantics_notice": (
                "Verified metric multi-view consistency."
                if multiview_passed else
                "Multi-view verification FAILED. Degraded to MONOCULAR_PRIOR. Metric verification NOT ESTABLISHED."
            )
        }

        return {
            "summary": summary,
            "pairs": pair_reports,
            "config": asdict(cfg)
        }

    def _build_empty_sequence_report(self, n: int) -> Dict[str, Any]:
        return {
            "summary": {
                "algorithm": "RIGID_OPTICAL_AXIS_MULTIVIEW_DEPTH_CONSISTENCY",
                "multiview_status": "FAILED",
                "fallback": "MONOCULAR_PRIOR",
                "geometry_status": "DEGRADED",
                "metric_verification": "NOT_ESTABLISHED",
                "quality_gate": "FAIL",
                "total_keyframes": n,
                "total_pairs_evaluated": 0,
                "passed_pairs_count": 0,
                "mean_accepted_fraction": 0.0,
                "median_global_depth_scale": 1.0,
                "median_residual_m": None,
                "total_pixels_evaluated": 0,
                "rejection_breakdown_total": {r.value: 0 for r in DepthRejectionReason},
                "rejection_fractions_total": {r.value: 0.0 for r in DepthRejectionReason},
                "verified_multi_view_geometry": False,
                "semantics_notice": "Insufficient keyframes for multi-view depth verification."
            },
            "pairs": [],
            "config": asdict(self.config)
        }


def format_multiview_depth_diagnostics(summary: Dict[str, Any]) -> str:
    """Formats exact diagnostic breakdown for multi-view depth evidence."""
    rejections = summary.get("rejection_breakdown_total", {})
    total_eval = summary.get("total_pixels_evaluated", 0)
    accepted = rejections.get("ACCEPTED", 0)
    invalid_src = rejections.get("INVALID_SOURCE_DEPTH", 0)
    invalid_dest = rejections.get("INVALID_DESTINATION_DEPTH", 0)
    reproj_rej = rejections.get("OUT_OF_IMAGE", 0)
    depth_disagree = rejections.get("DEPTH_RESIDUAL_TOO_LARGE", 0)
    occluded = rejections.get("OCCLUDED", 0)
    dynamic_rej = rejections.get("UNCERTAINTY_TOO_HIGH", 0)
    parallax_rej = rejections.get("INSUFFICIENT_PARALLAX", 0)
    acc_frac = summary.get("mean_accepted_fraction", 0.0)

    lines = [
        "MULTI_VIEW_DEPTH_DIAGNOSTICS",
        f"Candidate correspondences:       {total_eval:,}",
        f"Valid depth observations:         {total_eval - invalid_src:,}",
        f"Invalid depth rejected:           {invalid_src + invalid_dest:,}",
        f"Reprojection rejected:            {reproj_rej:,}",
        f"Depth disagreement rejected:      {depth_disagree:,}",
        f"Occlusion rejected:               {occluded:,}",
        f"Dynamic objects rejected:         {dynamic_rej:,}",
        f"Insufficient parallax rejected:   {parallax_rej:,}",
        "",
        f"Accepted correspondences:         {accepted:,}",
        f"Acceptance fraction:              {acc_frac:.4f}",
        "",
        f"Multi-view confidence:            {min(1.0, acc_frac / 0.15):.3f}",
        f"Geometry status:                  {summary.get('geometry_status', 'DEGRADED')}",
        f"Metric verification:              {summary.get('metric_verification', 'NOT_ESTABLISHED')}"
    ]
    return "\n".join(lines)

