import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ReferencePanel: View {
    @ObservedObject var vm: AppViewModel

    private let columns = [
        GridItem(.flexible(), spacing: 10),
        GridItem(.flexible(), spacing: 10)
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("四参考锁定（全批次共享）", systemImage: "lock.shield.fill")
                    .font(.headline)
                Spacer()
                Text("\(vm.lockedRefs.count)/4")
                    .font(.caption.monospacedDigit().bold())
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(vm.allFourReferencesLocked ? Color.green.opacity(0.18) : Color.orange.opacity(0.18))
                    .foregroundColor(vm.allFourReferencesLocked ? .green : .orange)
                    .clipShape(Capsule())
            }

            LazyVGrid(columns: columns, spacing: 10) {
                ForEach(ReferenceSlot.allCases) { slot in
                    ReferenceSlotCard(slot: slot, vm: vm)
                }
            }
        }
        .padding(12)
        .background(Color(NSColor.controlBackgroundColor))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
    }
}

private struct ReferenceSlotCard: View {
    let slot: ReferenceSlot
    @ObservedObject var vm: AppViewModel

    private var locked: LockedReference? { vm.lockedRefs[slot] }
    private var isTargeted: Bool { vm.targetedSlot == slot }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 4) {
                Image(systemName: slot.sfSymbol)
                    .foregroundColor(locked != nil ? .accentColor : .secondary)
                    .font(.caption)
                Text(slot.title)
                    .font(.subheadline.bold())
                    .lineLimit(1)
                Spacer()
                if locked != nil {
                    Image(systemName: "lock.fill")
                        .font(.caption2)
                        .foregroundColor(.green)
                }
            }

            ZStack {
                RoundedRectangle(cornerRadius: 8)
                    .fill(isTargeted ? Color.accentColor.opacity(0.14) : Color(NSColor.windowBackgroundColor))
                    .frame(height: 82)
                    .overlay(
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(
                                isTargeted ? Color.accentColor : (locked != nil ? Color.green.opacity(0.45) : Color.secondary.opacity(0.25)),
                                style: StrokeStyle(lineWidth: isTargeted ? 2 : 1, dash: locked == nil ? [4] : [])
                            )
                    )

                if let ref = locked {
                    if slot.isAudio {
                        VStack(spacing: 6) {
                            HStack(spacing: 8) {
                                Button(action: { vm.toggleAudioPreview() }) {
                                    Image(systemName: vm.isPlayingRefAudio ? "stop.circle.fill" : "play.circle.fill")
                                        .font(.title2)
                                        .foregroundColor(.accentColor)
                                }
                                .buttonStyle(.plain)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(ref.filename)
                                        .font(.caption2.bold())
                                        .lineLimit(1)
                                    if let dur = ref.durationSec {
                                        Text(String(format: "%.1f 秒", dur))
                                            .font(.caption2.monospacedDigit())
                                            .foregroundColor(.secondary)
                                    }
                                }
                            }
                            if let warning = ref.warning {
                                Text(warning)
                                    .font(.system(size: 10))
                                    .foregroundColor(.orange)
                                    .lineLimit(2)
                                    .multilineTextAlignment(.center)
                            }
                        }
                        .padding(6)
                    } else if let nsImg = NSImage(contentsOfFile: ref.path) {
                        Image(nsImage: nsImg)
                            .resizable()
                            .scaledToFill()
                            .frame(height: 82)
                            .clipped()
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                    } else {
                        Text(ref.filename)
                            .font(.caption2)
                            .padding(6)
                    }
                } else {
                    VStack(spacing: 4) {
                        Image(systemName: slot.isAudio ? "arrow.up.doc.fill" : "photo.badge.plus")
                            .font(.title3)
                            .foregroundColor(.secondary)
                        Text("拖拽或点击上传")
                            .font(.caption2)
                            .foregroundColor(.secondary)
                    }
                }
            }
            .contentShape(Rectangle())
            .onTapGesture { openFilePicker() }
            .onDrop(
                of: [UTType.fileURL],
                isTargeted: Binding(
                    get: { vm.targetedSlot == slot },
                    set: { active in
                        if active {
                            vm.targetedSlot = slot
                        } else if vm.targetedSlot == slot {
                            vm.targetedSlot = nil
                        }
                    }
                )
            ) { providers in
                handleDrop(providers)
            }

            HStack {
                Text(slot.subtitle)
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                Spacer()
                if locked != nil {
                    Button("更换") { openFilePicker() }
                        .font(.system(size: 10))
                        .buttonStyle(.link)
                }
            }
        }
        .padding(8)
        .background(Color(NSColor.textBackgroundColor).opacity(0.55))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private func openFilePicker() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.title = "选择「\(slot.title)」参考文件"
        panel.allowedContentTypes = slot.isAudio
            ? [.mp3, .wav, .mpeg4Audio, .audio]
            : [.png, .jpeg, .webP, .image]
        if panel.runModal() == .OK, let url = panel.url {
            vm.setReference(slot: slot, sourceURL: url)
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        guard let provider = providers.first else { return false }
        provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
            guard let data = item as? Data,
                  let url = URL(dataRepresentation: data, relativeTo: nil) else { return }
            Task { @MainActor in
                vm.setReference(slot: slot, sourceURL: url)
            }
        }
        return true
    }
}
