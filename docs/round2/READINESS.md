# Round 2 readiness and accuracy gates

Status: not submission-ready. Passing synthetic unit tests is not evidence of surveyed model accuracy.

## Confirmed implementation gaps

- `Spatial3DViewer.handleSelectPOI` calls `NavigationEngine.calculateRoute` without graph waypoints. The engine draws a straight line, interpolates a Catmull-Rom curve, fabricates turn distances, and always reports wheelchair compliance. Replace this with a model-specific, collision-validated planner response. Never render an interpolated curve that cuts validated corners.
- `DigitalTwinViewer` creates a NavigationSystem instance, but does not call findPath. Fixing that service does not repair the active viewer integration.
- `/navigation/route` returns an unvalidated direct route when the graph is absent. Replace that fallback with an explicit unavailable response.
- `/navigation/plan` can construct a default graph and use an empty obstacle list. Require the requested project's published model version, graph, collision geometry, and alignment identity. A global graph is insufficient for project isolation.
- Canonical graph coordinates use Z-up, while Spatial3DViewer uses Y-up. Apply one explicit, tested transform to visual geometry, collision geometry, POIs, routes, and camera floor positions.
- The browser graph service now returns graph nodes only, including floor elevations, and returns no route for disconnected graphs. Endpoint connectors still require collision and floor validation before use.

## Implementation order

1. Define a published navigation bundle with project ID, immutable model version, units, coordinate transform, surveyed scale evidence, floor boundaries, obstacles, POIs and approach points, graph, and generation parameters.
2. Validate every graph edge against floor support and inflated obstacles. Require doorway clearance and reject disconnected floors. Validate start/goal connectors rather than silently snapping through walls. Include body radius in all checks.
3. Connect the active viewer to that bundle and planner. Display unavailable/unreachable states. Render the exact validated polyline; calculate distance, turns, and ETA from that route. Preserve independent free roaming and floor collision constraints.
4. Persist POIs per model version. Clicking and searching must resolve the same POI ID; route to its walkable approach point, not a wall label or furniture center. Cancel stale route requests on model changes.
5. Record a measured acceptance run and assemble submission evidence.

## Proposed acceptance targets (not measured results)

- Zero floor-boundary exits or inflated-obstacle intersections for every returned segment, including connectors and rendered geometry.
- Graph route cost matches an independent Dijkstra reference on all benchmark cases. Distinguish graph optimality from continuous-space shortest paths.
- Explicit rejection of unreachable destinations, closed doors, missing bundles, stale versions, and unsupported floors.
- Survey at least 10 physical reference distances and doorway widths; report median, p95, maximum absolute error, and relative scale error. Agree tolerances before declaring accuracy; retain raw measurements and survey uncertainty.
- Test every POI from at least three starts, covering rooms separated by walls, narrow passages, furniture, and disconnected regions. Record success, rejection reason, clearance, distance error, and time.
- Compare routes with manually surveyed walkable reference routes. Report excess length without claiming Euclidean distance is the correct reference through walls.
- Target warmed search and route computation p95 below 200 ms on the submission laptop; report hardware, graph size, trial count, cold load time and viewer frame-time p95 separately.
- Verify WASD/mouse roaming before selection, while navigating, after cancellation, and after arrival.

## Evidence required from the real venue

Use the R1 capture/model plus measured floor dimensions, doorway widths, obstacle footprints, and POI approach locations. If these are not available, collect them before certifying metric output. Do not substitute generated default rooms for captured geometry.

## Submission package

- Repository branch/commit and reproducible setup instructions with a small test dataset.
- Public live URL verified from a fresh browser session.
- 3–5 minute video: model provenance, POI click, spatial search, route around a visible obstacle, room-to-room navigation, unreachable case, and independent roaming.
- Accuracy report containing raw ground truth, measurement procedure, route benchmark results, failures, and hardware.
- Updated Google Drive folder with viewer and repository links, set to anyone-with-link viewing. Verify permissions independently.

## Verification performed in this change

- Four browser graph regression tests pass: zero-cost start expansion and minimum cost, missing/disconnected graphs, preserved floor elevations, inaccessible nodes and invalid costs.
- 35 existing Python tests pass across navigation, route planning, POIs, hybrid search and navigation benchmarks.
- TypeScript and Vite production build pass; Vite reports a large application chunk.
- No physical accuracy measurements or deployed end-to-end verification performed.
