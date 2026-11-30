import SwiftUI

public struct LocalRecordingItem: Identifiable {
    public let id: String
    public let directoryURL: URL
    public let projectName: String
    public let roomName: String
    public let capturedAt: Date
    public let frameCount: Int
    public let durationSeconds: Double
    public let totalBytes: Int64
    public let hasVideo: Bool
    public let hasPoses: Bool
    public let hasCalibration: Bool

    public var formattedSize: String {
        ByteCountFormatter.string(fromByteCount: totalBytes, countStyle: .file)
    }

    public var formattedDuration: String {
        let secs = Int(durationSeconds.rounded())
        let mins = secs / 60
        let rem = secs % 60
        return mins > 0 ? "\(mins)m \(rem)s" : "\(rem)s"
    }
}

public struct RecordingsDashboardView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var recordings: [LocalRecordingItem] = []
    @State private var isLoading = true
    @State private var showDeleteAllConfirm = false
    @State private var pendingDeleteItem: LocalRecordingItem?

    public init() {}

    private var totalUsedBytes: Int64 {
        recordings.reduce(0) { $0 + $1.totalBytes }
    }

    public var body: some View {
        NavigationStack {
            ZStack {
                VastuColors.brandParchment.ignoresSafeArea()

                VStack(spacing: 0) {
                    summaryBanner

                    if isLoading {
                        Spacer()
                        ProgressView("Scanning local recordings...")
                        Spacer()
                    } else if recordings.isEmpty {
                        emptyState
                    } else {
                        List {
                            ForEach(recordings) { item in
                                recordingRow(item)
                                    .listRowBackground(Color.white.opacity(0.85))
                                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                                        Button(role: .destructive) {
                                            deleteRecording(item)
                                        } label: {
                                            Label("Delete", systemImage: "trash")
                                        }
                                    }
                            }
                        }
                        .scrollContentBackground(.hidden)
                        .listStyle(.insetGrouped)
                    }
                }
            }
            .navigationTitle("Local Recordings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Close") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    if !recordings.isEmpty {
                        Button(role: .destructive) {
                            showDeleteAllConfirm = true
                        } label: {
                            Text("Delete All")
                                .foregroundColor(.red)
                        }
                    }
                }
            }
            .onAppear(perform: loadRecordings)
            .refreshable { loadRecordings() }
            .alert("Delete Recording?", isPresented: Binding(
                get: { pendingDeleteItem != nil },
                set: { if !$0 { pendingDeleteItem = nil } }
            )) {
                Button("Cancel", role: .cancel) { pendingDeleteItem = nil }
                Button("Delete", role: .destructive) {
                    if let item = pendingDeleteItem {
                        deleteRecording(item)
                    }
                    pendingDeleteItem = nil
                }
            } message: {
                if let item = pendingDeleteItem {
                    Text("Remove \"\(item.roomName)\" (\(item.formattedSize)) from this iPhone? This cannot be undone.")
                }
            }
            .alert("Delete All Recordings?", isPresented: $showDeleteAllConfirm) {
                Button("Cancel", role: .cancel) {}
                Button("Delete All (\(recordings.count))", role: .destructive) {
                    deleteAllRecordings()
                }
            } message: {
                Text("This will permanently delete all \(recordings.count) local capture packages and free \(ByteCountFormatter.string(fromByteCount: totalUsedBytes, countStyle: .file)).")
            }
        }
    }

    private var summaryBanner: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(recordings.count) Recording\(recordings.count == 1 ? "" : "s") on Device")
                    .font(.headline)
                    .foregroundColor(.primary)
                Text("Storage used: \(ByteCountFormatter.string(fromByteCount: totalUsedBytes, countStyle: .file))")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
            Spacer()
            Button(action: loadRecordings) {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 14, weight: .semibold))
                    .padding(8)
                    .background(Color.black.opacity(0.06))
                    .clipShape(Circle())
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color.white.opacity(0.7))
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Spacer()
            Image(systemName: "tray")
                .font(.system(size: 40))
                .foregroundColor(VastuColors.brandBronze)
            Text("No Saved Recordings")
                .font(.headline)
            Text("Completed captures stored on this iPhone will appear here so you can manage and free storage.")
                .font(.subheadline)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 32)
            Spacer()
        }
    }

    private func recordingRow(_ item: LocalRecordingItem) -> some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(item.roomName)
                    .font(.headline)
                    .foregroundColor(.primary)
                Text(item.projectName)
                    .font(.subheadline)
                    .foregroundColor(.secondary)

                HStack(spacing: 8) {
                    Label(item.formattedSize, systemImage: "internaldrive")
                    if item.durationSeconds > 0 {
                        Label(item.formattedDuration, systemImage: "clock")
                    }
                    if item.frameCount > 0 {
                        Label("\(item.frameCount)f", systemImage: "photo.stack")
                    }
                }
                .font(.caption)
                .foregroundColor(.secondary)

                HStack(spacing: 6) {
                    if item.hasVideo {
                        badge("Video", color: .blue)
                    }
                    if item.hasPoses {
                        badge("ARKit 6-DoF", color: .green)
                    }
                    if item.hasCalibration {
                        badge("Intrinsics", color: .orange)
                    }
                    Text(item.capturedAt, style: .date)
                        .font(.caption2)
                        .foregroundColor(.secondary)
                }
                .padding(.top, 2)
            }

            Spacer()

            Button(role: .destructive) {
                pendingDeleteItem = item
            } label: {
                Image(systemName: "trash")
                    .font(.system(size: 16))
                    .foregroundColor(.red)
                    .padding(8)
            }
            .buttonStyle(.borderless)
        }
        .padding(.vertical, 4)
    }

    private func badge(_ text: String, color: Color) -> some View {
        Text(text)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(color.opacity(0.14))
            .foregroundColor(color)
            .clipShape(Capsule())
    }

    private func loadRecordings() {
        isLoading = true
        DispatchQueue.global(qos: .userInitiated).async {
            let fm = FileManager.default
            let docs = fm.urls(for: .documentDirectory, in: .userDomainMask)[0]
            let entries = (try? fm.contentsOfDirectory(at: docs, includingPropertiesForKeys: [.creationDateKey, .isDirectoryKey])) ?? []

            var loaded: [LocalRecordingItem] = []
            let isoFormatter = ISO8601DateFormatter()

            for url in entries where url.lastPathComponent.hasPrefix("capture_") {
                var isDir: ObjCBool = false
                guard fm.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue else { continue }

                var projectName = "VĀSTU Space"
                var roomName = url.lastPathComponent.replacingOccurrences(of: "capture_", with: "")
                var capturedAt = (try? url.resourceValues(forKeys: [.creationDateKey]).creationDate) ?? Date.distantPast
                var frameCount = 0
                var durationSeconds = 0.0

                let manifestURL = url.appendingPathComponent("manifest.json")
                if let data = try? Data(contentsOf: manifestURL),
                   let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if let p = json["project_name"] as? String, !p.isEmpty { projectName = p }
                    if let r = json["room_name"] as? String, !r.isEmpty { roomName = r }
                    if let fc = json["frame_count"] as? Int { frameCount = fc }
                    if let dur = json["duration_seconds"] as? Double { durationSeconds = dur }
                    if let dateStr = json["captured_at"] as? String, let parsed = isoFormatter.date(from: dateStr) {
                        capturedAt = parsed
                    }
                }

                let size = directorySize(at: url)
                let hasVideo = fm.fileExists(atPath: url.appendingPathComponent("capture.mp4").path)
                let hasPoses = fm.fileExists(atPath: url.appendingPathComponent("camera_poses.jsonl").path)
                let hasCalib = fm.fileExists(atPath: url.appendingPathComponent("calibration.json").path)

                loaded.append(LocalRecordingItem(
                    id: url.lastPathComponent,
                    directoryURL: url,
                    projectName: projectName,
                    roomName: roomName,
                    capturedAt: capturedAt,
                    frameCount: frameCount,
                    durationSeconds: durationSeconds,
                    totalBytes: size,
                    hasVideo: hasVideo,
                    hasPoses: hasPoses,
                    hasCalibration: hasCalib
                ))
            }

            loaded.sort { $0.capturedAt > $1.capturedAt }
            DispatchQueue.main.async {
                self.recordings = loaded
                self.isLoading = false
            }
        }
    }

    private func deleteRecording(_ item: LocalRecordingItem) {
        try? FileManager.default.removeItem(at: item.directoryURL)
        recordings.removeAll { $0.id == item.id }
    }

    private func deleteAllRecordings() {
        for item in recordings {
            try? FileManager.default.removeItem(at: item.directoryURL)
        }
        recordings.removeAll()
    }

    private func directorySize(at url: URL) -> Int64 {
        let fm = FileManager.default
        guard let enumerator = fm.enumerator(at: url, includingPropertiesForKeys: [.fileSizeKey, .isRegularFileKey]) else {
            return 0
        }
        var total: Int64 = 0
        for case let fileURL as URL in enumerator {
            if let values = try? fileURL.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey]),
               values.isRegularFile == true,
               let size = values.fileSize {
                total += Int64(size)
            }
        }
        return total
    }
}
