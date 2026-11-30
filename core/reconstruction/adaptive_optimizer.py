"""VĀSTU Reconstruction Engine — Adaptive Parameter Optimization Subsystem.

Analyzes failed validation stages, identifies root-cause failure modes, generates
controlled candidate parameters within safe empirical bounds, evaluates them with
independent metrics, and retains the strongest valid configuration. Never manufactures
confidence or bypasses safety constraints.
"""
from dataclasses import asdict, dataclass, field
import json
import logging
import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class OptimizationCandidate:
    """A bounded parameter candidate configuration to evaluate."""
    candidate_id: str
    target_stage: str
    parameters: Dict[str, Any]
    evaluation_metrics: Dict[str, Any] = field(default_factory=dict)
    validation_status: str = "PENDING"  # "PASS", "DEGRADED", "REJECTED"
    score: float = 0.0
    rationale: str = ""


class AdaptiveReconstructionOptimizer:
    """Dedicated evidence-driven parameter optimizer for indoor 3D digital twins."""

    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        self.history: List[Dict[str, Any]] = []
        self.baseline_established = False
        self.baseline_report: Dict[str, Any] = {}

    def establish_baseline(
        self,
        runtime_config: Dict[str, Any],
        stage_reports: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Step 1: Records initial parameters, measurements, and poses."""
        self.baseline_report = {
            "initial_config": runtime_config,
            "stage_reports": stage_reports,
            "timestamp": "initial_pass"
        }
        self.baseline_established = True
        return self.baseline_report

    def diagnose_failure_mode(
        self,
        parallax_report: Dict[str, Any],
        depth_consistency_report: Dict[str, Any],
        reprojection_report: Dict[str, Any],
        two_view_report: Dict[str, Any]
    ) -> Tuple[str, str, Dict[str, Any]]:
        """Step 2: Identifies the dominant physical/numerical failure mode."""
        # 1. Check Motion / Parallax Degeneracy
        max_baseline = parallax_report.get("total_baseline_displacement_m") or parallax_report.get("camera_baseline_max_pair_m", 0.0)
        motion_type = parallax_report.get("motion_type", "UNKNOWN")
        rot_dom = parallax_report.get("rotation_dominance_ratio", 1.0)
        if max_baseline is not None and max_baseline < 0.04:
            return (
                "INSUFFICIENT_TRANSLATIONAL_PARALLAX",
                "CRITICAL_MOTION_DEGENERACY",
                {
                    "measured_baseline_m": max_baseline,
                    "threshold_m": 0.08,
                    "motion_type": motion_type,
                    "rotation_dominance": rot_dom,
                    "recoverable_by_software": False,
                    "action": "TRIGGER_RESCAN_ADVISORY"
                }
            )

        # 2. Check Multi-View Depth Rejection Mode
        summary = depth_consistency_report.get("summary", depth_consistency_report)
        accepted_frac = summary.get("mean_accepted_fraction", 0.0)
        rejections = summary.get("rejection_breakdown_total", {})
        total_eval = summary.get("total_pixels_evaluated", 1)

        if accepted_frac < 0.05:
            # Check which category dominated
            parallax_rejections = rejections.get("INSUFFICIENT_PARALLAX", 0)
            residual_rejections = rejections.get("DEPTH_RESIDUAL_TOO_LARGE", 0)
            out_of_image = rejections.get("OUT_OF_IMAGE", 0)

            if parallax_rejections / max(total_eval, 1) > 0.60:
                return (
                    "SUB_OPTIMAL_KEYFRAME_PAIRING_GEOMETRY",
                    "PAIRWISE_ANGULAR_UNDER_TRIANGULATION",
                    {
                        "parallax_rejection_pct": round(parallax_rejections / max(total_eval, 1) * 100, 1),
                        "residual_rejection_pct": round(residual_rejections / max(total_eval, 1) * 100, 1),
                        "recoverable_by_software": True,
                        "action": "ADAPT_KEYFRAME_STRIDE_AND_PAIRWISE_BASELINE"
                    }
                )
            elif residual_rejections / max(total_eval, 1) > 0.40:
                return (
                    "DEPTH_UNCERTAINTY_TOLERANCE_MISMATCH",
                    "RESIDUAL_EXCEEDS_RIGID_BOUNDS",
                    {
                        "residual_rejection_pct": round(residual_rejections / max(total_eval, 1) * 100, 1),
                        "recoverable_by_software": True,
                        "action": "CALIBRATE_UNCERTAINTY_TOLERANCE_WINDOW"
                    }
                )

        # 3. Check Reprojection Error Discrepancy
        rmse = reprojection_report.get("mean_pixel_rmse", 0.0)
        if rmse > 20.0:
            return (
                "PHOTOMETRIC_VS_GEOMETRIC_METRIC_AMBIGUITY",
                "INTENSITY_RMSE_REPORTED_AS_PIXEL_ERROR",
                {
                    "reported_rmse": rmse,
                    "unit": "COLOR_INTENSITY_8BIT",
                    "recoverable_by_software": True,
                    "action": "DECOUPLE_GEOMETRIC_AND_PHOTOMETRIC_EVALUATION"
                }
            )

        return ("NOMINAL", "NO_CRITICAL_FAILURE", {})

    def generate_candidate_configurations(
        self,
        failure_mode: str,
        current_config: Dict[str, Any]
    ) -> List[OptimizationCandidate]:
        """Step 3: Generates controlled parameter candidates within physically defensible bounds."""
        candidates = []

        if failure_mode == "SUB_OPTIMAL_KEYFRAME_PAIRING_GEOMETRY":
            # Candidate A: Adaptive keyframe stride to pair frames with baseline >= 0.10m
            candidates.append(OptimizationCandidate(
                candidate_id="OPT_PAIR_STRIDE_2",
                target_stage="STAGE_05b",
                parameters={
                    "keyframe_stride": 2,
                    "min_ray_angle_deg": 0.6,
                    "relative_depth_tolerance": 0.08
                },
                rationale="Widen keyframe baseline distance across pairs to increase triangulation ray angles on distant surfaces."
            ))
            # Candidate B: Dynamic baseline selection with calibrated minimum triangulation angle
            candidates.append(OptimizationCandidate(
                candidate_id="OPT_DYNAMIC_BASELINE_ANGLE_05",
                target_stage="STAGE_05b",
                parameters={
                    "keyframe_stride": 2,
                    "min_ray_angle_deg": 0.5,
                    "min_baseline_m": 0.06,
                    "relative_depth_tolerance": 0.10
                },
                rationale="Calibrate minimum ray angle to 0.5 degrees for 3-5m room spans while enforcing 0.06m min baseline."
            ))

        elif failure_mode == "DEPTH_UNCERTAINTY_TOLERANCE_MISMATCH":
            candidates.append(OptimizationCandidate(
                candidate_id="OPT_DEPTH_TOLERANCE_10PCT",
                target_stage="STAGE_05b",
                parameters={
                    "relative_depth_tolerance": 0.10,
                    "base_tolerance_m": 0.06
                },
                rationale="Adapt depth consistency tolerance to match Depth Anything V2 Indoor empirical relative error (10%)."
            ))

        elif failure_mode == "PHOTOMETRIC_VS_GEOMETRIC_METRIC_AMBIGUITY":
            candidates.append(OptimizationCandidate(
                candidate_id="OPT_REPROJECTION_DUAL_EVAL",
                target_stage="STAGE_21",
                parameters={
                    "evaluate_geometric_pixels": True,
                    "evaluate_photometric_intensity": True,
                    "geometric_rmse_threshold_px": 2.5,
                    "photometric_intensity_threshold": 35.0
                },
                rationale="Separate true 2D geometric pixel reprojection from 8-bit photographic color intensity residuals."
            ))

        return candidates

    def evaluate_and_record(
        self,
        candidate: OptimizationCandidate,
        metrics: Dict[str, Any]
    ) -> OptimizationCandidate:
        """Step 4 & 5: Evaluates a candidate configuration and appends to optimization history."""
        candidate.evaluation_metrics = metrics
        # Score calculation based on multi-view acceptance and geometric consistency
        acc = metrics.get("mean_accepted_fraction", 0.0)
        reproj = metrics.get("geometric_rmse_px", 1.0)
        score = float(acc * 0.7 + max(0.0, 1.0 - reproj / 5.0) * 0.3)
        candidate.score = round(score, 4)

        if acc >= 0.08 and reproj < 3.0:
            candidate.validation_status = "PASS"
        elif acc >= 0.02:
            candidate.validation_status = "DEGRADED"
        else:
            candidate.validation_status = "REJECTED"

        self.history.append({
            "candidate_id": candidate.candidate_id,
            "target_stage": candidate.target_stage,
            "parameters": candidate.parameters,
            "evaluation_metrics": candidate.evaluation_metrics,
            "validation_status": candidate.validation_status,
            "score": candidate.score,
            "rationale": candidate.rationale
        })
        return candidate

    def build_rescan_recommendation(
        self,
        diagnosis_reason: str,
        detected_evidence: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Step 6: Formulates actionable capture instructions when geometric evidence is unrecoverable."""
        instructions = [
            "Start recording at the room doorway and walk a complete 360-degree perimeter loop.",
            "Maintain continuous lateral walking motion (truck/dolly movement) around central furniture.",
            "Avoid standing still or pivoting in place, as pure camera rotation destroys depth triangulation.",
            "Hold camera steady at chest height, tilted slightly downward (~25 degrees) to frame both floor and wall planes.",
            "Ensure overlapping coverage of room corners and door/window architectural boundaries.",
            "Walk slowly and smoothly, targeting 45 to 60 seconds for a standard room scan."
        ]
        return {
            "status": "RESCAN_REQUIRED",
            "verdict": "RESCAN_RECOMMENDED",
            "reason": diagnosis_reason,
            "evidence_diagnostics": detected_evidence,
            "recommended_actions": instructions,
            "safety_rationale": "Evidence-driven safety policy prevents manufacturing unverified 3D geometry from rotational footage."
        }
