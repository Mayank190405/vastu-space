import Foundation
import Combine

#if os(iOS) || targetEnvironment(simulator)
import ARKit

public protocol ARSessionControllerDelegate: AnyObject {
    func sessionController(_ controller: ARSessionController, didUpdateFrame frame: ARFrame)
    func sessionController(_ controller: ARSessionController, didChangeTrackingState state: ARCamera.TrackingState, message: String, isWarning: Bool)
    func sessionControllerWasInterrupted(_ controller: ARSessionController)
    func sessionControllerInterruptionEnded(_ controller: ARSessionController)
}

public final class ARSessionController: NSObject, ObservableObject, ARSessionDelegate {
    public let session = ARSession()
    public weak var delegate: ARSessionControllerDelegate?
    private let arDelegateQueue = DispatchQueue(label: "com.vastu.capture.ar_delegate", qos: .userInteractive)
    
    @Published public private(set) var trackingStateText: String = "INITIALIZING"
    @Published public private(set) var isTrackingWarning: Bool = false
    @Published public private(set) var isSessionRunning: Bool = false
    @Published public private(set) var isRelocalizing: Bool = false
    @Published public private(set) var isTrackingNormal: Bool = false
    public private(set) var lastResetTimestamp: TimeInterval = 0
    
    public override init() {
        super.init()
        session.delegate = self
        session.delegateQueue = arDelegateQueue
    }
    
    deinit {
        stopSession()
    }
    
    public func startSession() {
        guard ARWorldTrackingConfiguration.isSupported else {
            trackingStateText = "ARWorldTracking Not Supported"
            isTrackingWarning = true
            return
        }
        
        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity // Aligns +Y strictly with physical gravity, meter metric units
        config.planeDetection = [.horizontal]
        // Keep Apple default autofocus enabled for stable VIO feature lock across room depths
        
        session.run(config, options: [.resetTracking, .removeExistingAnchors])
        isSessionRunning = true
    }

    @discardableResult
    public func resetSessionForRecording() -> TimeInterval {
        let resetTs = ProcessInfo.processInfo.systemUptime
        lastResetTimestamp = resetTs
        DispatchQueue.main.async {
            self.trackingStateText = "INITIALIZING"
            self.isTrackingWarning = true
            self.isTrackingNormal = false
            self.isRelocalizing = false
        }
        guard ARWorldTrackingConfiguration.isSupported else { return resetTs }
        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity
        config.planeDetection = [.horizontal]
        session.run(config, options: [.resetTracking, .removeExistingAnchors])
        isSessionRunning = true
        return resetTs
    }

    public func captureCurrentWorldMap(completion: @escaping (Result<ARWorldMap, Error>) -> Void) {
        session.getCurrentWorldMap { worldMap, error in
            if let map = worldMap {
                completion(.success(map))
            } else {
                completion(.failure(error ?? NSError(domain: "ARWorldMap", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not capture ARWorldMap; scan more textured corners first."])))
            }
        }
    }

    public func relocalize(with worldMap: ARWorldMap) {
        guard ARWorldTrackingConfiguration.isSupported else { return }
        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity
        config.planeDetection = [.horizontal]
        config.initialWorldMap = worldMap
        DispatchQueue.main.async {
            self.isRelocalizing = true
            self.isTrackingNormal = false
            self.trackingStateText = "RELOCALIZING"
            self.isTrackingWarning = true
        }
        session.run(config, options: [.resetTracking, .removeExistingAnchors])
        isSessionRunning = true
    }
    
    public func pauseSession() {
        session.pause()
        isSessionRunning = false
    }
    
    public func stopSession() {
        session.pause()
        isSessionRunning = false
    }
    
    // MARK: - ARSessionDelegate
    public func session(_ session: ARSession, didUpdate frame: ARFrame) {
        delegate?.sessionController(self, didUpdateFrame: frame)
    }
    
    public func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
        let info = Self.describeTrackingState(camera.trackingState)
        DispatchQueue.main.async {
            self.trackingStateText = info.text
            self.isTrackingWarning = info.isWarning
            self.isTrackingNormal = info.isNormal
            self.isRelocalizing = info.isRelocalizing
        }
        delegate?.sessionController(self, didChangeTrackingState: camera.trackingState, message: info.text, isWarning: info.isWarning)
    }
    
    public func sessionWasInterrupted(_ session: ARSession) {
        DispatchQueue.main.async {
            self.trackingStateText = "TRACKING INTERRUPTED"
            self.isTrackingWarning = true
        }
        delegate?.sessionControllerWasInterrupted(self)
    }
    
    public func sessionInterruptionEnded(_ session: ARSession) {
        DispatchQueue.main.async {
            self.trackingStateText = "RECOVERING TRACKING..."
            self.isTrackingWarning = true
        }
        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity
        config.planeDetection = [.horizontal]
        session.run(config, options: [])
        delegate?.sessionControllerInterruptionEnded(self)
    }
    
    public func session(_ session: ARSession, didFailWithError error: Error) {
        DispatchQueue.main.async {
            self.trackingStateText = "AR ERROR: \(error.localizedDescription)"
            self.isTrackingWarning = true
        }
    }
    
    public static func describeTrackingState(_ state: ARCamera.TrackingState) -> (text: String, isWarning: Bool, isNormal: Bool, isRelocalizing: Bool) {
        switch state {
        case .normal:
            return ("NORMAL", false, true, false)
        case .notAvailable:
            return ("TRACKING UNAVAILABLE", true, false, false)
        case .limited(let reason):
            switch reason {
            case .initializing:
                return ("INITIALIZING", true, false, false)
            case .excessiveMotion:
                return ("EXCESSIVE MOTION", true, false, false)
            case .insufficientFeatures:
                return ("INSUFFICIENT FEATURES", true, false, false)
            case .relocalizing:
                return ("RELOCALIZING", true, false, true)
            @unknown default:
                return ("LIMITED TRACKING", true, false, false)
            }
        }
    }

    private func parseTrackingState(_ state: ARCamera.TrackingState) -> (String, Bool) {
        let info = Self.describeTrackingState(state)
        return (info.text, info.isWarning)
    }
}

#else

// MARK: - macOS Test Stub
public protocol ARSessionControllerDelegate: AnyObject {}

public final class ARSessionController: NSObject, ObservableObject {
    public weak var delegate: ARSessionControllerDelegate?
    @Published public private(set) var trackingStateText: String = "NORMAL"
    @Published public private(set) var isTrackingWarning: Bool = false
    @Published public private(set) var isSessionRunning: Bool = false
    @Published public private(set) var isTrackingNormal: Bool = true
    
    public func startSession() { isSessionRunning = true }
    @discardableResult
    public func resetSessionForRecording() -> TimeInterval { return ProcessInfo.processInfo.systemUptime }
    public func pauseSession() { isSessionRunning = false }
    public func stopSession() { isSessionRunning = false }
}

#endif
