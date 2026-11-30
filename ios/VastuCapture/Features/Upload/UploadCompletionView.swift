import SwiftUI
import UIKit

public struct UploadCompletionView: View {
    public let session: CaptureSession
    public let packageURL: URL
    public let onCompleteAndReset: () -> Void
    public let onRetryRecording: (() -> Void)?
    
    @State private var progress: Double = 0.0
    @State private var uploadStatusText: String = "Hashing package files (SHA-256)..."
    @State private var isComplete: Bool = false
    @State private var serverJobId: String = ""
    @State private var isFailed: Bool = false
    
    public init(
        session: CaptureSession,
        packageURL: URL,
        onCompleteAndReset: @escaping () -> Void,
        onRetryRecording: (() -> Void)? = nil
    ) {
        self.session = session
        self.packageURL = packageURL
        self.onCompleteAndReset = onCompleteAndReset
        self.onRetryRecording = onRetryRecording
    }

    public var body: some View {
        NavigationStack {
            VStack(spacing: 24) {
                Spacer()
                
                // Animated Status Icon
                ZStack {
                    Circle()
                        .fill(isComplete ? VastuColors.brandSuccess.opacity(0.15) : VastuColors.brandBronze.opacity(0.15))
                        .frame(width: 100, height: 100)
                    
                    if isComplete {
                        Image(systemName: "checkmark.seal.fill")
                            .font(.system(size: 48))
                            .foregroundColor(VastuColors.brandSuccess)
                    } else if isFailed {
                        Image(systemName: "exclamationmark.octagon.fill")
                            .font(.system(size: 48))
                            .foregroundColor(VastuColors.brandError)
                    } else {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.system(size: 48))
                            .foregroundColor(VastuColors.brandBronze)
                    }
                }
                
                // Status Header
                VStack(spacing: 6) {
                    Text(isComplete ? "Upload & Handshake Complete" : (isFailed ? "Upload Error" : "Uploading Capture Package"))
                        .font(.system(size: 22, weight: .bold))
                        .foregroundColor(VastuColors.brandText)
                    
                    Text(uploadStatusText)
                        .font(.system(size: 14))
                        .foregroundColor(VastuColors.brandTextMuted)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 24)
                }
                
                // Progress Bar
                if !isComplete && !isFailed {
                    VStack(spacing: 8) {
                        ProgressView(value: progress, total: 1.0)
                            .tint(VastuColors.brandBronze)
                            .scaleEffect(x: 1, y: 2, anchor: .center)
                            .padding(.horizontal, 32)
                        
                        Text("\(Int(progress * 100))%")
                            .font(.system(size: 12, weight: .bold, design: .monospaced))
                            .foregroundColor(VastuColors.brandBronze)
                    }
                }
                
                // Server Acknowledgment Card
                if isComplete {
                    VStack(spacing: 12) {
                        HStack {
                            Text("Reconstruction Pipeline:")
                                .foregroundColor(VastuColors.brandTextMuted)
                            Spacer()
                            Text("Submitted")
                                .foregroundColor(VastuColors.brandSuccess)
                                .fontWeight(.semibold)
                        }
                        Divider()
                        HStack {
                            Text("Reconstruction Job:")
                                .foregroundColor(VastuColors.brandTextMuted)
                            Spacer()
                            Text(serverJobId)
                                .font(.system(.caption, design: .monospaced))
                        }
                        Divider()
                        HStack {
                            Text("Session State:")
                                .foregroundColor(VastuColors.brandTextMuted)
                            Spacer()
                            Text("UPLOAD VERIFIED")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(VastuColors.brandSuccess)
                        }
                    }
                    .font(.system(size: 13))
                    .padding(16)
                    .background(VastuColors.brandIvory)
                    .cornerRadius(12)
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(VastuColors.brandBorder, lineWidth: 1))
                    .padding(.horizontal, 24)
                }
                
                Spacer()
                
                // Done CTA (Only accessible after complete or failure)
                if isComplete {
                    NavigationLink("Review Reconstruction") {
                        MatchedCaptureReview(session: session)
                    }
                    .padding(.horizontal, 20)
                    Button("Scan Next Room / Finish", action: onCompleteAndReset)
                        .buttonStyle(VastuPrimaryButtonStyle())
                        .padding(.horizontal, 20)
                        .padding(.bottom, 24)
                } else if isFailed {
                    VStack(spacing: 12) {
                        Button("Retry Upload") {
                            uploadCapture()
                        }
                        .buttonStyle(VastuPrimaryButtonStyle())
                        
                        if let retryRecording = onRetryRecording {
                            Button(action: retryRecording) {
                                HStack(spacing: 6) {
                                    Image(systemName: "camera.viewfinder")
                                    Text("Retry Recording (Record New Take)")
                                        .font(.system(size: 15, weight: .bold))
                                }
                                .foregroundColor(VastuColors.brandBronze)
                                .padding(.vertical, 8)
                            }
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 24)
                }
            }
            .background(VastuColors.brandParchment.ignoresSafeArea())
            .onAppear {
                if !isComplete && !isFailed {
                    uploadCapture()
                }
            }
        }
    }
    
    private func uploadCapture() {
        isFailed = false
        isComplete = false
        progress = 0.0
        uploadStatusText = "Verifying cryptographic checksums.sha256..."
        
        Task {
            do {
                let jobID = try await SessionAPIClient.shared.uploadVideo(session: session, packageURL: packageURL) { value, message in
                    DispatchQueue.main.async { self.progress = value; self.uploadStatusText = message }
                }
                await MainActor.run {
                    self.serverJobId = jobID
                    self.progress = 1
                    self.isComplete = true
                    self.uploadStatusText = "Video verified and submitted. Open Reconstruction Review to check progress."
                }
            } catch {
                await MainActor.run { self.isFailed = true; self.uploadStatusText = error.localizedDescription }
            }
        }
    }
}

private struct MatchedCaptureReview: View {
    let session: CaptureSession

    private struct Comparison: Identifiable {
        let id: Int
        let image: UIImage
    }

    @State private var comparisons: [Comparison] = []
    @State private var message = ""
    @State private var isLoading = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if isLoading {
                    ProgressView("Checking reconstruction…")
                }
                if !message.isEmpty {
                    Text(message)
                }
                ForEach(comparisons) { comparison in
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Frame \(comparison.id)").font(.headline)
                        HStack {
                            Text("Capture")
                            Spacer()
                            Text("Reconstructed mesh")
                        }
                        .font(.caption)
                        Image(uiImage: comparison.image)
                            .resizable()
                            .scaledToFit()
                            .accessibilityLabel("Source frame and reconstructed mesh from the same viewpoint")
                    }
                }
            }
            .padding(20)
        }
        .navigationTitle("Reconstruction Review")
        .toolbar {
            Button("Refresh", systemImage: "arrow.clockwise") {
                Task { await load() }
            }
            .disabled(isLoading)
        }
        .task { await load() }
        .refreshable { await load() }
    }

    @MainActor private func load() async {
        guard !isLoading else { return }
        isLoading = true
        message = ""
        defer { isLoading = false }
        do {
            let client = SessionAPIClient.shared
            let report = try await client.matchedViewReport(session: session)
            comparisons = []
            switch report.status {
            case "ready":
                guard let frames = report.views, !frames.isEmpty else {
                    message = "This reconstruction has no comparison images."
                    return
                }
                var results: [Comparison] = []
                for frame in frames {
                    let data = try await client.matchedViewData(session: session, frameIndex: frame.frameIndex)
                    guard let image = UIImage(data: data) else { throw URLError(.cannotDecodeContentData) }
                    results.append(Comparison(id: frame.id, image: image))
                }
                comparisons = results
            case "processing":
                message = "Your room is still processing. Refresh to check for comparison images."
            case "failed":
                message = "This scan did not pass reconstruction. Check the project dashboard for details."
            default:
                message = "This reconstruction has no comparison images."
            }
        } catch is CancellationError {
            return
        } catch {
            message = error.localizedDescription
        }
    }
}
