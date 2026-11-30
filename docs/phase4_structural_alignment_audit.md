# Phase 4 — structural planes and shared world alignment

## Acceptance status

**Implementation and synthetic validation completed; real-capture acceptance remains unmet.** The fresh original-video rerun stops at the Phase 2 gate with `NEEDS_RESCAN` and `SCALE_UNOBSERVABLE`. Structural diagnostics on archived geometry are separate, explicitly `DEGRADED`, and do not certify that geometry or its scale. No complete room, unseen ceiling, walls, or furniture is invented.

## What was repaired

The old production path flipped camera-world axes with a fixed matrix, subtracted the second percentile of Y before validating any floor, fitted planes in coordinate slices, substituted default planes on failure, forced wall normals to 90°, and leveled from their intersection direction. That direction need not agree with the independently fitted floor or gravity. It then generated an architectural room box using a stale pre-leveling height.

The new path fits observed plane candidates with seeded RANSAC and SVD refinement. Every candidate records normalized equation, residual quantiles/RMSE, support count/ratio, two-dimensional extent, approximate normal uncertainty, spatial connectivity, height distribution, gravity/prior alignment, view provenance, confidence, and rejection reasons. Floor classification combines orientation, lower-scene elevation, coherent extent, and camera-above-floor evidence when poses exist. Largest support alone cannot make a wall a floor. Wall-floor intersections must be supported by observed extents. Wall-wall angles are measured without forcing orthogonality.

A stable vector-to-vector rotation handles parallel and antiparallel directions explicitly. A large correction is valid when trusted gravity in the input world explains it; a repeated correction or unsupported large rotation requires review. The implementation never clamps an angle to make it pass. A fitted floor inconsistent with trusted gravity does not authorize grounding.

One transform `q = A*x + b`, with determinant +1 and scale 1, is applied to all point subsets and exported plane equations. World-to-camera extrinsics compose as `R_new = R_old*A.T`, `t_new = t_old - R_new*b`. Mesh fusion/texture cameras use that same transform through the existing alignment helpers. The floor offset comes from the fitted plane after orientation, not a point-cloud percentile. The old forced-corner candidate mesher is disabled.

Production structural processing returns `DEGRADED` before room synthesis or meshing if upstream geometry, independent scale, trusted gravity, floor/wall support, or multi-view structural coverage is unavailable. The standalone analyzer can generate diagnostic observed-surface previews without claiming verification. Its sparse triangles connect only nearby observed support; it does not fill a room shell.

## Coordinate conventions

`coordinate_frames.json` records handedness, up, forward, transform direction, units, and rotation representation for ARKit camera, OpenCV camera, optical-axis depth backprojection, SfM world, fusion world, structural world, and GLB/glTF. ARKit camera RUB to OpenCV camera RDF changes the camera basis by `diag(1,-1,-1)`; it does not establish the SfM world's gravity direction. SfM up remains unobserved without evidence. The existing general plane classifier defaults to +Z, which is recorded separately; the new path supplies up explicitly. GLB geometry uses the aligned +Y-up world without another hidden vertex rotation.

## The reported 73.34° correction and height discrepancy

The exact 73.34°–74.29° correction and 1.97–2.02 m to 1.58 m height sequence could not be located in the available matching run records. They remain **UNCONFIRMED**, not resolved by assertion. The traceable `baseline_freeze` run instead has a 25.966° wall-corner deviation from assumed +Y, while its reported floor normal deviates by 15.218°. Its log reports the former as the leveling correction. This demonstrates that the legacy leveling source was the corner direction rather than the floor normal.

There are identifiable measurement inconsistencies in the old source: `dim_y` was an AABB extent before the subsequent leveling, a later log used maximum Y after leveling and percentile grounding, and meshing used changed point/vertex subsets with filtering. AABB height can change under rotation even though rigid distances are preserved. Translation alone cannot change its extent. Maximum Y is also not the same definition as max(Y)-min(Y). None of those quantities establishes a ceiling height without a supported ceiling plane.

The new `room_dimensions_by_stage.json` declares frame, point subset/count, and bounding-box definition at each stage: before leveling, after leveling, after grounding, after structural regularization, mesh generation, mesh regularization, and exported mesh bounds when reachable. Same-subset height changes after translation/regularization are flagged. Changed subsets are explicitly marked not directly comparable. No scale adjustment is used. Missing ceiling height remains null/UNKNOWN.

## Real-data results and artifacts

The original video `IMG_3966.MOV` was freshly decoded and reprocessed into `phase4_diagnostics/IMG_3966_reprocess`. It was rejected before structural stages. Diagnostic analysis of `baseline_freeze/dense_pointcloud.ply` is under `phase4_diagnostics/IMG_3966_cached`: ten plane candidates, no established floor, unknown structural view coverage/gravity/scale, identity transform retained. Before/after images are intentionally unchanged. Legacy pose records have positions but lack complete matching extrinsics; camera orientations are not fabricated. The trajectory PLY contains no camera vertices, and omitted pose indices are recorded in coordinate provenance.

All eight requested structural artifacts are generated in the cached diagnostic directory: `coordinate_frames.json`, `structural_planes.json`, `floor_alignment_report.json`, `world_transform.json`, `room_dimensions_by_stage.json`, `plane_inlier_visualization.ply`, `aligned_camera_trajectory.ply`, and `structural_geometry_preview.glb`. Additional before/after PLY/PNG, legacy plane audit, validation summary, source diff, and execution/test logs preserve the investigation.

## Tests and reproduction

Final validation: **403 tests passed in 11.05 seconds**, including **16 Phase 4 tests**.

`tests/test_phase4_structural_alignment.py` covers all twelve requested scenarios, plus absent prerequisites, repeated leveling, RANSAC/export integration, and known ARKit/OpenCV points/gravity basis. Existing reprojection, reconstruction safety, and backend selection tests are included. An older backend-only test fixture was updated to provide explicit multi-view evidence; it now also checks that the same backend rejects absent evidence. Quality gates were not relaxed.

```sh
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 backend/workers/venv/bin/python -m pytest tests/ -q --tb=short
OPENBLAS_NUM_THREADS=1 backend/workers/venv/bin/python scripts/analyze_structural_alignment.py --points baseline_freeze/dense_pointcloud.ply --poses baseline_freeze/camera_poses.json --historical-run baseline_freeze --already-aligned --output phase4_diagnostics/IMG_3966_cached
OPENBLAS_NUM_THREADS=1 backend/workers/venv/bin/python scripts/reconstruct.py --video IMG_3966.MOV --output phase4_diagnostics/IMG_3966_reprocess
```

The final command is expected to exit 1 for `NEEDS_RESCAN`. See the saved logs for exact test totals and execution outcomes. Full Phase 4 acceptance still requires validated upstream inputs, a supported floor and gravity reference, traceable scale, and the matching original run needed to verify the quoted angle/height values. No deployment or GitHub push was performed for this work.
