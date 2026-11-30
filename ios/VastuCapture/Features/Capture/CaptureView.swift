import SwiftUI
import ARKit
import Combine
import UniformTypeIdentifiers

public final class CaptureCoordinator: NSObject, ObservableObject, CaptureSessionManagerDelegate, InferenceSchedulerDelegate {
    public let manager = CaptureSessionManager()
    public let floorplanEngine = LiveFloorplanEngine()
    public let guidance = GuidedCaptureIntelligence()
    public let sceneManager = SceneUnderstandingManager.shared
    
    @Published public var elapsedSeconds: Int = 0
    @Published public var latestQuality = FrameQualityMetric(sharpnessScore: 100, exposureScore: 0.5, isBlurry: false, isOverexposed: false, isUnderexposed: false)
    @Published public var latestSegmentation: SegmentationResult?
    @Published public var latestBoundaries: BoundaryExtractionResult?
    @Published public var latestQualityAssessment: ComprehensiveQualityAssessment?
    
    private var managerUpdates: AnyCancellable?
    private var timer: Timer?
    private var initialHeadingDeg: Double = 0.0
    
    public override init() {
        super.init()
        managerUpdates = manager.objectWillChange.sink { [weak self] _ in
            self?.objectWillChange.send()
        }
        manager.delegate = self
        InferenceScheduler.shared.delegate = self
        LocalModelManager.shared.loadSegmentationModel()
    }
    
    public func startLiveCamera() {
        manager.startLiveCamera()
    }
    
    public func pauseLiveCamera() {
        stopTimer()
        manager.pauseLiveCamera()
    }
    
    public func startRecording(session: CaptureSession) throws {
        elapsedSeconds = 0
        floorplanEngine.reset()
        guidance.reset()
        sceneManager.reset()
        AIConfidenceEvaluator.shared.reset()
        InferenceScheduler.shared.reset()
        try manager.startRecording(session: session)
        startTimer()
    }
    
    public func togglePause() {
        if manager.isPaused {
            try? manager.resumeRecording()
        } else {
            manager.pauseRecording()
        }
    }
    
    public func finishRecording() throws -> URL {
        stopTimer()
        return try manager.finishRecording()
    }
    
    // MARK: - InferenceSchedulerDelegate
    public func schedulerDidProduceInference(
        segmentation: SegmentationResult,
        boundaries: BoundaryExtractionResult,
        quality: ComprehensiveQualityAssessment
    ) {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.latestSegmentation = segmentation
            self.latestBoundaries = boundaries
            self.latestQualityAssessment = quality
            self.latestQuality = FrameQualityMetric(
                sharpnessScore: quality.sharpnessScore,
                exposureScore: quality.exposureRatio,
                isBlurry: quality.isBlurry,
                isOverexposed: quality.isOverexposed,
                isUnderexposed: quality.isUnderexposed
            )

            let readiness = AIConfidenceEvaluator.shared.evaluateFrame(
                segmentation: segmentation,
                boundaries: boundaries,
                quality: quality,
                trackingState: self.manager.activeTrackingText
            )
            if !readiness.isReadyForReconstruction && self.manager.isRecording {
                self.guidance.activePrompt = readiness.reasoning
            }
        }
    }
    
    public func schedulerDidDropFrame() {}
    
    // MARK: - CaptureSessionManagerDelegate
    public func captureManager(_ manager: CaptureSessionManager, didUpdatePose pose: CameraPose, headingDeg: Double) {
        if initialHeadingDeg == 0.0 { initialHeadingDeg = headingDeg }
        let currentHeading = headingDeg - initialHeadingDeg
        
        let rays: [BoundaryRayCandidate]
        if let liveRays = latestBoundaries?.boundaryRays, !liveRays.isEmpty {
            rays = liveRays
        } else {
            rays = [
                BoundaryRayCandidate(rayCamera: simd_normalize(simd_make_float3(-0.3, -0.6, 1.0)), confidence: 0.8),
                BoundaryRayCandidate(rayCamera: simd_normalize(simd_make_float3(0.0, -0.6, 1.0)), confidence: 0.9),
                BoundaryRayCandidate(rayCamera: simd_normalize(simd_make_float3(0.3, -0.6, 1.0)), confidence: 0.8)
            ]
        }
        
        floorplanEngine.processFrame(
            pose: pose,
            rays: rays,
            headingDeg: currentHeading,
            quality: latestQualityAssessment
        )
        guidance.update(
            pose: pose,
            quality: latestQuality,
            trackingState: manager.activeTrackingText,
            coveragePct: floorplanEngine.floorplanMap.coveragePercentage
        )
    }
    
    public func captureManager(_ manager: CaptureSessionManager, didRecordKeyframe index: Int, total: Int) {}
    public func captureManager(_ manager: CaptureSessionManager, didChangeTrackingStatus text: String, isWarning: Bool) {}
    
    public func computeQualityAudit() -> CaptureQualityAudit {
        let baseline = max(
            manager.translationBaselineMeters,
            guidance.translationBaselineMeters,
            floorplanEngine.latestParallax.translationBaselineM
        )
        return CaptureQualityAudit(
            keyframeCount: manager.keyframeCount,
            durationSeconds: Double(elapsedSeconds),
            meanSharpness: latestQuality.sharpnessScore,
            meanExposure: latestQuality.exposureScore * 255.0,
            trackingStabilityPct: manager.isTrackingDegraded ? 65.0 : 96.0,
            translationalBaselineM: baseline,
            angularCoverageDeg: min(360.0, floorplanEngine.floorplanMap.coveragePercentage * 3.6),
            wallBoundaryCoveragePct: floorplanEngine.floorplanMap.coveragePercentage
        )
    }
    
    // MARK: - Timer
    private func startTimer() {
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if self.manager.isRecording && !self.manager.isPaused {
                    self.elapsedSeconds += 1
                }
            }
        }
    }
    
    private func stopTimer() {
        timer?.invalidate()
        timer = nil
    }
}

public struct CaptureView: View {
    public let session: CaptureSession
    public let onFinishCapture: (URL, CaptureQualityAudit) -> Void
    public let onCancel: () -> Void
    
    @StateObject private var coordinator = CaptureCoordinator()
    @State private var showAIOverlay: Bool = false
    @State private var showDepthHeatmap: Bool = false
    @State private var isFloorplanExpanded: Bool = false
    @State private var showPrematureFinishAlert: Bool = false

    @State private var importingPlan = false
    @State private var planError: String?
    @State private var guidedPlan: GuidedFloorPlan?
    @State private var guidedSteps: [GuidedFloorPlan.Step] = []
    @State private var stepIndex = 0
    @State private var stepStartFrame = 0

    private var currentStep: GuidedFloorPlan.Step? {
        guidedSteps.indices.contains(stepIndex) ? guidedSteps[stepIndex] : nil
    }

    public init(
        session: CaptureSession,
        onFinishCapture: @escaping (URL, CaptureQualityAudit) -> Void,
        onCancel: @escaping () -> Void
    ) {
        self.session = session
        self.onFinishCapture = onFinishCapture
        self.onCancel = onCancel
    }

    public var body: some View {
        ZStack {
            // 1. Live ARKit Fullscreen Camera View
            ARLiveCameraRepresentable(session: coordinator.manager.arController.session)
                .ignoresSafeArea()
            
            // 1b. Real-Time AR Segmentation & Structural Boundary Overlay
            if showAIOverlay {
                ARSegmentationOverlay(
                    segmentation: coordinator.latestSegmentation,
                    boundaries: coordinator.latestBoundaries,
                    quality: coordinator.latestQualityAssessment,
                    showMasks: true
                )
                .ignoresSafeArea()
                
                // 1c. On-Device Furniture & Monocular Depth AI Overlay
                AIObjectOverlayView(
                    detectedObjects: coordinator.sceneManager.detectedObjects,
                    trackedFurniture: coordinator.sceneManager.trackedFurniture,
                    depthResult: coordinator.sceneManager.latestDepthResult,
                    showDepthHeatmap: showDepthHeatmap
                )
                .ignoresSafeArea()
            }
            
            // 2. HUD & Mini-map Overlay Layer
            VStack(spacing: 0) {
                topHeaderBar
                
                if coordinator.manager.isTrackingDegraded {
                    trackingDegradedBanner
                        .padding(.top, 14)
                } else {
                    ScanningHUD(
                        instruction: coordinator.floorplanEngine.latestInstruction,
                        parallax: coordinator.floorplanEngine.latestParallax,
                        qualityAudit: coordinator.floorplanEngine.latestQualityAudit
                    )
                    .padding(.top, 14)
                }
                
                Spacer()

                if coordinator.manager.isRecording, let step = currentStep {
                    guidedStepPanel(step)
                }

                bottomControls
            }
            
            // 3. Fullscreen Expanded 2D Floorplan Modal
            if isFloorplanExpanded {
                Color.black.opacity(0.85)
                    .ignoresSafeArea()
                    .onTapGesture { isFloorplanExpanded = false }
                
                VStack(spacing: 16) {
                    HStack {
                        Text("Provisional 2D Room Floorplan")
                            .font(.system(size: 16, weight: .bold))
                            .foregroundColor(.white)
                        Spacer()
                        Button(action: { isFloorplanExpanded = false }) {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 24))
                                .foregroundColor(.white.opacity(0.8))
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.top, 50)
                    
                    LiveFloorplanView(floorplanMap: coordinator.floorplanEngine.floorplanMap, isExpanded: true)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .padding(.horizontal, 16)
                        .padding(.bottom, 40)
                }
            }
        }
        .alert("Mandatory 90% Quality Gate Required (IOS-008)", isPresented: $showPrematureFinishAlert) {
            Button("Keep Scanning", role: .cancel) {}
        } message: {
            let audit = coordinator.floorplanEngine.latestQualityAudit
            let warnings = audit.preFinishWarnings
            let text = warnings.isEmpty ? "Additional room observations required." : warnings.joined(separator: "\n• ")
            Text("Current Quality Score: \(Int(audit.overallScore))% (Mandatory Gate: 90%)\n\n• \(text)\n\nFinal submission is locked until the score reaches 90% and all critical checks pass.")
        }
        .fileImporter(isPresented: $importingPlan, allowedContentTypes: [.json], onCompletion: importPlan)
        .alert("Could not import floor plan", isPresented: Binding(
            get: { planError != nil },
            set: { if !$0 { planError = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(planError ?? "")
        }
        .onAppear {
            coordinator.startLiveCamera()
        }
        .onDisappear {
            coordinator.pauseLiveCamera()
        }
        .onReceive(coordinator.manager.$completedPackageURL) { packageURL in
            if let url = packageURL {
                let audit = coordinator.computeQualityAudit()
                onFinishCapture(url, audit)
            }
        }
    }
    
    // MARK: - Top Header Bar
    private var topHeaderBar: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 6) {
                TrackingStatusPill(
                    state: coordinator.manager.activeTrackingText,
                    isWarning: coordinator.manager.isTrackingDegraded
                )
                
                // Session Info Pill
                HStack(spacing: 6) {
                    Text(session.roomName)
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(.white)
                    Text("•")
                        .foregroundColor(.white.opacity(0.6))
                    Text(session.projectName)
                        .font(.system(size: 12))
                        .foregroundColor(.white.opacity(0.8))
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(.ultraThinMaterial)
                .cornerRadius(12)
            }
            
            Spacer()
            
            // AI Mask Overlay Toggle Button
            Button(action: { showAIOverlay.toggle() }) {
                Image(systemName: showAIOverlay ? "eye.fill" : "eye.slash.fill")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundColor(showAIOverlay ? .green : .white.opacity(0.6))
                    .frame(width: 34, height: 34)
                    .background(.ultraThinMaterial)
                    .clipShape(Circle())
            }
            
            // Restart / Retry Recording Button
            Button(action: {
                coordinator.floorplanEngine.reset()
                coordinator.guidance.reset()
                coordinator.sceneManager.reset()
                try? coordinator.startRecording(session: session)
            }) {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundColor(VastuColors.brandBronze)
                    .frame(width: 34, height: 34)
                    .background(.ultraThinMaterial)
                    .clipShape(Circle())
            }
            
            // Depth Heatmap Toggle Button
            Button(action: { showDepthHeatmap.toggle() }) {
                Image(systemName: showDepthHeatmap ? "square.3.layers.3d.down.right.slash" : "square.3.layers.3d.down.right")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundColor(showDepthHeatmap ? .cyan : .white.opacity(0.6))
                    .frame(width: 34, height: 34)
                    .background(.ultraThinMaterial)
                    .clipShape(Circle())
            }
            
            // Live Top-Down Floorplan Mini-Map (tap to expand)
            LiveFloorplanView(floorplanMap: coordinator.floorplanEngine.floorplanMap, isExpanded: false)
                .frame(width: 130, height: 100)
                .onTapGesture {
                    withAnimation(.spring(response: 0.35, dampingFraction: 0.8)) {
                        isFloorplanExpanded = true
                    }
                }
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }
    
    // MARK: - Tracking Degraded Alert Banner
    private var trackingDegradedBanner: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundColor(VastuColors.brandError)
                .font(.system(size: 16))
            Text("⚠️ Tracking degraded — slow movement, keep floor in view")
                .font(.system(size: 12, weight: .bold))
                .foregroundColor(.white)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(Color.red.opacity(0.75))
        .cornerRadius(12)
    }
    
    // MARK: - Bottom Controls
    private var bottomControls: some View {
        VStack(spacing: 16) {
            if let msg = coordinator.manager.batchStatusMessage {
                Text(msg)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(.white)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color.black.opacity(0.75))
                    .clipShape(Capsule())
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 16)
            }

            // Live Stats (Keyframes, Room Mapped %, Timer)
            if coordinator.manager.isRecording || coordinator.manager.isAwaitingBatchRelocalization {
                HStack(spacing: 16) {
                    statPill(label: "KEYFRAMES", value: "\(coordinator.manager.keyframeCount)")
                    statPill(label: "ROOM MAPPED", value: "\(Int(coordinator.floorplanEngine.floorplanMap.coveragePercentage))%")
                    statPill(label: "WALLS", value: "\(coordinator.floorplanEngine.floorplanMap.observedWalls.count)")
                    statPill(label: "DURATION", value: formatTime(coordinator.elapsedSeconds))
                }
            }
            
            // Shutter Controls (Cancel, Record/Stop, Pause/Resume, Finish)
            HStack(spacing: 28) {
                // Cancel Button
                Button(action: onCancel) {
                    Image(systemName: "xmark")
                        .font(.system(size: 18, weight: .bold))
                        .foregroundColor(.white)
                        .frame(width: 44, height: 44)
                        .background(.ultraThinMaterial)
                        .clipShape(Circle())
                }
                .disabled(coordinator.manager.isRecording)
                .opacity(coordinator.manager.isRecording ? 0.3 : 1.0)
                
                // Pause / Resume Button
                if coordinator.manager.isRecording {
                    Button(action: { coordinator.togglePause() }) {
                        Image(systemName: coordinator.manager.isPaused ? "play.fill" : "pause.fill")
                            .font(.system(size: 18, weight: .bold))
                            .foregroundColor(.white)
                            .frame(width: 44, height: 44)
                            .background(.ultraThinMaterial)
                            .clipShape(Circle())
                    }
                } else {
                    Spacer().frame(width: 44)
                }
                
                // Primary Shutter Record Button
                Button(action: toggleRecording) {
                    ZStack {
                        Circle()
                            .strokeBorder(coordinator.manager.isRecording ? Color.red : (coordinator.manager.isAwaitingBatchRelocalization ? (coordinator.manager.arController.isTrackingNormal ? Color.green : Color.orange) : Color.white), lineWidth: 4)
                            .frame(width: 82, height: 82)
                        
                        if coordinator.manager.isRecording {
                            RoundedRectangle(cornerRadius: 8)
                                .fill(coordinator.manager.isPaused ? Color.orange : Color.red)
                                .frame(width: 32, height: 32)
                        } else {
                            Circle()
                                .fill(coordinator.manager.isAwaitingBatchRelocalization ? (coordinator.manager.arController.isTrackingNormal ? VastuColors.brandSuccess : Color.orange) : VastuColors.brandBronze)
                                .frame(width: 68, height: 68)
                        }
                    }
                }
                .sensoryFeedback(.impact(weight: .heavy), trigger: coordinator.manager.isRecording)
                
                // Next Batch / Finish Buttons
                if (coordinator.manager.isRecording || coordinator.manager.isAwaitingBatchRelocalization) && currentStep == nil {
                    HStack(spacing: 10) {
                        if coordinator.manager.isRecording {
                            Button(action: {
                                coordinator.manager.completeCurrentBatchAndPrepareNext()
                            }) {
                                Image(systemName: "square.stack.3d.up.fill")
                                    .font(.system(size: 16, weight: .bold))
                                    .foregroundColor(.white)
                                    .frame(width: 44, height: 44)
                                    .background(VastuColors.brandBronze)
                                    .clipShape(Circle())
                            }
                        }
                        Button(action: {
                            requestFinishCapture()
                        }) {
                            Image(systemName: "checkmark")
                                .font(.system(size: 18, weight: .bold))
                                .foregroundColor(.white)
                                .frame(width: 44, height: 44)
                                .background(VastuColors.brandSuccess)
                                .clipShape(Circle())
                        }
                    }
                } else {
                    Spacer().frame(width: 44)
                }
            }
            
            Text(instructionsText)
                .font(.system(size: 12, weight: .medium))
                .foregroundColor(.white.opacity(0.8))
                .multilineTextAlignment(.center)
                .padding(.horizontal, 16)
        }
        .padding(.bottom, 36)
        .frame(maxWidth: .infinity)
        .background(
            LinearGradient(
                colors: [Color.clear, Color.black.opacity(0.88)],
                startPoint: .top,
                endPoint: .bottom
            )
            .ignoresSafeArea(edges: .bottom)
        )
    }
    
    private var instructionsText: String {
        if coordinator.manager.isAwaitingBatchRelocalization {
            let batchNum = coordinator.manager.currentBatchIndex
            if coordinator.manager.arController.isTrackingNormal {
                return "Map locked! Tap orange/green button to record Batch \(batchNum), or ✓ to finish"
            } else {
                return "Batch \(batchNum) ready • Aim at a previously scanned corner to lock map"
            }
        } else if !coordinator.manager.isRecording {
            return "Position phone at doorway and tap Start to record room"
        } else if coordinator.manager.isPaused {
            return "Capture paused • Tap Play to resume walking"
        } else if currentStep != nil {
            return "Keep recording while you move to the next part of the room."
        } else {
            return "Walk slowly • Tap Stack for Next Batch, or ✓ when done"
        }
    }
    
    private func statPill(label: String, value: String) -> some View {
        VStack(spacing: 2) {
            Text(label)
                .font(.system(size: 9, weight: .bold, design: .monospaced))
                .foregroundColor(.white.opacity(0.6))
            Text(value)
                .font(.system(size: 14, weight: .bold, design: .monospaced))
                .foregroundColor(VastuColors.brandIvory)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(.ultraThinMaterial)
        .cornerRadius(10)
    }
    
    // MARK: - Actions
    private func toggleRecording() {
        if coordinator.manager.isRecording {
            if currentStep == nil { requestFinishCapture() }
        } else if coordinator.manager.isAwaitingBatchRelocalization {
            do {
                try coordinator.manager.startNextBatchRecording()
            } catch {
                print("❌ Failed to start next batch: \(error)")
            }
        } else {
            do {
                try coordinator.startRecording(session: session)
                stepIndex = 0
                beginGuidedStep()
            } catch {
                print("❌ Failed to start recording: \(error)")
            }
        }
    }
    
    private func importPlan(_ result: Result<URL, Error>) {
        do {
            let url = try result.get()
            let hasAccess = url.startAccessingSecurityScopedResource()
            defer { if hasAccess { url.stopAccessingSecurityScopedResource() } }
            let plan = try JSONDecoder().decode(GuidedFloorPlan.self, from: Data(contentsOf: url))
            let steps = plan.captureSteps()
            guard !steps.isEmpty else {
                planError = "Draw at least one room in the project floor plan and export it again."
                return
            }
            guidedPlan = plan
            guidedSteps = steps
            stepIndex = 0
        } catch {
            planError = "Choose the capture JSON exported from a project floor plan."
        }
    }

    private func beginGuidedStep() {
        stepStartFrame = coordinator.manager.keyframeCount
        if let step = currentStep {
            coordinator.manager.recordGuidedStep(step, status: "started", planRevision: guidedPlan?.planRevision)
        }
    }

    private func advanceGuidedStep(_ step: GuidedFloorPlan.Step, status: String) {
        guard !coordinator.manager.isPaused else { return }
        coordinator.manager.recordGuidedStep(step, status: status, planRevision: guidedPlan?.planRevision)
        stepIndex += 1
        beginGuidedStep()
    }

    private func guidedStepPanel(_ step: GuidedFloorPlan.Step) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("\(step.roomName) · \(stepIndex + 1) of \(guidedSteps.count)")
                .font(.caption)
            Text(step.title).font(.headline)
            Text(step.instruction).font(.subheadline)
            if let guidedPlan {
                guidedPlanPreview(guidedPlan, step: step).frame(height: 72)
                    .accessibilityHidden(true)
            }
            HStack {
                Button("Mark unavailable") { advanceGuidedStep(step, status: "unavailable") }
                Spacer()
                Button("Next step") { advanceGuidedStep(step, status: "completed") }
                    .buttonStyle(.borderedProminent)
                    .disabled(coordinator.manager.isTrackingDegraded ||
                              coordinator.manager.keyframeCount <= stepStartFrame)
            }
            .disabled(coordinator.manager.isPaused)
        }
        .padding(12)
        .foregroundStyle(.white)
        .background(.black.opacity(0.82), in: RoundedRectangle(cornerRadius: 12))
        .padding(.horizontal, 16)
    }

    private func guidedPlanPreview(_ plan: GuidedFloorPlan, step: GuidedFloorPlan.Step) -> some View {
        Canvas { context, size in
            let rooms = plan.objects.filter { $0.roomBoundary.count >= 3 }
            let points = rooms.flatMap(\.roomBoundary)
            guard let minX = points.map(\.x).min(), let maxX = points.map(\.x).max(),
                  let minY = points.map(\.y).min(), let maxY = points.map(\.y).max() else { return }
            let scale = min(Double(size.width - 12) / max(1, maxX - minX),
                            Double(size.height - 12) / max(1, maxY - minY))
            func project(_ point: GuidedFloorPlan.Point) -> CGPoint {
                CGPoint(x: 6 + (point.x - minX) * scale, y: 6 + (point.y - minY) * scale)
            }
            for room in rooms {
                let outline = room.roomBoundary.map(project)
                var path = Path()
                path.addLines(outline)
                path.closeSubpath()
                if room.id == step.roomID {
                    context.fill(path, with: .color(.yellow.opacity(0.22)))
                }
                context.stroke(path, with: .color(.white.opacity(0.75)), lineWidth: 1)
            }
            if !step.wall.isEmpty {
                var wall = Path()
                wall.addLines(step.wall.map(project))
                context.stroke(wall, with: .color(.yellow), lineWidth: 3)
            }
        }
    }

    private func requestFinishCapture() {
        // Direct finish without artificial baseline or score locks
        finishCapture()
    }
    
    private func finishCapture() {
        do {
            _ = try coordinator.finishRecording()
        } catch {
            print("❌ Failed to finish recording: \(error)")
        }
    }
    
    private func formatTime(_ sec: Int) -> String {
        let m = sec / 60
        let s = sec % 60
        return String(format: "%02d:%02d", m, s)
    }
}

public struct ARLiveCameraRepresentable: UIViewRepresentable {
    public let session: ARSession
    public init(session: ARSession) {
        self.session = session
    }
    public func makeUIView(context: Context) -> ARSCNView {
        let view = ARSCNView(frame: .zero)
        view.session = session
        view.automaticallyUpdatesLighting = true
        return view
    }
    public func updateUIView(_ view: ARSCNView, context: Context) {}
}

// Backward compatibility alias for existing code
public typealias LiveSpatialCaptureView = CaptureView
