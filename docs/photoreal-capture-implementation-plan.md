# Floor-plan-guided photoreal capture

The deliverable is a walkthrough of the actual home that preserves its room layout, finishes, furniture, fixtures, and doorway transitions. The first release target is one floor on the existing iOS capture path and web viewer. The pilot covers two connected furnished rooms.

## Run the current pilot

1. Draw the room outlines and door segments in the project's floor plan. In Guided Capture Studio, select the floor and choose **Export capture plan**. Put that JSON file in Files on the capture phone.
2. Open the assigned iOS capture session, choose **Import floor plan**, and start recording. Follow the highlighted wall and prompts. Use **Mark unavailable** for a surface you cannot access. The imported plan uses the first exterior door it can associate with a room, so check the starting room before following the route.
3. Share the capture package from the iOS review screen, unpack it if needed, and run the following commands. Run Splatfacto on a GPU host with Nerfstudio installed, keeping the scan and review session private.

```sh
python core/reconstruction/gaussian_splatting.py /path/to/capture_package /path/to/new-training-data
ns-train splatfacto --data /path/to/new-training-data
ns-export gaussian-splat --load-config /path/to/training/config.yml --output-dir /path/to/splat-output
```

The dataset uses the capture JPEGs and matching ARKit poses, with room and surface markers where available. Use the training viewer for the first visual review. The experimental splat still needs to be aligned with collision geometry and integrated into the product viewer. PDF and image parsing remain later milestones. See the [Nerfstudio Splatfacto documentation](https://docs.nerf.studio/nerfology/methods/splat) for the training viewer and export options.

## First deliverable

A browser link that opens a real, furnished two-room scan. The walkthrough starts at a known camera position, crosses the connecting doorway, and lets a reviewer look around both rooms. Deliver the link with three paired photos and renders, the measured doorway and wall errors, and the processing report. Keep the raw scan private and use an authorized property.

### First implementation slice

1. **Record the input.** Use the existing iOS capture path to record one continuous guided take. Start at the first doorway, walk sideways during wall passes, keep corners in successive views, and capture both sides of the connecting doorway. Save the capture package and source video. Take at least three independent evaluation photos, including one at the doorway. Draw or trace a simple plan and measure the doorway and a wall in each room.
2. **Generate a baseline people can open.** Run the current video twin entry point on the guided recording and save to a fresh output directory. Run the same command on the ordinary walkthrough with a separate directory. Inspect the resulting mesh, viewer, and quality report. If the pipeline rejects either take, record the specific failed gate and use it to guide a retake.
3. **Train a real visual reconstruction.** Export sharp RGB frames, camera intrinsics, registered poses, and the initial point cloud from the successful guided run. Validate camera conventions by projecting the cloud back into sample frames. Train a Gaussian splat on a GPU using the registered views. Render the reserved camera poses before connecting it to the product viewer. Keep the textured mesh candidate available for the same comparison.
4. **Deliver the browser scene.** Load the selected visual artifact and the aligned collision geometry under one scene transform. Verify room-to-room navigation and open the build on a second machine using the same review link. Record the exact scan ID, configuration, and artifact versions so another developer can reproduce the result.

Run the existing baseline from the repository root with the project Python environment active:

```sh
python scripts/generate_video_twin.py /path/to/guided.mov /path/to/pilot-guided-output
python scripts/generate_video_twin.py /path/to/walkthrough.mov /path/to/pilot-baseline-output
```

The pilot is ready for review when both rooms load from the link, the connecting doorway is traversable, and the reserved views preserve recognizable furniture, window placement, and surface finishes. For each reserved view, log visible defects such as floating geometry, holes, smeared textures, or double edges. If those defects obscure an important area, send a room- or wall-specific retake and repeat the render before publishing. Automate plan parsing and camera guidance after this first end-to-end result shows which prompts produce better footage.

## 1. Establish the visual baseline

- Capture the pilot rooms twice on the same phone, once with the existing walkthrough and once using manually guided wall, floor, and ceiling passes. Keep lighting and furniture consistent. Capture independent reference photos from several viewpoints, including a doorway and an oblique view across each room. Record corresponding camera poses for comparison and keep these images out of reconstruction.
- Run both captures through [the existing twin pipeline](../scripts/generate_video_twin.py) with the same configuration. Save the rendered views, parallax and reprojection reports, capture time, processing time, and artifact size. Review geometry and appearance separately so a visually convincing render cannot hide a displaced doorway.
- Use this test to decide how much guidance to automate. Add coverage checks where the pilot shows a recurring visual failure.

## 2. Build the floor-plan route

- Extend [the floor-plan parser](../core/sop/floorplan_parser.py) beyond its current five generic zones. Introduce stable IDs for floor, room, wall face, and doorway. Store room polygons, ordered wall faces, doorway connections, and the plan revision. Preserve irregular room shapes and distinguish measured scale from estimates.
- Start with editable vector plans. Then add uploaded image and PDF parsing into the same editable format. Require confirmation of room boundaries, the entrance, and door connections before generating a route. Allow manual tracing when parsing misses a boundary.
- Traverse the doorway graph from the main entrance. For each room, schedule an entry shot, walls in order from the doorway, a floor pass, a ceiling pass, and conditional object or recess passes. Add explicit shots through connected doorways. Show disconnected rooms for correction or separate capture.

## 3. Guide the iOS camera and package the evidence

- Extend [CaptureView](../ios/VastuCapture/Features/Capture/CaptureView.swift) with the highlighted room and wall, a movement cue, and one instruction at a time. Start each wall sweep with part of the previous wall visible. Keep recording through doorway transitions and retain a common pose timeline during a session.
- Reuse the capture quality signals for immediate blur, exposure, and tracking feedback. Use translation and shared visual features to estimate whether a surface has enough distinct viewpoints. Calibrate thresholds with the pilot. Map prompts to specific gaps, such as a recessed shelf visible from only one angle. Let the user mark inaccessible surfaces and resume incomplete rooms.
- Add an optional, versioned guided-capture extension to [the capture manifest](../core/schemas/capture_package_v1.py). Store the plan revision and timestamp ranges for room, wall, and transition steps, alongside the existing pose and intrinsics records. Preserve video-only ingestion. After a tracking reset or resume, register the new segment using overlapping views and surface a retake if registration fails.

## 4. Reconstruct and publish

- Feed the step annotations into keyframe selection. Retain sharp, overlapping views across surfaces and doorway transitions before reducing redundant frames. Align the reconstruction to the confirmed plan using matched doorway and wall anchors and measured scale where available. Send substantial plan-versus-scan discrepancies for review.
- Produce the existing textured mesh from guided footage. In a separate GPU experiment, train a Gaussian splat from the same calibrated images and poses. The [current Gaussian module](../core/reconstruction/gaussian_splatting.py) initializes and exports Gaussians. The experiment needs a training stage and a renderer that consumes its trained output.
- Compare both renderers on the same withheld views. If the trained splat improves appearance within the agreed processing, download, and browser budgets, publish it as the visual layer alongside the aligned mesh for collision and spatial queries. Use a common coordinate transform for both layers. Connect failed coverage or registration checks to the existing targeted-rescan flow.

## 5. Release gates

- **Visual fidelity** — Review withheld views side by side for wall straightness, tile and material detail, furniture identity and placement, ghosting, holes, and doorway continuity. Include a mirror or bright window and an occluded corner in the pilot.
- **Geometry** — Compare measured walls and doorway positions against the reconstruction. Set the allowable error with the pilot measurements before release.
- **Capture and recovery** — Verify a resumed room scan, a tracking reset, an interrupted upload, and a targeted retake. Confirm an existing video-only capture still reaches the viewer.
- **Cost and performance** — Record added operator time, retake rate, GPU time, download size, and viewer frame rate on target devices. Set release budgets from the pilot before expanding to a full floor.

Build order is the manual two-room scan, baseline and trained-render comparison, and a reviewable browser walkthrough. Follow with the vector route, iOS guidance and worker integration, then upload parsing and full-floor rollout.
