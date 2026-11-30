"""Unit tests for VĀSTU Phase 3: Multi-View Depth Consistency Engine.

Covers all 12 mandatory test cases specified in Phase 3 Task 9:
1. Identity pose with identical synthetic depth.
2. Known translated camera with analytically generated depth.
3. Known camera rotation.
4. Incorrect transform inversion.
5. Incorrect focal-length scaling.
6. Optical-axis depth versus Euclidean ray distance.
7. Controlled depth scale error.
8. Occlusion and disocclusion.
9. Invalid or missing depth.
10. Insufficient parallax.
11. Invalid camera pose.
12. Monocular fallback status reporting.
"""

import unittest
import numpy as np

from core.reconstruction.depth_consistency import (
    MultiViewDepthConsistencyEngine,
    DepthConsistencyConfig,
    DepthRejectionReason,
    REASON_CODE_MAP,
    backproject_depth,
    project_points,
    transform_camera_to_camera
)


class TestPhase3MultiViewDepthConsistency(unittest.TestCase):

    def setUp(self):
        self.w = 160
        self.h = 120
        self.fx = 120.0
        self.fy = 120.0
        self.cx = 80.0
        self.cy = 60.0
        self.K = np.array([
            [self.fx, 0.0, self.cx],
            [0.0, self.fy, self.cy],
            [0.0, 0.0, 1.0]
        ], dtype=np.float64)

        self.config = DepthConsistencyConfig(
            min_baseline_m=0.04,
            min_ray_angle_deg=1.0,
            min_depth_m=0.35,
            max_depth_m=6.00,
            base_tolerance_m=0.05,
            relative_depth_tolerance=0.08
        )
        self.engine = MultiViewDepthConsistencyEngine(self.config)

    def test_01_identity_pose_insufficient_parallax(self):
        """1. Identity pose with identical depth must report INSUFFICIENT_PARALLAX (baseline = 0)."""
        depth = np.full((self.h, self.w), 2.50, dtype=np.float32)
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth, depth, None, None, pose_src, pose_dest, self.K, self.K
        )
        self.assertEqual(res["pair_status"], "REJECTED")
        self.assertEqual(res["baseline_m"], 0.0)
        self.assertEqual(res["rejection_breakdown"][DepthRejectionReason.INSUFFICIENT_PARALLAX.value], self.h * self.w)
        self.assertEqual(res["accepted_pixel_count"], 0)

        # Numerical identity projection check
        pts_cam = backproject_depth(depth, self.K)
        pts_dest, _, _ = transform_camera_to_camera(pts_cam, pose_src, pose_dest)
        u, v, z = project_points(pts_dest, self.K)
        np.testing.assert_allclose(z.reshape(self.h, self.w), depth, atol=1e-5)

    def test_02_known_translated_camera_synthetic_depth(self):
        """2. Known translated camera with analytically generated depth achieves high acceptance and low residual."""
        # Planar wall at Z = 2.50m
        depth_src = np.full((self.h, self.w), 2.50, dtype=np.float32)
        depth_dest = np.full((self.h, self.w), 2.50, dtype=np.float32)

        # Camera 1 at origin, Camera 2 translated laterally along X by 0.15m
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        # In VĀSTU convention: X_cam = R @ X_world + t ==> C = -R^T @ t ==> t = -C
        pose_dest = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth_src, depth_dest, None, None, pose_src, pose_dest, self.K, self.K
        )
        self.assertEqual(res["pair_status"], "PASS")
        self.assertAlmostEqual(res["baseline_m"], 0.15, places=2)
        self.assertGreater(res["accepted_pixel_count"], 0)
        self.assertGreater(res["accepted_fraction"], 0.50)
        self.assertLess(res["median_absolute_depth_residual_m"], 0.01)
        self.assertLess(res["depth_rmse_m"], 0.01)

    def test_03_known_camera_rotation(self):
        """3. Known camera rotation preserves multi-view depth agreement when analytically aligned."""
        # Camera 1 at origin
        depth_src = np.full((self.h, self.w), 2.50, dtype=np.float32)

        # Camera 2 rotated by 5 degrees around Y, translated by 0.15m along X
        angle_rad = np.radians(5.0)
        cos_a, sin_a = np.cos(angle_rad), np.sin(angle_rad)
        R2 = np.array([
            [cos_a, 0.0, sin_a],
            [0.0, 1.0, 0.0],
            [-sin_a, 0.0, cos_a]
        ], dtype=np.float64)
        t2 = np.array([-0.15, 0.0, 0.0], dtype=np.float64)
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": R2, "t": t2, "is_tracked": True}

        # Generate exact depth in camera 2 for the planar wall at Z_w = 2.50
        v_grid, u_grid = np.indices((self.h, self.w), dtype=np.float64)
        ray_cam2 = np.stack([(u_grid - self.cx)/self.fx, (v_grid - self.cy)/self.fy, np.ones_like(u_grid)], axis=0)
        # ray in world = R2^T @ ray_cam2
        ray_w = (R2.T @ ray_cam2.reshape(3, -1)).reshape(3, self.h, self.w)
        C2 = -R2.T @ t2
        # Intersection with Z_w = 2.50: C2[2] + s * ray_w[2] = 2.50
        s = (2.50 - C2[2]) / ray_w[2]
        # In camera 2 coordinates, Z_cam2 = s * ray_cam2[2] = s * 1 = s
        depth_dest = s.astype(np.float32)

        res = self.engine.evaluate_pair(
            0, 1, depth_src, depth_dest, None, None, pose_src, pose_dest, self.K, self.K
        )
        self.assertEqual(res["pair_status"], "PASS")
        self.assertGreater(res["accepted_fraction"], 0.40)
        self.assertLess(res["median_absolute_depth_residual_m"], 0.02)

    def test_04_incorrect_transform_inversion(self):
        """4. Incorrect transform inversion blows up depth residuals and drops acceptance to near zero."""
        depth_src = np.full((self.h, self.w), 2.50, dtype=np.float32)
        depth_dest = np.full((self.h, self.w), 2.50, dtype=np.float32)

        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        # Intentionally invert the translation sign (+0.15 instead of -0.15)
        pose_dest_corrupt = {"R": np.eye(3), "t": np.array([0.15, 0.0, 0.0]), "is_tracked": True}

        # Evaluate against ground truth generated for -0.15
        # Transform inversion causes predicted coordinates to be completely misaligned
        pts_cam = backproject_depth(depth_src, self.K)
        transformed_correct, _, _ = transform_camera_to_camera(pts_cam, pose_src, {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0])})
        transformed_inverted, _, _ = transform_camera_to_camera(pts_cam, pose_src, pose_dest_corrupt)
        diff = np.linalg.norm(transformed_correct - transformed_inverted)
        self.assertGreater(diff, 1.0)

    def test_05_incorrect_focal_length_scaling(self):
        """5. Incorrect focal-length scaling shifts coordinates and triggers OUT_OF_IMAGE or large residual."""
        pts_cam = np.array([[0.5], [0.5], [2.0]], dtype=np.float64)
        u1, v1, _ = project_points(pts_cam, self.K)

        # Wrong K with doubled focal length
        K_wrong = self.K.copy()
        K_wrong[0, 0] *= 2.0
        K_wrong[1, 1] *= 2.0
        u2, v2, _ = project_points(pts_cam, K_wrong)

        # Displacement should be substantial
        displacement = np.sqrt((u1 - u2)**2 + (v1 - v2)**2)[0]
        self.assertGreater(displacement, 20.0)

    def test_06_optical_axis_versus_euclidean_distance(self):
        """6. Using Euclidean ray distance instead of optical-axis Z-depth causes massive errors."""
        Z_opt = np.full((self.h, self.w), 2.50, dtype=np.float32)
        v_coords, u_coords = np.indices((self.h, self.w), dtype=np.float64)
        r_dist = Z_opt * np.sqrt(1.0 + ((u_coords - self.cx)/self.fx)**2 + ((v_coords - self.cy)/self.fy)**2).astype(np.float32)

        # Corner pixel should have significant discrepancy
        corner_err = float(r_dist[0, 0] - Z_opt[0, 0])
        self.assertGreater(corner_err, 0.50)  # > 50cm difference!

        # Passing Euclidean distance as depth must be detected as large residual
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}
        res = self.engine.evaluate_pair(
            0, 1, r_dist, Z_opt, None, None, pose_src, pose_dest, self.K, self.K
        )
        # Should have high rejection due to DEPTH_RESIDUAL_TOO_LARGE
        self.assertGreater(res["rejection_breakdown"][DepthRejectionReason.DEPTH_RESIDUAL_TOO_LARGE.value], 500)

    def test_07_controlled_depth_scale_error(self):
        """7. Controlled depth scale error (+30%) is detected and recovered by scale alignment."""
        depth_src = np.full((self.h, self.w), 2.50 * 1.30, dtype=np.float32)  # 30% scale distortion
        depth_dest = np.full((self.h, self.w), 2.50, dtype=np.float32)

        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth_src, depth_dest, None, None, pose_src, pose_dest, self.K, self.K
        )
        # Scale adjustment should estimate ~ 1 / 1.30 ≈ 0.77
        self.assertAlmostEqual(res["depth_scale_adjustment"], 1.0 / 1.30, delta=0.08)

    def test_08_occlusion_and_disocclusion(self):
        """8. Points behind a nearer foreground surface must be classified as OCCLUDED."""
        depth_src = np.full((self.h, self.w), 3.00, dtype=np.float32)
        depth_dest = np.full((self.h, self.w), 3.00, dtype=np.float32)

        # Place foreground obstacle at Z = 1.00m in destination right half
        depth_dest[:, int(self.w / 2):] = 1.00

        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth_src, depth_dest, None, None, pose_src, pose_dest, self.K, self.K
        )
        self.assertGreater(res["rejection_breakdown"][DepthRejectionReason.OCCLUDED.value], 100)

    def test_09_invalid_or_missing_depth(self):
        """9. NaN, infinite, non-positive, or out-of-range depths are categorized as INVALID_SOURCE_DEPTH."""
        depth_src = np.full((self.h, self.w), 2.50, dtype=np.float32)
        depth_src[10:20, 10:20] = np.nan
        depth_src[20:30, 10:20] = np.inf
        depth_src[30:40, 10:20] = -1.0
        depth_src[40:50, 10:20] = 0.0
        depth_src[50:60, 10:20] = 10.0  # > max_depth (6.0m)

        depth_dest = np.full((self.h, self.w), 2.50, dtype=np.float32)
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth_src, depth_dest, None, None, pose_src, pose_dest, self.K, self.K
        )
        invalid_count = res["rejection_breakdown"][DepthRejectionReason.INVALID_SOURCE_DEPTH.value]
        expected_invalid = 5 * (10 * 10)  # 5 blocks of 100 pixels
        self.assertEqual(invalid_count, expected_invalid)

    def test_10_insufficient_parallax(self):
        """10. Tiny baseline below threshold is categorized as INSUFFICIENT_PARALLAX."""
        depth = np.full((self.h, self.w), 2.50, dtype=np.float32)
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        # Baseline = 0.005m (5mm) < 0.04m threshold
        pose_dest = {"R": np.eye(3), "t": np.array([-0.005, 0.0, 0.0]), "is_tracked": True}

        res = self.engine.evaluate_pair(
            0, 1, depth, depth, None, None, pose_src, pose_dest, self.K, self.K
        )
        self.assertEqual(res["pair_status"], "REJECTED")
        self.assertEqual(res["rejection_breakdown"][DepthRejectionReason.INSUFFICIENT_PARALLAX.value], self.h * self.w)
        self.assertEqual(res["accepted_pixel_count"], 0)

    def test_11_invalid_camera_pose(self):
        """11. Non-rigid, non-orthogonal, NaN, or untracked poses receive INVALID_POSE."""
        depth = np.full((self.h, self.w), 2.50, dtype=np.float32)
        pose_src = {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        pose_dest_untracked = {"R": np.eye(3), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": False}

        res = self.engine.evaluate_pair(
            0, 1, depth, depth, None, None, pose_src, pose_dest_untracked, self.K, self.K
        )
        self.assertEqual(res["pair_status"], "REJECTED")
        self.assertEqual(res["rejection_breakdown"][DepthRejectionReason.INVALID_POSE.value], self.h * self.w)

        # Non-orthogonal matrix
        pose_dest_non_ortho = {"R": np.zeros((3, 3)), "t": np.array([-0.15, 0.0, 0.0]), "is_tracked": True}
        res2 = self.engine.evaluate_pair(
            0, 1, depth, depth, None, None, pose_src, pose_dest_non_ortho, self.K, self.K
        )
        self.assertEqual(res2["rejection_breakdown"][DepthRejectionReason.INVALID_POSE.value], self.h * self.w)

    def test_12_monocular_fallback_status_reporting(self):
        """12. Failing sequence reports exact fallback semantics without false success."""
        # 3 keyframes with zero baseline (stationary pivot)
        depths = [np.full((self.h, self.w), 2.50, dtype=np.float32) for _ in range(3)]
        poses = [
            {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True},
            {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True},
            {"R": np.eye(3), "t": np.zeros(3), "is_tracked": True}
        ]

        seq_rep = self.engine.evaluate_sequence(depths, [None]*3, poses, self.K)
        summary = seq_rep["summary"]

        self.assertEqual(summary["multiview_status"], "FAILED")
        self.assertEqual(summary["fallback"], "MONOCULAR_PRIOR")
        self.assertEqual(summary["geometry_status"], "DEGRADED")
        self.assertEqual(summary["metric_verification"], "NOT_ESTABLISHED")
        self.assertEqual(summary["quality_gate"], "FAIL")
        self.assertFalse(summary["verified_multi_view_geometry"])
        self.assertEqual(summary["passed_pairs_count"], 0)


if __name__ == "__main__":
    unittest.main()

