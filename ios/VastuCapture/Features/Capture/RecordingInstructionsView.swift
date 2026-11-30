import SwiftUI

public struct RecordingInstructionsView: View {
    public let session: CaptureSession
    public let onContinue: () -> Void
    public let onBack: () -> Void

    public init(
        session: CaptureSession,
        onContinue: @escaping () -> Void,
        onBack: @escaping () -> Void
    ) {
        self.session = session
        self.onContinue = onContinue
        self.onBack = onBack
    }

    private struct InstructionStep: Identifiable {
        let id: Int
        let icon: String
        let color: Color
        let title: String
        let detail: String
    }

    private let steps: [InstructionStep] = [
        InstructionStep(
            id: 1,
            icon: "record.circle.fill",
            color: VastuColors.brandBronze,
            title: "Film Wall 1 → Tap Stack",
            detail: "Tap the Brown Round button and slowly film Wall 1, including a corner and bed/furniture. Then tap the Brown Stack button to save Part 1."
        ),
        InstructionStep(
            id: 2,
            icon: "scope",
            color: .green,
            title: "Move & Point Back (Wait for Green)",
            detail: "Walk around the bed to the next spot, then point the phone back at the corner you just filmed until the circle turns GREEN (\"Map locked!\")."
        ),
        InstructionStep(
            id: 3,
            icon: "square.stack.3d.up.fill",
            color: .blue,
            title: "Film Wall 2, 3, 4 (Repeat)",
            detail: "Tap the Green Round button to film the next wall. Tap Stack → Move → Wait for Green → Record for each remaining wall."
        ),
        InstructionStep(
            id: 4,
            icon: "checkmark.circle.fill",
            color: VastuColors.brandSuccess,
            title: "Tap ✓ Checkmark to Finish",
            detail: "When all walls are filmed, tap the green ✓ button. The app stitches every part together into one 3D room and uploads automatically."
        ),
        InstructionStep(
            id: 5,
            icon: "figure.walk",
            color: .orange,
            title: "Aim across the room, not nose-to-wall",
            detail: "In small bedrooms, walk the free U-shaped aisle around the bed and point diagonally across the bed toward far corners and floor edges."
        ),
        InstructionStep(
            id: 6,
            icon: "lightbulb.fill",
            color: .yellow,
            title: "Bright lights & steady hands",
            detail: "Turn on all room lights, move slowly (~1 step/sec), and keep fingers clear of the back camera lens."
        )
    ]

    public var body: some View {
        ZStack {
            VastuColors.brandParchment.ignoresSafeArea()

            VStack(spacing: 0) {
                headerBar

                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        introBanner

                        diagramCard(
                            title: "How Batch Scanning Works (4 Steps)",
                            resourceName: "batch_scan_guide"
                        )

                        diagramCard(
                            title: "Small Bedroom Path (Around a Bed)",
                            resourceName: "small_bedroom_guide"
                        )

                        ForEach(steps) { step in
                            instructionCard(step)
                        }

                        quickTipBox
                    }
                    .padding(16)
                }

                bottomActions
            }
        }
    }

    private var headerBar: some View {
        HStack {
            Button(action: onBack) {
                HStack(spacing: 4) {
                    Image(systemName: "chevron.left")
                    Text("Back")
                }
                .font(.subheadline.weight(.semibold))
                .foregroundColor(VastuColors.brandBronze)
            }
            Spacer()
            Text("How to Record")
                .font(.headline)
            Spacer()
            Text("Step 1 of 2")
                .font(.caption)
                .foregroundColor(.secondary)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Color.white.opacity(0.85))
    }

    private var introBanner: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(session.roomName)
                .font(.title3.bold())
                .foregroundColor(.primary)
            Text("Follow these 6 simple steps while recording so your room comes out sharp and accurate.")
                .font(.subheadline)
                .foregroundColor(.secondary)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.9))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func diagramCard(title: String, resourceName: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.subheadline.bold())
                .foregroundColor(.primary)
            if let path = Bundle.main.path(forResource: resourceName, ofType: "jpg"),
               let uiImg = UIImage(contentsOfFile: path) {
                Image(uiImage: uiImg)
                    .resizable()
                    .scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.95))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func instructionCard(_ step: InstructionStep) -> some View {
        HStack(alignment: .top, spacing: 12) {
            ZStack {
                Circle()
                    .fill(step.color.opacity(0.14))
                    .frame(width: 40, height: 40)
                Image(systemName: step.icon)
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundColor(step.color)
            }

            VStack(alignment: .leading, spacing: 4) {
                Text("\(step.id). \(step.title)")
                    .font(.subheadline.bold())
                    .foregroundColor(.primary)
                Text(step.detail)
                    .font(.footnote)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.9))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var quickTipBox: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "checkmark.seal.fill")
                .foregroundColor(.green)
                .font(.system(size: 18))
            Text("Best rule of thumb: imagine painting the wall with your phone camera — walk sideways smoothly until you have covered every wall.")
                .font(.footnote.weight(.medium))
                .foregroundColor(.primary)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.green.opacity(0.1))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private var bottomActions: some View {
        VStack(spacing: 8) {
            Button(action: onContinue) {
                HStack {
                    Text("Got It, Continue")
                        .font(.headline)
                    Image(systemName: "arrow.right")
                }
                .foregroundColor(.white)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 15)
                .background(VastuColors.brandBronze)
                .clipShape(RoundedRectangle(cornerRadius: 14))
            }
        }
        .padding(16)
        .background(Color.white.opacity(0.9))
    }
}
