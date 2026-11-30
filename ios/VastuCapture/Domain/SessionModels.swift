import Foundation

public enum SessionState: String, Codable, CaseIterable {
    case unauthorized = "UNAUTHORIZED"
    case qrScanning = "QR_SCANNING"
    case qrValidating = "QR_VALIDATING"
    case authorized = "AUTHORIZED"
    case deviceCheck = "DEVICE_CHECK"
    case ready = "READY"
    case recording = "RECORDING"
    case paused = "PAUSED"
    case trackingRecovery = "TRACKING_RECOVERY"
    case validatingCapture = "VALIDATING_CAPTURE"
    case rescanRequired = "RESCAN_REQUIRED"
    case finalizing = "FINALIZING"
    case uploadPending = "UPLOAD_PENDING"
    case uploading = "UPLOADING"
    case uploadFailed = "UPLOAD_FAILED"
    case completed = "COMPLETED"
    case expired = "EXPIRED"
    case revoked = "REVOKED"
    
    public var isRecordingActive: Bool {
        return self == .recording || self == .paused || self == .trackingRecovery
    }
}

public struct CaptureSession: Codable, Identifiable {
    public let id: String
    public let projectId: String
    public let projectName: String
    public let roomId: String
    public let roomName: String
    public let operatorName: String?
    public let createdAt: Date
    public let expiresAt: Date
    public var state: SessionState
    public let grantToken: String
    public let uploadURL: String?
    public let maxDurationSeconds: Int
    
    public var isExpired: Bool {
        return Date() > expiresAt
    }
    
    public init(
        id: String,
        projectId: String,
        projectName: String,
        roomId: String,
        roomName: String,
        operatorName: String? = nil,
        createdAt: Date = Date(),
        expiresAt: Date = Date().addingTimeInterval(3600),
        state: SessionState = .authorized,
        grantToken: String,
        uploadURL: String? = nil,
        maxDurationSeconds: Int = 180
    ) {
        self.id = id
        self.projectId = projectId
        self.projectName = projectName
        self.roomId = roomId
        self.roomName = roomName
        self.operatorName = operatorName
        self.createdAt = createdAt
        self.expiresAt = expiresAt
        self.state = state
        self.grantToken = grantToken
        self.uploadURL = uploadURL
        self.maxDurationSeconds = maxDurationSeconds
    }
}

public struct SessionAuthorization: Codable {
    public let sessionId: String
    public let grantToken: String
    public let issuedAt: Date
    public let expiresAt: Date
    public let signature: String
    
    public var isValid: Bool {
        return Date() < expiresAt && !grantToken.isEmpty
    }
}

public struct DeviceReadinessStatus {
    public var hasCameraPermission: Bool = false
    public var hasARWorldTracking: Bool = false
    public var availableStorageMB: Int64 = 0
    public var batteryLevel: Float = 1.0
    public var thermalStateNominal: Bool = true
    
    public var isReadyToCapture: Bool {
        return hasCameraPermission && hasARWorldTracking && availableStorageMB >= 500
    }
}


struct GuidedFloorPlan: Decodable {
    struct Point: Decodable, Equatable {
        let x: Double
        let y: Double

        func distance(toSegmentFrom start: Point, to end: Point) -> Double {
            let dx = end.x - start.x
            let dy = end.y - start.y
            let lengthSquared = dx * dx + dy * dy
            guard lengthSquared > 0 else { return hypot(x - start.x, y - start.y) }
            let fraction = max(0, min(1, ((x - start.x) * dx + (y - start.y) * dy) / lengthSquared))
            return hypot(x - start.x - fraction * dx, y - start.y - fraction * dy)
        }
    }

    struct Shape: Decodable {
        let id: String
        let type: String
        let label: String?
        let points: [Point]?
        let x: Double?
        let y: Double?
        let width: Double?
        let height: Double?

        var roomBoundary: [Point] {
            guard type == "room" || type == "polygon" else { return [] }
            if let points, points.count >= 3 {
                return points.first == points.last ? Array(points.dropLast()) : points
            }
            guard let x, let y, let width, let height, width > 0, height > 0 else { return [] }
            return [
                Point(x: x, y: y), Point(x: x + width, y: y),
                Point(x: x + width, y: y + height), Point(x: x, y: y + height)
            ]
        }
    }

    struct Step: Identifiable {
        let id: String
        let roomID: String
        let roomName: String
        let kind: String
        let title: String
        let instruction: String
        let wall: [Point]
        let doorwayID: String?
    }

    let objects: [Shape]
    let planRevision: String?

    func captureSteps() -> [Step] {
        let rooms = objects.filter { $0.roomBoundary.count >= 3 }
        let doors = objects.compactMap { shape -> (id: String, point: Point)? in
            guard shape.type == "door", let points = shape.points, points.count >= 2 else { return nil }
            return (shape.id, Point(x: (points[0].x + points[1].x) / 2, y: (points[0].y + points[1].y) / 2))
        }
        let connections = doors.map { door in
            let adjacent = rooms.indices.filter { index in
                let boundary = rooms[index].roomBoundary
                return boundary.indices.contains { edge in
                    door.point.distance(toSegmentFrom: boundary[edge], to: boundary[(edge + 1) % boundary.count]) <= 12
                }
            }
            return (door: door, rooms: adjacent)
        }

        var steps: [Step] = []
        var visited: Set<Int> = []

        func addStep(room index: Int, kind: String, title: String, instruction: String,
                     wall: [Point] = [], doorwayID: String? = nil) {
            let room = rooms[index]
            steps.append(Step(
                id: "\(room.id):\(steps.count)", roomID: room.id, roomName: room.label ?? "Room \(index + 1)",
                kind: kind, title: title, instruction: instruction, wall: wall, doorwayID: doorwayID
            ))
        }

        func scan(_ index: Int, entry: Point?) {
            visited.insert(index)
            var boundary = rooms[index].roomBoundary
            let signedArea = boundary.indices.reduce(0.0) { area, edge in
                let start = boundary[edge]
                let end = boundary[(edge + 1) % boundary.count]
                return area + start.x * end.y - end.x * start.y
            }
            if signedArea < 0 { boundary.reverse() }
            let firstEdge = entry.flatMap { point in
                boundary.indices.min { left, right in
                    point.distance(toSegmentFrom: boundary[left], to: boundary[(left + 1) % boundary.count]) <
                    point.distance(toSegmentFrom: boundary[right], to: boundary[(right + 1) % boundary.count])
                }
            } ?? 0

            addStep(room: index, kind: "entry", title: "Entry overview",
                    instruction: "From the doorway, step into the room slowly and keep the door frame and a room corner in view.")
            for offset in boundary.indices {
                let edge = (firstEdge + offset) % boundary.count
                addStep(room: index, kind: "wall", title: "Wall \(offset + 1) of \(boundary.count)",
                        instruction: "Move sideways from corner to corner. Keep part of the previous wall in the opening shot.",
                        wall: [boundary[edge], boundary[(edge + 1) % boundary.count]])
            }
            addStep(room: index, kind: "floor", title: "Floor",
                    instruction: "Tilt down and walk slowly. Keep the floor, baseboards, and nearby furniture in view.")
            addStep(room: index, kind: "ceiling", title: "Ceiling",
                    instruction: "Tilt up and move slowly. Keep a ceiling edge and part of the wall in view.")
            addStep(room: index, kind: "objects", title: "Fixtures and furniture",
                    instruction: "Capture a second angle on fixtures or furniture hidden during the wall passes.")
            for connection in connections where connection.rooms.count == 2 && connection.rooms.contains(index) {
                guard let next = connection.rooms.first(where: { $0 != index }), !visited.contains(next) else { continue }
                addStep(room: next, kind: "transition", title: "Walk through the doorway",
                        instruction: "Keep recording across the threshold. Show the same door frame from both sides.",
                        doorwayID: connection.door.id)
                scan(next, entry: connection.door.point)
                if visited.count < rooms.count {
                    addStep(room: index, kind: "transition", title: "Return through the doorway",
                            instruction: "Walk back across the same threshold while keeping the door frame in view.",
                            doorwayID: connection.door.id)
                }
            }
        }

        if let entrance = connections.first(where: { $0.rooms.count == 1 }), let start = entrance.rooms.first {
            scan(start, entry: entrance.door.point)
        }
        for index in rooms.indices where !visited.contains(index) {
            if !steps.isEmpty {
                addStep(room: index, kind: "unlinked_transition", title: "Move to the next room",
                        instruction: "Follow the actual route to this room while recording the connecting space.")
            }
            scan(index, entry: nil)
        }
        return steps
    }
}
