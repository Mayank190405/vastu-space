import Foundation
import Combine
import simd

#if os(iOS) || targetEnvironment(simulator)
import ARKit
#endif

public struct PoseGateDecision {
    public let acceptTrustedPose: Bool
    public let recordVideoOnly: Bool
    public let eventType: String?
    public let reason: String
    public let stepMeters: Double
    public let rotationDeg: Double
    public let dtSeconds: Double
    public let speedMps: Double
}

/// Validates ARKit frame timestamps, tracking states, and consecutive pose transitions
/// to prevent pre-reset frames, degraded tracking, and VIO runaway spikes from corrupting pose logs.
public final class PoseIntegrityGate {
    public var maxPlausibleSpeedMps: Double = 3.5
    public var maxSingleStepMeters: Double = 0.65
    public var maxSingleRotationDeg: Double = 35.0
    public var videoContinuityIntervalSec: Double = 0.35
    public var relocalizationConfirmCount: Int = 15

    public private(set) var resetTimestamp: TimeInterval = 0
    public private(set) var hasObservedPostResetNormalFrame: Bool = false
    public private(set) var isTrackingLost: Bool = false
    public private(set) var pendingRecovery: Bool = false
    public private(set) var lastTrustedTransform: simd_float4x4?
    public private(set) var lastTrustedTimestamp: TimeInterval = 0
    public private(set) var lastVideoFrameTimestamp: TimeInterval = 0

    private var consecutiveAnomalyRejections: Int = 0
    private var lastCandidateTransform: simd_float4x4?
    private var lastCandidateTimestamp: TimeInterval = 0
    private var stableRelocalizationCount: Int = 0

    public init() {}

    public func reset(resetTimestamp: TimeInterval) {
        self.resetTimestamp = resetTimestamp
        self.hasObservedPostResetNormalFrame = false
        self.isTrackingLost = false
        self.pendingRecovery = false
        self.lastTrustedTransform = nil
        self.lastTrustedTimestamp = 0
        self.lastVideoFrameTimestamp = 0
        self.consecutiveAnomalyRejections = 0
        self.lastCandidateTransform = nil
        self.lastCandidateTimestamp = 0
        self.stableRelocalizationCount = 0
    }

    public func evaluate(
        timestamp: TimeInterval,
        transform: simd_float4x4,
        trackingStateText: String,
        isNormal: Bool
    ) -> PoseGateDecision {
        // 1. Reject pre-reset frames strictly
        if timestamp < resetTimestamp {
            return PoseGateDecision(
                acceptTrustedPose: false,
                recordVideoOnly: false,
                eventType: "PRE_RESET_FRAME_REJECTED",
                reason: "pre_reset_frame",
                stepMeters: 0,
                rotationDeg: 0,
                dtSeconds: timestamp - resetTimestamp,
                speedMps: 0
            )
        }

        // 2. Require first post-reset .normal frame before enabling pose capture
        if !hasObservedPostResetNormalFrame {
            if !isNormal {
                return PoseGateDecision(
                    acceptTrustedPose: false,
                    recordVideoOnly: false,
                    eventType: nil,
                    reason: "awaiting_post_reset_normal_\(trackingStateText)",
                    stepMeters: 0,
                    rotationDeg: 0,
                    dtSeconds: 0,
                    speedMps: 0
                )
            }
            hasObservedPostResetNormalFrame = true
            isTrackingLost = false
            pendingRecovery = false
            lastTrustedTransform = transform
            lastTrustedTimestamp = timestamp
            lastVideoFrameTimestamp = timestamp
            return PoseGateDecision(
                acceptTrustedPose: true,
                recordVideoOnly: false,
                eventType: "POST_RESET_ORIGIN_ESTABLISHED",
                reason: "first_post_reset_normal_frame",
                stepMeters: 0,
                rotationDeg: 0,
                dtSeconds: 0,
                speedMps: 0
            )
        }

        // 3. Handle degraded tracking (.limited / .notAvailable): never log untrusted poses,
        //    but preserve throttled video continuity so visual reconstruction can bridge gaps.
        if !isNormal {
            let firstLoss = !isTrackingLost
            isTrackingLost = true
            pendingRecovery = true
            consecutiveAnomalyRejections = 0
            stableRelocalizationCount = 0
            lastCandidateTransform = nil

            var shouldRecordVideo = false
            if timestamp - lastVideoFrameTimestamp >= videoContinuityIntervalSec {
                lastVideoFrameTimestamp = timestamp
                shouldRecordVideo = true
            }
            return PoseGateDecision(
                acceptTrustedPose: false,
                recordVideoOnly: shouldRecordVideo,
                eventType: firstLoss ? "POSE_TRACKING_LOST" : nil,
                reason: "degraded_tracking_\(trackingStateText)",
                stepMeters: 0,
                rotationDeg: 0,
                dtSeconds: max(0, timestamp - lastTrustedTimestamp),
                speedMps: 0
            )
        }

        // 4. Validate consecutive pose transition against last trusted pose
        guard let prevTransform = lastTrustedTransform else {
            lastTrustedTransform = transform
            lastTrustedTimestamp = timestamp
            lastVideoFrameTimestamp = timestamp
            return PoseGateDecision(
                acceptTrustedPose: true,
                recordVideoOnly: false,
                eventType: "POSE_ACCEPTED",
                reason: "initial_trusted_pose",
                stepMeters: 0,
                rotationDeg: 0,
                dtSeconds: 0,
                speedMps: 0
            )
        }

        let dt = max(1e-4, timestamp - lastTrustedTimestamp)
        let curPos = simd_make_float3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z)
        let prevPos = simd_make_float3(prevTransform.columns.3.x, prevTransform.columns.3.y, prevTransform.columns.3.z)
        let stepMeters = Double(simd_distance(curPos, prevPos))
        let qCur = simd_quatf(transform)
        let qPrev = simd_quatf(prevTransform)
        let dotVal = min(1.0, max(-1.0, abs(Double(simd_dot(qCur, qPrev)))))
        let rotationDeg = 2.0 * acos(dotVal) * (180.0 / .pi)
        let speedMps = stepMeters / dt

        let maxAllowedStep = dt <= 0.25 ? maxSingleStepMeters : maxPlausibleSpeedMps * dt
        let maxAllowedRot = dt <= 0.25 ? maxSingleRotationDeg : min(150.0, 120.0 * dt)
        let isImplausible = (speedMps > maxPlausibleSpeedMps && stepMeters > 0.15) ||
                            (stepMeters > maxAllowedStep) ||
                            (rotationDeg > maxAllowedRot)

        if isImplausible {
            consecutiveAnomalyRejections += 1
            let wasLost = isTrackingLost
            isTrackingLost = false

            // Check whether consecutive candidate frames are mutually consistent (genuine relocalization)
            // vs diverging (VIO IMU runaway).
            if let candPrev = lastCandidateTransform {
                let candDt = max(1e-4, timestamp - lastCandidateTimestamp)
                let candPrevPos = simd_make_float3(candPrev.columns.3.x, candPrev.columns.3.y, candPrev.columns.3.z)
                let candStep = Double(simd_distance(curPos, candPrevPos))
                let candSpeed = candStep / candDt
                if candSpeed <= maxPlausibleSpeedMps && candStep <= 0.25 {
                    stableRelocalizationCount += 1
                } else {
                    stableRelocalizationCount = 0
                }
            }
            lastCandidateTransform = transform
            lastCandidateTimestamp = timestamp

            if stableRelocalizationCount >= relocalizationConfirmCount {
                pendingRecovery = false
                consecutiveAnomalyRejections = 0
                stableRelocalizationCount = 0
                lastTrustedTransform = transform
                lastTrustedTimestamp = timestamp
                lastVideoFrameTimestamp = timestamp
                return PoseGateDecision(
                    acceptTrustedPose: true,
                    recordVideoOnly: false,
                    eventType: "POSE_RELOCALIZED_SEGMENT",
                    reason: "relocalized_after_stable_window",
                    stepMeters: stepMeters,
                    rotationDeg: rotationDeg,
                    dtSeconds: dt,
                    speedMps: speedMps
                )
            }

            var shouldRecordVideo = false
            if timestamp - lastVideoFrameTimestamp >= videoContinuityIntervalSec {
                lastVideoFrameTimestamp = timestamp
                shouldRecordVideo = true
            }
            return PoseGateDecision(
                acceptTrustedPose: false,
                recordVideoOnly: shouldRecordVideo,
                eventType: (wasLost || consecutiveAnomalyRejections == 1) ? "POSE_ANOMALY_REJECTED" : nil,
                reason: String(format: "implausible_transition_speed_%.2fmps_step_%.3fm", speedMps, stepMeters),
                stepMeters: stepMeters,
                rotationDeg: rotationDeg,
                dtSeconds: dt,
                speedMps: speedMps
            )
        }

        // Plausible transition
        let wasRecovered = isTrackingLost || pendingRecovery
        isTrackingLost = false
        pendingRecovery = false
        consecutiveAnomalyRejections = 0
        stableRelocalizationCount = 0
        lastCandidateTransform = nil
        lastTrustedTransform = transform
        lastTrustedTimestamp = timestamp
        lastVideoFrameTimestamp = timestamp

        return PoseGateDecision(
            acceptTrustedPose: true,
            recordVideoOnly: false,
            eventType: wasRecovered ? "POSE_TRACKING_RECOVERED" : nil,
            reason: wasRecovered ? "tracking_recovered_plausible" : "normal_plausible",
            stepMeters: stepMeters,
            rotationDeg: rotationDeg,
            dtSeconds: dt,
            speedMps: speedMps
        )
    }
}

public protocol CaptureSessionManagerDelegate: AnyObject {
    func captureManager(_ manager: CaptureSessionManager, didUpdatePose pose: CameraPose, headingDeg: Double)
    func captureManager(_ manager: CaptureSessionManager, didRecordKeyframe index: Int, total: Int)
    func captureManager(_ manager: CaptureSessionManager, didChangeTrackingStatus text: String, isWarning: Bool)
}

public final class CaptureSessionManager: NSObject, ObservableObject, ARSessionControllerDelegate {
    public let arController = ARSessionController()
    public let keyframeSelector = KeyframeSelector()
    public weak var delegate: CaptureSessionManagerDelegate?
    
    @Published public private(set) var isRecording: Bool = false
    @Published public private(set) var isPaused: Bool = false
    @Published public private(set) var keyframeCount: Int = 0
    @Published public private(set) var droppedFrameCount: Int = 0
    @Published public private(set) var translationBaselineMeters: Double = 0.0
    @Published public private(set) var activeTrackingText: String = "INITIALIZING"
    @Published public private(set) var isTrackingDegraded: Bool = false
    @Published public private(set) var completedPackageURL: URL?
    @Published public private(set) var currentBatchIndex: Int = 1
    @Published public private(set) var isAwaitingBatchRelocalization: Bool = false
    @Published public private(set) var batchStatusMessage: String? = nil

#if os(iOS) || targetEnvironment(simulator)
    private var savedWorldMap: ARWorldMap?
#endif
    
    private var packageWriter: CapturePackageWriter?
    private var activeSessionId: String = ""
    private var sessionStartTime: TimeInterval = 0
    private var initialCameraPosition: simd_float3?
    private var minCameraPosition: simd_float3?
    private var maxCameraPosition: simd_float3?
    private var recordedKeyframePositions: [simd_float3] = []
    private var maxBaselineDisplacement: Double = 0.0
    private var frameIndexCounter: Int = 0
    public let poseIntegrityGate = PoseIntegrityGate()
    private let processingQueue = DispatchQueue(label: "com.vastu.capture.session_processor", qos: .userInitiated)
    
    public override init() {
        super.init()
        arController.delegate = self
    }
    
    public func startLiveCamera() {
        arController.startSession()
    }
    
    public func pauseLiveCamera() {
        arController.pauseSession()
    }
    
    // MARK: - Recording Lifecycle
    public func startRecording(session: CaptureSession) throws {
        // Enforce Phase 2 Authorization check
        try SessionAuthorizationManager.shared.assertRecordingAuthorized()
        
        guard !isRecording else { return }
        self.activeSessionId = session.id
        self.frameIndexCounter = 0
        self.keyframeCount = 0
        self.droppedFrameCount = 0
        self.translationBaselineMeters = 0.0
        self.maxBaselineDisplacement = 0.0
        self.initialCameraPosition = nil
        self.minCameraPosition = nil
        self.maxCameraPosition = nil
        self.recordedKeyframePositions.removeAll()
        self.completedPackageURL = nil
        self.currentBatchIndex = 1
        self.isAwaitingBatchRelocalization = false
        self.batchStatusMessage = nil
#if os(iOS) || targetEnvironment(simulator)
        self.savedWorldMap = nil
#endif
        self.sessionStartTime = ProcessInfo.processInfo.systemUptime
        
        keyframeSelector.reset()
        
        let docsDir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        self.packageWriter = try CapturePackageWriter(
            parentDirectory: docsDir,
            sessionId: session.id,
            projectName: session.projectName,
            roomName: session.roomName
        )
        
        self.packageWriter?.recordTrackingEvent(
            type: "RECORDING_STARTED",
            timestampSec: ProcessInfo.processInfo.systemUptime,
            details: ["session_id": session.id, "project": session.projectName, "room": session.roomName]
        )
        
        if let writer = self.packageWriter {
            SceneUnderstandingManager.shared.configureLogging(packageDirectory: writer.packageDirectoryURL)
        }
        
        // Reset ARKit session and establish reset boundary BEFORE enabling recording
        let resetTs = arController.resetSessionForRecording()
        poseIntegrityGate.reset(resetTimestamp: resetTs)
        self.packageWriter?.recordTrackingEvent(
            type: "RECORDING_RESET_BOUNDARY",
            timestampSec: resetTs,
            details: ["session_id": session.id]
        )

        self.isRecording = true
        self.isPaused = false
        
        // Phase 7 Real-Time Pipeline Telemetry Reporting
        let sid = session.id
        Task {
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "ARKIT_CAPTURE_RUNNING",
                status: "RUNNING",
                progress: 10,
                worker: "iPhone ARKit Odometry"
            )
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "LOCAL_AI_ANALYSIS",
                status: "RUNNING",
                progress: 15,
                worker: "Core ML On-Device"
            )
        }
    }
    
    public func pauseRecording() {
        guard isRecording && !isPaused else { return }
        isPaused = true
        packageWriter?.recordTrackingEvent(type: "RECORDING_PAUSED", timestampSec: ProcessInfo.processInfo.systemUptime)
        let sid = activeSessionId
        Task {
            _ = await SessionAPIClient.shared.sendHeartbeat(
                sessionId: sid,
                deviceUUID: SecureSessionStore.shared.deviceUUID,
                trackingState: activeTrackingText,
                localAIReady: true,
                recordingState: "PAUSED"
            )
        }
    }
    
    public func resumeRecording() throws {
        try SessionAuthorizationManager.shared.assertRecordingAuthorized()
        guard isRecording && isPaused else { return }
        isPaused = false
        packageWriter?.recordTrackingEvent(type: "RECORDING_RESUMED", timestampSec: ProcessInfo.processInfo.systemUptime)
        let sid = activeSessionId
        Task {
            _ = await SessionAPIClient.shared.sendHeartbeat(
                sessionId: sid,
                deviceUUID: SecureSessionStore.shared.deviceUUID,
                trackingState: activeTrackingText,
                localAIReady: true,
                recordingState: "RECORDING"
            )
        }
    }
    
    func recordGuidedStep(_ step: GuidedFloorPlan.Step, status: String, planRevision: String?) {
        guard isRecording, !isPaused else { return }
        var details: [String: Any] = [
            "step_id": step.id,
            "room_id": step.roomID,
            "surface": step.kind,
            "status": status
        ]
        if let planRevision { details["plan_revision"] = planRevision }
        if let doorwayID = step.doorwayID { details["doorway_id"] = doorwayID }
        if !step.wall.isEmpty { details["wall"] = step.wall.map { ["x": $0.x, "y": $0.y] } }
        packageWriter?.recordTrackingEvent(
            type: "GUIDED_CAPTURE_STEP",
            timestampSec: ProcessInfo.processInfo.systemUptime,
            details: details
        )
    }

#if os(iOS) || targetEnvironment(simulator)
    public func completeCurrentBatchAndPrepareNext() {
        guard isRecording else { return }
        DispatchQueue.main.async {
            self.isRecording = false
            self.isPaused = false
            self.batchStatusMessage = "Saving room map..."
        }
        arController.captureCurrentWorldMap { [weak self] result in
            guard let self = self, let writer = self.packageWriter else { return }
            switch result {
            case .success(let worldMap):
                do {
                    try writer.frameRecorder.startNextBatchVideo()
                    let mapData = try NSKeyedArchiver.archivedData(withRootObject: worldMap, requiringSecureCoding: true)
                    try mapData.write(to: writer.packageDirectory.appendingPathComponent("world_map.arkit"))
                    self.savedWorldMap = worldMap
                    writer.recordTrackingEvent(
                        type: "BATCH_COMPLETED",
                        timestampSec: ProcessInfo.processInfo.systemUptime,
                        details: ["batch_index": self.currentBatchIndex, "frame_count": self.frameIndexCounter]
                    )
                    DispatchQueue.main.async {
                        self.isRecording = false
                        self.currentBatchIndex += 1
                        self.isAwaitingBatchRelocalization = true
                        self.batchStatusMessage = "Part saved! Move & point at old corner until Green"
                    }
                    self.arController.relocalize(with: worldMap)
                } catch {
                    DispatchQueue.main.async {
                        self.batchStatusMessage = "Batch save failed: \(error.localizedDescription)"
                    }
                }
            case .failure:
                DispatchQueue.main.async {
                    self.isRecording = true
                    self.batchStatusMessage = "Scan a corner for 2 more seconds, then tap Stack"
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 3.0) { [weak self] in
                    if self?.isRecording == true {
                        self?.batchStatusMessage = nil
                    }
                }
            }
        }
    }
#endif

    public func startNextBatchRecording() throws {
        try SessionAuthorizationManager.shared.assertRecordingAuthorized()
        guard !isRecording, isAwaitingBatchRelocalization else { return }
        let relocLocked = arController.isTrackingNormal
        packageWriter?.recordTrackingEvent(
            type: "BATCH_STARTED",
            timestampSec: ProcessInfo.processInfo.systemUptime,
            details: [
                "batch_index": currentBatchIndex,
                "frame_offset": frameIndexCounter,
                "relocalized": relocLocked
            ]
        )
        poseIntegrityGate.reset(resetTimestamp: ProcessInfo.processInfo.systemUptime)
        keyframeSelector.reset()
        isAwaitingBatchRelocalization = false
        batchStatusMessage = nil
        isPaused = false
        isRecording = true
    }

    public func finishRecording() throws -> URL {
        guard isRecording || isAwaitingBatchRelocalization else {
            throw SessionAuthError.recordingForbidden("No active recording to finish")
        }
        
        isRecording = false
        isPaused = false
        isAwaitingBatchRelocalization = false
        
        let duration = ProcessInfo.processInfo.systemUptime - sessionStartTime
        SceneUnderstandingManager.shared.observationWriter?.close()
        packageWriter?.recordTrackingEvent(
            type: "RECORDING_FINISHED",
            timestampSec: ProcessInfo.processInfo.systemUptime,
            details: [
                "total_keyframes": keyframeCount,
                "duration_sec": duration,
                "translation_baseline_m": translationBaselineMeters
            ]
        )
        
        guard let writer = packageWriter else {
            throw SessionAuthError.recordingForbidden("Package writer was deallocated")
        }
        
        let finalPkgURL = try writer.finalizePackage(totalFrames: keyframeCount, durationSeconds: duration)
        self.completedPackageURL = finalPkgURL
        
        // Phase 7 Real-Time Pipeline Telemetry Reporting
        let sid = activeSessionId
        Task {
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "ARKIT_CAPTURE_RUNNING",
                status: "COMPLETED",
                progress: 100
            )
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "LOCAL_AI_ANALYSIS",
                status: "COMPLETED",
                progress: 100
            )
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "CAPTURE_VALIDATION",
                status: "COMPLETED",
                progress: 100
            )
            _ = await SessionAPIClient.shared.reportPipelineStage(
                sessionId: sid,
                stageName: "UPLOADING",
                status: "RUNNING",
                progress: 25
            )
        }
        
        return finalPkgURL
    }
    
#if os(iOS) || targetEnvironment(simulator)
    // MARK: - ARSessionControllerDelegate
    public func sessionController(_ controller: ARSessionController, didUpdateFrame frame: ARFrame) {
        let stateInfo = ARSessionController.describeTrackingState(frame.camera.trackingState)
        let trackingState = stateInfo.text
        let cameraTransform = frame.camera.transform
        let timestamp = frame.timestamp
        let pixelBuffer = frame.capturedImage
        let currentPos = simd_make_float3(cameraTransform.columns.3.x, cameraTransform.columns.3.y, cameraTransform.columns.3.z)
        
        // 1. Update calibration from frame
        _ = packageWriter?.calibrationManager.updateCalibration(
            intrinsics: frame.camera.intrinsics,
            resolution: frame.camera.imageResolution
        )
        
        // 2. Track real camera translation baseline during active recording (only for post-reset normal frames)
        if isRecording && !isPaused && poseIntegrityGate.hasObservedPostResetNormalFrame && stateInfo.isNormal {
            if initialCameraPosition == nil {
                initialCameraPosition = currentPos
                minCameraPosition = currentPos
                maxCameraPosition = currentPos
                recordedKeyframePositions.append(currentPos)
            } else {
                let distFromStart = Double(simd_distance(currentPos, initialCameraPosition!))
                if distFromStart > maxBaselineDisplacement {
                    maxBaselineDisplacement = distFromStart
                }
                
                if let minP = minCameraPosition, let maxP = maxCameraPosition {
                    let newMin = simd_min(minP, currentPos)
                    let newMax = simd_max(maxP, currentPos)
                    minCameraPosition = newMin
                    maxCameraPosition = newMax
                    let boxDiag = Double(simd_distance(newMin, newMax))
                    if boxDiag > maxBaselineDisplacement {
                        maxBaselineDisplacement = boxDiag
                    }
                }
            }
            
            let updatedBaseline = round(maxBaselineDisplacement * 100.0) / 100.0
            if updatedBaseline != translationBaselineMeters {
                DispatchQueue.main.async { [weak self] in
                    self?.translationBaselineMeters = updatedBaseline
                }
            }
        }
        
        // 3. Notify delegate of current camera pose & heading
        let headingDeg = Double(atan2(-cameraTransform.columns.2.x, cameraTransform.columns.2.z)) * (180.0 / .pi)
        let poseObj = CameraPose(
            frameId: String(format: "frame_%06d.jpg", frameIndexCounter),
            timestampNs: Int64(timestamp * 1_000_000_000.0),
            transformMatrix: cameraTransform,
            trackingState: trackingState
        )
        delegate?.captureManager(self, didUpdatePose: poseObj, headingDeg: headingDeg)
        
        // 1b. Never pass ARFrame.capturedImage to InferenceScheduler (even in preview),
        // so ARKit's CVPixelBufferPool is never starved and VIO tracking never diverges.

        // 4. If recording and not paused, validate reset boundary, ARFrame tracking state, and pose integrity
        guard isRecording && !isPaused else { return }
        guard let writer = self.packageWriter else { return }

        let gateDecision = poseIntegrityGate.evaluate(
            timestamp: timestamp,
            transform: cameraTransform,
            trackingStateText: trackingState,
            isNormal: stateInfo.isNormal
        )
        if let eventType = gateDecision.eventType {
            writer.recordTrackingEvent(
                type: eventType,
                timestampSec: timestamp,
                details: [
                    "reason": gateDecision.reason,
                    "tracking_state": trackingState,
                    "step_m": round(gateDecision.stepMeters * 1000.0) / 1000.0,
                    "rot_deg": round(gateDecision.rotationDeg * 100.0) / 100.0,
                    "dt_s": round(gateDecision.dtSeconds * 10000.0) / 10000.0,
                    "speed_mps": round(gateDecision.speedMps * 100.0) / 100.0
                ]
            )
        }

        if !gateDecision.acceptTrustedPose {
            // Preserve video continuity during transient tracking loss/anomalies without logging untrusted poses
            if gateDecision.recordVideoOnly {
                self.frameIndexCounter += 1
                let frameIdx = self.frameIndexCounter
                writer.frameRecorder.recordFrame(pixelBuffer: pixelBuffer, timestampSec: timestamp, frameIndex: frameIdx) { [weak self] _, success in
                    if !success {
                        DispatchQueue.main.async {
                            self?.droppedFrameCount += 1
                        }
                    }
                }
            }
            return
        }

        let decision = self.keyframeSelector.evaluate(
            transform: cameraTransform,
            timestamp: timestamp,
            trackingState: trackingState
        )
        guard decision.shouldRecord else { return }

        self.frameIndexCounter += 1
        let frameIdx = self.frameIndexCounter
        let frameId = String(format: "frame_%06d.jpg", frameIdx)

        // Check pairwise baseline across recorded keyframes
        for kPos in self.recordedKeyframePositions {
            let d = Double(simd_distance(currentPos, kPos))
            if d > self.maxBaselineDisplacement {
                self.maxBaselineDisplacement = d
            }
        }
        if self.recordedKeyframePositions.count < 400 {
            self.recordedKeyframePositions.append(currentPos)
        }
        let updatedBaseline = round(self.maxBaselineDisplacement * 100.0) / 100.0
        DispatchQueue.main.async { [weak self] in
            self?.translationBaselineMeters = updatedBaseline
        }

        // Copies pixelBuffer synchronously inside recordFrame and encodes async with ARFrame.timestamp
        writer.frameRecorder.recordFrame(pixelBuffer: pixelBuffer, timestampSec: timestamp, frameIndex: frameIdx) { [weak self] _, success in
            if success {
                writer.poseLogger.logPose(
                    frameId: frameId,
                    timestampSec: timestamp,
                    transform: cameraTransform,
                    trackingState: trackingState
                )
                DispatchQueue.main.async {
                    self?.keyframeCount = frameIdx
                    self?.delegate?.captureManager(self!, didRecordKeyframe: frameIdx, total: frameIdx)
                }
            } else {
                DispatchQueue.main.async {
                    self?.droppedFrameCount += 1
                }
            }
        }

        // Record timestamped boundary observations to capture package
        let stablePts = WallBoundaryMapper.shared.getStableBoundaryPoints(minHits: 1)
        if !stablePts.isEmpty {
            writer.recordBoundaryObservations(points: stablePts, timestampSec: timestamp)
        }
    }
    
    public func sessionController(_ controller: ARSessionController, didChangeTrackingState state: ARCamera.TrackingState, message: String, isWarning: Bool) {
        activeTrackingText = message
        isTrackingDegraded = isWarning
        
        if isRecording {
            packageWriter?.recordTrackingEvent(
                type: "TRACKING_STATE_CHANGED",
                timestampSec: ProcessInfo.processInfo.systemUptime,
                details: ["state": message, "is_warning": isWarning]
            )
        }
        delegate?.captureManager(self, didChangeTrackingStatus: message, isWarning: isWarning)
    }
    
    public func sessionControllerWasInterrupted(_ controller: ARSessionController) {
        activeTrackingText = "TRACKING INTERRUPTED"
        isTrackingDegraded = true
        
        if isRecording {
            packageWriter?.recordTrackingEvent(type: "SESSION_INTERRUPTED", timestampSec: ProcessInfo.processInfo.systemUptime)
        }
    }
    
    public func sessionControllerInterruptionEnded(_ controller: ARSessionController) {
        activeTrackingText = "TRACKING RESUMED"
        isTrackingDegraded = false
        
        if isRecording {
            packageWriter?.recordTrackingEvent(type: "SESSION_INTERRUPTION_ENDED", timestampSec: ProcessInfo.processInfo.systemUptime)
        }
    }
#endif

    public func updateBaselineForTesting(distanceMeters: Double) {
        self.maxBaselineDisplacement = distanceMeters
        self.translationBaselineMeters = round(distanceMeters * 100.0) / 100.0
    }
}

// Backward compatibility alias for existing code
public typealias ARCaptureEngine = CaptureSessionManager
public typealias ARCaptureEngineDelegate = CaptureSessionManagerDelegate
