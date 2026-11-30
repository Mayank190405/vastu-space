import Foundation
import AVFoundation
import CoreVideo
import CoreImage
import ImageIO
import UniformTypeIdentifiers

public final class CameraFrameRecorder {
    public let framesDirectory: URL
    public var compressionQuality: Float = 0.85
    
    private var videoWriter: AVAssetWriter?
    private var videoInput: AVAssetWriterInput?
    private var videoAdaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var firstVideoTimestamp: Double?
    private var videoFailure: Error?
    private var batchVideos: [URL] = []
    private var currentBatchURL: URL?
    private var currentBatchFrameCount: Int = 0
    public var videoURL: URL { framesDirectory.deletingLastPathComponent().appendingPathComponent("capture.mp4") }

    private let context = CIContext(options: [.useSoftwareRenderer: false])
    private let encodeQueue = DispatchQueue(label: "com.vastu.capture.frame_encoder", qos: .userInitiated)
    private let queueSemaphore = DispatchSemaphore(value: 4) // Limit outstanding asynchronous encoding tasks to 4 frames
    private var copyPool: CVPixelBufferPool?
    private var copyPoolWidth: Int = 0
    private var copyPoolHeight: Int = 0
    private var copyPoolFormat: OSType = 0
    
    public private(set) var recordedFrameCount: Int = 0
    public private(set) var droppedFrameCount: Int = 0
    
    public init(framesDirectory: URL) throws {
        self.framesDirectory = framesDirectory
        try FileManager.default.createDirectory(at: framesDirectory, withIntermediateDirectories: true)
    }
    
    private func copyPixelBuffer(_ src: CVPixelBuffer) -> CVPixelBuffer? {
        let width = CVPixelBufferGetWidth(src)
        let height = CVPixelBufferGetHeight(src)
        let format = CVPixelBufferGetPixelFormatType(src)

        if copyPool == nil || copyPoolWidth != width || copyPoolHeight != height || copyPoolFormat != format {
            let attrs: [String: Any] = [
                kCVPixelBufferPixelFormatTypeKey as String: format,
                kCVPixelBufferWidthKey as String: width,
                kCVPixelBufferHeightKey as String: height,
                kCVPixelBufferIOSurfacePropertiesKey as String: [:]
            ]
            var pool: CVPixelBufferPool?
            if CVPixelBufferPoolCreate(kCFAllocatorDefault, nil, attrs as CFDictionary, &pool) == kCVReturnSuccess {
                copyPool = pool
                copyPoolWidth = width
                copyPoolHeight = height
                copyPoolFormat = format
            }
        }

        var dstOpt: CVPixelBuffer?
        if let pool = copyPool {
            CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pool, &dstOpt)
        }
        guard let dst = dstOpt else { return nil }

        CVPixelBufferLockBaseAddress(src, .readOnly)
        CVPixelBufferLockBaseAddress(dst, [])
        defer {
            CVPixelBufferUnlockBaseAddress(dst, [])
            CVPixelBufferUnlockBaseAddress(src, .readOnly)
        }

        let planeCount = CVPixelBufferGetPlaneCount(src)
        if planeCount == 0 {
            if let srcBase = CVPixelBufferGetBaseAddress(src), let dstBase = CVPixelBufferGetBaseAddress(dst) {
                let bytesPerRow = min(CVPixelBufferGetBytesPerRow(src), CVPixelBufferGetBytesPerRow(dst))
                let srcStride = CVPixelBufferGetBytesPerRow(src)
                let dstStride = CVPixelBufferGetBytesPerRow(dst)
                for row in 0..<height {
                    memcpy(dstBase.advanced(by: row * dstStride), srcBase.advanced(by: row * srcStride), bytesPerRow)
                }
            }
        } else {
            for plane in 0..<planeCount {
                guard let srcBase = CVPixelBufferGetBaseAddressOfPlane(src, plane),
                      let dstBase = CVPixelBufferGetBaseAddressOfPlane(dst, plane) else { continue }
                let planeH = CVPixelBufferGetHeightOfPlane(src, plane)
                let srcStride = CVPixelBufferGetBytesPerRowOfPlane(src, plane)
                let dstStride = CVPixelBufferGetBytesPerRowOfPlane(dst, plane)
                let copyBytes = min(srcStride, dstStride)
                for row in 0..<planeH {
                    memcpy(dstBase.advanced(by: row * dstStride), srcBase.advanced(by: row * srcStride), copyBytes)
                }
            }
        }
        return dst
    }

    /// Copies pixelBuffer immediately so ARFrame.capturedImage is never retained across async queues,
    /// then asynchronously encodes the copy into capture.mp4 using the exact ARFrame presentation timestamp.
    public func recordFrame(
        pixelBuffer: CVPixelBuffer,
        timestampSec: TimeInterval = ProcessInfo.processInfo.systemUptime,
        frameIndex: Int,
        completion: ((_ frameId: String, _ success: Bool) -> Void)? = nil
    ) {
        let frameId = String(format: "frame_%06d.jpg", frameIndex)

        // Fast tryWait to prevent encoder backpressure from lagging ARKit
        guard queueSemaphore.wait(timeout: .now()) == .success else {
            droppedFrameCount += 1
            completion?(frameId, false)
            return
        }

        guard let ownedBuffer = copyPixelBuffer(pixelBuffer) else {
            queueSemaphore.signal()
            droppedFrameCount += 1
            completion?(frameId, false)
            return
        }

        encodeQueue.async { [weak self] in
            guard let self = self else { return }
            defer {
                self.queueSemaphore.signal()
            }

            do {
                if self.videoWriter == nil {
                    let batchIdx = self.batchVideos.count + 1
                    let batchURL = self.framesDirectory.deletingLastPathComponent().appendingPathComponent(String(format: "batch_%03d.mp4", batchIdx))
                    try? FileManager.default.removeItem(at: batchURL)
                    self.currentBatchURL = batchURL
                    self.currentBatchFrameCount = 0
                    let writer = try AVAssetWriter(outputURL: batchURL, fileType: .mp4)
                    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
                        AVVideoCodecKey: AVVideoCodecType.h264,
                        AVVideoWidthKey: CVPixelBufferGetWidth(ownedBuffer),
                        AVVideoHeightKey: CVPixelBufferGetHeight(ownedBuffer)
                    ])
                    input.expectsMediaDataInRealTime = true
                    guard writer.canAdd(input) else { throw NSError(domain: "VideoCapture", code: 1) }
                    writer.add(input)
                    self.videoAdaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
                    self.videoWriter = writer
                    self.videoInput = input
                    guard writer.startWriting() else { throw writer.error ?? NSError(domain: "VideoCapture", code: 2) }
                    writer.startSession(atSourceTime: .zero)
                    self.firstVideoTimestamp = timestampSec
                }
                if self.videoInput?.isReadyForMoreMediaData == true {
                    let relSec = max(0.0, timestampSec - (self.firstVideoTimestamp ?? timestampSec))
                    let time = CMTime(seconds: relSec, preferredTimescale: 600)
                    if self.videoAdaptor?.append(ownedBuffer, withPresentationTime: time) != true {
                        throw self.videoWriter?.error ?? NSError(domain: "VideoCapture", code: 3)
                    }
                    self.recordedFrameCount += 1
                    self.currentBatchFrameCount += 1
                    completion?(frameId, true)
                } else {
                    self.droppedFrameCount += 1
                    completion?(frameId, false)
                }
            } catch {
                self.videoFailure = error
                self.droppedFrameCount += 1
                completion?(frameId, false)
            }
        }
    }
    
    private func finalizeCurrentBatchWriter() throws {
        flush()
        if let failure = videoFailure { throw failure }
        guard let writer = videoWriter, let input = videoInput, let batchURL = currentBatchURL else {
            return
        }
        input.markAsFinished()
        let finished = DispatchSemaphore(value: 0)
        writer.finishWriting { finished.signal() }
        guard finished.wait(timeout: .now() + 30) == .success, writer.status == .completed else {
            throw writer.error ?? NSError(domain: "VideoCapture", code: 5, userInfo: [NSLocalizedDescriptionKey: "Video encoding did not finish"])
        }
        if currentBatchFrameCount > 0 {
            batchVideos.append(batchURL)
        } else {
            try? FileManager.default.removeItem(at: batchURL)
        }
        videoWriter = nil
        videoInput = nil
        videoAdaptor = nil
        firstVideoTimestamp = nil
        currentBatchURL = nil
        currentBatchFrameCount = 0
    }

    public func startNextBatchVideo() throws {
        try finalizeCurrentBatchWriter()
    }

    public func finishVideo() throws {
        try finalizeCurrentBatchWriter()
        guard !batchVideos.isEmpty else {
            throw NSError(domain: "VideoCapture", code: 4, userInfo: [NSLocalizedDescriptionKey: "No video frames were recorded"])
        }
        try? FileManager.default.removeItem(at: videoURL)
        if batchVideos.count == 1 {
            try FileManager.default.moveItem(at: batchVideos[0], to: videoURL)
            batchVideos.removeAll()
            return
        }

        let composition = AVMutableComposition()
        guard let track = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else {
            throw NSError(domain: "VideoCapture", code: 6, userInfo: [NSLocalizedDescriptionKey: "Failed to create composition track"])
        }
        var cursor = CMTime.zero
        for url in batchVideos {
            let asset = AVURLAsset(url: url)
            if let srcTrack = asset.tracks(withMediaType: .video).first {
                let dur = asset.duration
                try track.insertTimeRange(CMTimeRange(start: .zero, duration: dur), of: srcTrack, at: cursor)
                cursor = CMTimeAdd(cursor, dur)
            }
        }
        guard let exporter = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetPassthrough) else {
            throw NSError(domain: "VideoCapture", code: 7, userInfo: [NSLocalizedDescriptionKey: "Failed to create AVAssetExportSession"])
        }
        exporter.outputURL = videoURL
        exporter.outputFileType = .mp4
        let exported = DispatchSemaphore(value: 0)
        exporter.exportAsynchronously { exported.signal() }
        guard exported.wait(timeout: .now() + 60) == .success, exporter.status == .completed else {
            throw exporter.error ?? NSError(domain: "VideoCapture", code: 8, userInfo: [NSLocalizedDescriptionKey: "Multi-batch video merge failed"])
        }
        for url in batchVideos {
            try? FileManager.default.removeItem(at: url)
        }
        batchVideos.removeAll()
    }

    /// Flushes any pending encode operations before package finalization.
    public func flush() {
        encodeQueue.sync {}
    }
}

