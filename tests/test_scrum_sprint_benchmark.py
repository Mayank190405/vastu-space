"""VĀSTU Reconstruction Engine — Scrum Sprint 1-3 Regression Benchmark Test Suite.

Verifies:
1. EPIC 01 (Camera Tracking): Frame 3 -> Frame 4 PnP validation, sequential recovery across 16 frames.
2. EPIC 02 (Calibration Integrity): Runtime configuration matches calibrated epipolar intrinsics.
3. EPIC 03 (Multi-View Consistency): Three-tier accounting, zero INVALID_POSE, and verified acceptance.
"""

import os
import unittest
import numpy as np
import cv2
import json

from core.reconstruction.tracking_reasoner import TrackingReasoner
from core.reconstruction.safety import ReconstructionPolicy
from core.reconstruction.runtime_config import generate_calibration_variables
from core.reconstruction.depth_consistency import MultiViewDepthConsistencyEngine, DepthConsistencyConfig

BASELINE_DIR = "uploads/scratch/30faba32-ccae-5b74-815f-6f91bd41dadc/attempts/attempt-260194317/result"


class TestScrumSprintBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.isdir(BASELINE_DIR):
            raise unittest.SkipTest(f"Baseline directory not found: {BASELINE_DIR}")
        
        cls.frames = [cv2.imread(f"{BASELINE_DIR}/01_keyframes/frame_{i:02d}.png") for i in range(16)]
        cls.depths = [np.load(f"{BASELINE_DIR}/05_depth/depth_{i:02d}.npy") for i in range(16)]
        
        with open(f"{BASELINE_DIR}/02_calibration/camera_calibration.json") as f:
            cls.calib = json.load(f)
        cls.K = np.array(cls.calib["intrinsic_matrix_K"])

    def test_epic01_story1_1_frame3_to_frame4_tracking(self):
        """STORY 1.1: Frame 3 -> Frame 4 PnP must succeed and not be rejected by raw heldout noise."""
        policy = ReconstructionPolicy()
        tracker = TrackingReasoner(policy, max_anchors=6)
        
        sift = cv2.SIFT_create(nfeatures=4000)
        kp3, des3 = sift.detectAndCompute(cv2.cvtColor(self.frames[3], cv2.COLOR_BGR2GRAY), None)
        kp4, des4 = sift.detectAndCompute(cv2.cvtColor(self.frames[4], cv2.COLOR_BGR2GRAY), None)
        features = [None] * 5
        features[3] = (kp3, des3)
        features[4] = (kp4, des4)
        depths = [None] * 5
        depths[3] = self.depths[3]
        depths[4] = self.depths[4]
        
        # Test attempt with identity pose for anchor 3
        pose3 = {"R": np.eye(3), "t": np.zeros((3, 1))}
        result, report = tracker._attempt(3, 4, features, depths, self.K, pose3)
        
        self.assertIsNotNone(result, "Frame 3 -> Frame 4 PnP tracking failed")
        self.assertGreaterEqual(report["inliers"], 30, "Insufficient RANSAC inliers on frame 3 -> 4")
        self.assertLessEqual(report["reprojection_rmse_px"], 2.0, "Reprojection RMSE exceeds 2.0 px")
        self.assertEqual(report["reason"], "independent_reprojection_gate_passed")

    def test_epic01_story1_2_full_sequence_tracking_16_of_16(self):
        """STORY 1.2: All 16 keyframes must be tracked continuously without cascading blackout."""
        policy = ReconstructionPolicy()
        tracker = TrackingReasoner(policy, max_anchors=6)
        track_res = tracker.track(self.frames, self.depths, self.K)
        pv = track_res["pose_validation"]
        
        self.assertEqual(pv["tracked_keyframes"], 16, "Not all 16 keyframes were tracked")
        self.assertEqual(pv["untracked_keyframes"], 0, "Untracked keyframes exist in sequence")
        self.assertTrue(pv["is_trajectory_continuous"], "Camera trajectory is discontinuous")
        self.assertLessEqual(pv["average_reprojection_rmse_px"], 1.5, "Average reprojection RMSE exceeds 1.5 px")

    def test_epic02_calibration_reporting_integrity(self):
        """EPIC 02: Runtime calibration variables must match calibrated intrinsics."""
        calib_vars = generate_calibration_variables(self.calib, 960, 720)
        
        self.assertAlmostEqual(calib_vars.fx_estimated, self.calib["intrinsics"]["fx"], places=2)
        self.assertAlmostEqual(calib_vars.fy_estimated, self.calib["intrinsics"]["fy"], places=2)
        self.assertAlmostEqual(calib_vars.cx_estimated, 480.0, places=1)
        self.assertAlmostEqual(calib_vars.cy_estimated, 360.0, places=1)
        self.assertTrue(calib_vars.calibration_verified)
        self.assertEqual(calib_vars.intrinsics_source, "self_calibrated")

    def test_epic03_multiview_depth_consistency_and_accounting(self):
        """EPIC 03: Multi-view depth consistency must achieve >10% acceptance with 0% INVALID_POSE."""
        policy = ReconstructionPolicy()
        tracker = TrackingReasoner(policy, max_anchors=6)
        track_res = tracker.track(self.frames, self.depths, self.K)
        poses = track_res["poses"]
        
        engine = MultiViewDepthConsistencyEngine()
        seq_rep = engine.evaluate_sequence(self.depths, [None] * 16, poses, self.K)
        summary = seq_rep["summary"]
        
        self.assertEqual(summary["rejection_breakdown_total"]["INVALID_POSE"], 0, "INVALID_POSE must be zero with continuous tracking")
        self.assertEqual(summary["pose_coverage_fraction"], 1.0, "Pose coverage must be 100%")
        self.assertGreaterEqual(summary["mean_accepted_fraction"], 0.10, "Mean accepted fraction must exceed 10%")
        self.assertEqual(summary["multiview_status"], "PASS", "Multi-view consistency status must be PASS")
        self.assertEqual(summary["geometry_status"], "VERIFIED_MULTIVIEW", "Geometry status must be VERIFIED_MULTIVIEW")
        self.assertEqual(summary["metric_verification"], "ESTABLISHED", "Metric verification must be ESTABLISHED")


if __name__ == "__main__":
    unittest.main()
