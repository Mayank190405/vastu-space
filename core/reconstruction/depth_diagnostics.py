"""VĀSTU — Multi-View Depth Consistency Diagnostics Engine.

Exports all Phase 3 required audit deliverables:
1. depth_model_metadata.json
2. depth_consistency_summary.json
3. depth_pairwise_metrics.csv
4. depth_rejection_reasons.json
5. depth_alignment_parameters.json
6. depth_overlays/ (reprojection visual verification)
7. depth_residual_heatmaps/ (metric residual heatmaps)
8. accepted_depth_masks/ (binary verified depth masks)
9. rejected_depth_masks/ (12-category color-coded categorical masks)
"""

import csv
import json
import os
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from core.reconstruction.depth_consistency import (
    DepthRejectionReason,
    REASON_CODE_MAP,
    CODE_TO_REASON,
    backproject_depth,
    transform_camera_to_camera,
    project_points
)


# Distinct 12-class BGR color palette for categorical rejection mask visualization
CATEGORY_COLOR_PALETTE_BGR = {
    DepthRejectionReason.ACCEPTED: (0, 220, 0),                  # Vibrant Green
    DepthRejectionReason.INVALID_SOURCE_DEPTH: (80, 80, 80),     # Dark Gray
    DepthRejectionReason.INVALID_DESTINATION_DEPTH: (140, 140, 140), # Medium Gray
    DepthRejectionReason.INVALID_POSE: (0, 0, 180),             # Deep Red
    DepthRejectionReason.BEHIND_CAMERA: (180, 0, 180),          # Purple
    DepthRejectionReason.OUT_OF_IMAGE: (200, 200, 0),           # Cyan
    DepthRejectionReason.OCCLUDED: (0, 140, 255),               # Orange
    DepthRejectionReason.INSUFFICIENT_OVERLAP: (180, 180, 0),   # Olive
    DepthRejectionReason.INSUFFICIENT_PARALLAX: (255, 200, 0),  # Sky Blue
    DepthRejectionReason.DEPTH_RESIDUAL_TOO_LARGE: (0, 0, 255), # Bright Red
    DepthRejectionReason.UNCERTAINTY_TOO_HIGH: (128, 0, 128),   # Indigo
    DepthRejectionReason.OTHER: (50, 50, 50),                   # Near Black
}


def export_depth_model_metadata(
    output_dir: str,
    metadata: Dict[str, Any]
) -> str:
    """Exports depth_model_metadata.json."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "depth_model_metadata.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
    return out_path


def export_depth_consistency_summary(
    output_dir: str,
    summary: Dict[str, Any]
) -> str:
    """Exports depth_consistency_summary.json."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "depth_consistency_summary.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return out_path


def export_depth_pairwise_metrics_csv(
    output_dir: str,
    pair_reports: List[Dict[str, Any]]
) -> str:
    """Exports depth_pairwise_metrics.csv containing per-pair statistics."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "depth_pairwise_metrics.csv")

    fieldnames = [
        "source_frame_id",
        "destination_frame_id",
        "pair_status",
        "baseline_m",
        "triangulation_angle_deg",
        "candidate_pixel_count",
        "accepted_pixel_count",
        "accepted_fraction",
        "overlap_ratio",
        "median_absolute_depth_residual_m",
        "p90_absolute_depth_residual_m",
        "depth_rmse_m",
        "depth_bias_m",
        "pose_confidence",
        "depth_scale_adjustment",
        "scale_fitting_inliers",
    ]
    # Add count for each of the 12 reasons
    for reason in DepthRejectionReason:
        fieldnames.append(f"count_{reason.value}")

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in pair_reports:
            row = {
                "source_frame_id": p.get("source_frame_id"),
                "destination_frame_id": p.get("destination_frame_id"),
                "pair_status": p.get("pair_status"),
                "baseline_m": p.get("baseline_m"),
                "triangulation_angle_deg": p.get("triangulation_angle_deg"),
                "candidate_pixel_count": p.get("candidate_pixel_count"),
                "accepted_pixel_count": p.get("accepted_pixel_count"),
                "accepted_fraction": p.get("accepted_fraction"),
                "overlap_ratio": p.get("overlap_ratio"),
                "median_absolute_depth_residual_m": p.get("median_absolute_depth_residual_m"),
                "p90_absolute_depth_residual_m": p.get("p90_absolute_depth_residual_m"),
                "depth_rmse_m": p.get("depth_rmse_m"),
                "depth_bias_m": p.get("depth_bias_m"),
                "pose_confidence": p.get("pose_confidence"),
                "depth_scale_adjustment": p.get("depth_scale_adjustment"),
                "scale_fitting_inliers": p.get("scale_fitting_inliers"),
            }
            breakdown = p.get("rejection_breakdown", {})
            for reason in DepthRejectionReason:
                row[f"count_{reason.value}"] = breakdown.get(reason.value, 0)
            writer.writerow(row)

    return out_path


def export_depth_rejection_reasons(
    output_dir: str,
    sequence_report: Dict[str, Any]
) -> str:
    """Exports depth_rejection_reasons.json with comprehensive breakdown."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "depth_rejection_reasons.json")

    summary = sequence_report.get("summary", {})
    pairs = sequence_report.get("pairs", [])

    data = {
        "accounting_semantics": "exhaustive_single_category_partition_sum_equals_denominator",
        "total_pixels_evaluated": summary.get("total_pixels_evaluated", 0),
        "global_rejection_breakdown": summary.get("rejection_breakdown_total", {}),
        "global_rejection_fractions": summary.get("rejection_fractions_total", {}),
        "per_pair_rejection_summary": [
            {
                "source": p.get("source_frame_id"),
                "destination": p.get("destination_frame_id"),
                "candidates": p.get("candidate_pixel_count"),
                "accepted": p.get("accepted_pixel_count"),
                "accepted_fraction": p.get("accepted_fraction"),
                "breakdown": p.get("rejection_breakdown", {})
            }
            for p in pairs
        ]
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return out_path


def export_depth_alignment_parameters(
    output_dir: str,
    sequence_report: Dict[str, Any]
) -> str:
    """Exports depth_alignment_parameters.json documenting scale model fits."""
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, "depth_alignment_parameters.json")

    summary = sequence_report.get("summary", {})
    pairs = sequence_report.get("pairs", [])

    pair_alignments = [
        {
            "pair": f"{p.get('source_frame_id'):02d}->{p.get('destination_frame_id'):02d}",
            "fitted_scale": p.get("depth_scale_adjustment"),
            "scale_inlier_correspondences": p.get("scale_fitting_inliers"),
            "residual_rmse_m": p.get("depth_rmse_m"),
            "residual_bias_m": p.get("depth_bias_m")
        }
        for p in pairs
    ]

    data = {
        "model": "constrained_multi_view_relative_scale",
        "scale_equation": "z_corrected = scale * z_predicted",
        "scale_constraints": [0.70, 1.30],
        "independent_metric_ground_truth": False,
        "semantics_warning": "Scale fit adjusts relative inter-frame scaling; does not repair missing camera parallax or establish absolute ground truth.",
        "global_median_scale": summary.get("median_global_depth_scale", 1.0),
        "pair_alignments": pair_alignments
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return out_path


def render_residual_heatmap(
    signed_residuals: np.ndarray,
    valid_mask: np.ndarray,
    max_error_m: float = 0.50
) -> np.ndarray:
    """Renders a metric depth residual heatmap with colormap and colorbar legend."""
    h, w = signed_residuals.shape[:2]
    abs_res = np.nan_to_num(np.abs(signed_residuals), nan=0.0, posinf=max_error_m, neginf=0.0)

    # Normalize absolute residual to [0, 255]
    norm_val = np.clip(abs_res / max(max_error_m, 1e-4), 0.0, 1.0) * 255.0
    norm_img = norm_val.astype(np.uint8)

    # Apply TURBO colormap
    heatmap = cv2.applyColorMap(norm_img, cv2.COLORMAP_TURBO)
    # Mask invalid regions to dark gray
    heatmap[~valid_mask] = (40, 40, 40)

    # Add legend / overlay text
    cv2.putText(heatmap, f"Max Metric Residual: +/-{max_error_m:.2f}m", (15, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)
    return heatmap


def render_categorical_rejection_mask(
    reason_map: np.ndarray
) -> np.ndarray:
    """Renders color-coded 12-category categorical rejection mask."""
    h, w = reason_map.shape[:2]
    out_bgr = np.zeros((h, w, 3), dtype=np.uint8)

    for reason, bgr in CATEGORY_COLOR_PALETTE_BGR.items():
        code = REASON_CODE_MAP[reason]
        mask = (reason_map == code)
        out_bgr[mask] = bgr

    return out_bgr


def render_reprojection_overlay(
    dest_frame_bgr: np.ndarray,
    pts_cam_src: np.ndarray,
    pose_src: Dict[str, Any],
    pose_dest: Dict[str, Any],
    K_dest: np.ndarray,
    accepted_mask: np.ndarray,
    subsample: int = 12
) -> np.ndarray:
    """Renders reprojection overlay of source points onto destination image."""
    h, w = dest_frame_bgr.shape[:2]
    overlay = dest_frame_bgr.copy()

    pts_cam_dest, _, _ = transform_camera_to_camera(pts_cam_src, pose_src, pose_dest)
    u_dest, v_dest, z_dest = project_points(pts_cam_dest, K_dest)

    u_grid = u_dest.reshape(accepted_mask.shape)
    v_grid = v_dest.reshape(accepted_mask.shape)
    z_grid = z_dest.reshape(accepted_mask.shape)

    h_src, w_src = accepted_mask.shape

    # Draw subsampled points
    for r in range(0, h_src, subsample):
        for c in range(0, w_src, subsample):
            if z_grid[r, c] <= 0:
                continue
            u = int(round(u_grid[r, c]))
            v = int(round(v_grid[r, c]))
            if 0 <= u < w and 0 <= v < h:
                is_acc = accepted_mask[r, c]
                color = (0, 255, 0) if is_acc else (0, 0, 220)  # Green if accepted, red if rejected
                cv2.circle(overlay, (u, v), 2, color, -1)

    alpha = 0.75
    return cv2.addWeighted(overlay, alpha, dest_frame_bgr, 1.0 - alpha, 0)


def export_all_depth_diagnostics(
    output_dir: str,
    frames: List[np.ndarray],
    depths: List[np.ndarray],
    confidences: List[Optional[np.ndarray]],
    poses: List[Dict[str, Any]],
    K: np.ndarray,
    sequence_report: Dict[str, Any],
    depth_model_metadata: Dict[str, Any]
) -> Dict[str, str]:
    """Coordinates generation and export of all Phase 3 required deliverables."""
    os.makedirs(output_dir, exist_ok=True)

    overlays_dir = os.path.join(output_dir, "depth_overlays")
    heatmaps_dir = os.path.join(output_dir, "depth_residual_heatmaps")
    accepted_dir = os.path.join(output_dir, "accepted_depth_masks")
    rejected_dir = os.path.join(output_dir, "rejected_depth_masks")

    for d in (overlays_dir, heatmaps_dir, accepted_dir, rejected_dir):
        os.makedirs(d, exist_ok=True)

    summary = sequence_report.get("summary", {})
    pairs = sequence_report.get("pairs", [])

    # 1. Export JSON & CSV deliverables
    meta_path = export_depth_model_metadata(output_dir, depth_model_metadata)
    summary_path = export_depth_consistency_summary(output_dir, summary)
    csv_path = export_depth_pairwise_metrics_csv(output_dir, pairs)
    reasons_path = export_depth_rejection_reasons(output_dir, sequence_report)
    align_path = export_depth_alignment_parameters(output_dir, sequence_report)

    # 2. Export per-pair visual deliverables (for top informative pairs up to 10)
    rendered_pairs = 0
    for p in pairs:
        src = p["source_frame_id"]
        dest = p["destination_frame_id"]
        reason_map = p.get("reason_map")
        residuals = p.get("signed_residuals")

        if reason_map is None or residuals is None:
            continue

        pair_tag = f"pair_s{src:02d}_d{dest:02d}"

        # Accepted binary mask
        acc_mask = (reason_map == REASON_CODE_MAP[DepthRejectionReason.ACCEPTED])
        acc_mask_img = (acc_mask.astype(np.uint8) * 255)
        cv2.imwrite(os.path.join(accepted_dir, f"{pair_tag}_accepted.png"), acc_mask_img)

        # Categorical rejection mask
        cat_img = render_categorical_rejection_mask(reason_map)
        cv2.imwrite(os.path.join(rejected_dir, f"{pair_tag}_rejection_reasons.png"), cat_img)

        # Residual heatmap
        valid_res = np.isfinite(residuals)
        heatmap_img = render_residual_heatmap(residuals, valid_res, max_error_m=0.50)
        cv2.imwrite(os.path.join(heatmaps_dir, f"{pair_tag}_residual_heatmap.png"), heatmap_img)

        # Reprojection overlay
        if src < len(frames) and dest < len(frames) and poses[src] is not None and poses[dest] is not None:
            pts_cam_src = backproject_depth(depths[src], K)
            overlay_img = render_reprojection_overlay(
                frames[dest], pts_cam_src, poses[src], poses[dest], K, acc_mask, subsample=12
            )
            cv2.imwrite(os.path.join(overlays_dir, f"{pair_tag}_reprojection_overlay.jpg"), overlay_img)

        rendered_pairs += 1
        if rendered_pairs >= 12:
            break

    return {
        "depth_model_metadata": meta_path,
        "depth_consistency_summary": summary_path,
        "depth_pairwise_metrics": csv_path,
        "depth_rejection_reasons": reasons_path,
        "depth_alignment_parameters": align_path,
        "depth_overlays_dir": overlays_dir,
        "depth_residual_heatmaps_dir": heatmaps_dir,
        "accepted_depth_masks_dir": accepted_dir,
        "rejected_depth_masks_dir": rejected_dir
    }
