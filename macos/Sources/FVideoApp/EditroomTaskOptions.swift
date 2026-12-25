import SwiftUI

struct EditroomTaskOptions: View {
    @ObservedObject var vm: AppViewModel
    let row: TaskRowItem

    @ViewBuilder var body: some View {
        if EditroomBridge.application != nil, let source = row.editableVideo {
            Group {
                if let scored = row.availableScoredVideo, scored != source {
                    Button("剪辑配乐版") { Task { await vm.openTimeline(row, path: scored) } }
                }
                Button("从视频打开，不导入字幕") {
                    Task { await vm.openTimeline(row, path: source, mode: .bare) }
                }
                Button("从视频和中英文 SRT 打开") {
                    Task { await vm.openTimeline(row, path: source, mode: .captions) }
                }
                if row.availableVideo != nil {
                    Divider()
                    Button("FFmpeg 去字幕…") { vm.openSubtitleRemoval(row: row) }
                    Menu("FVideo 工具") {
                        Button("智能字幕与双语翻译") { vm.openTaskTools(row, tab: 1) }
                        Button("语音工作台与人声分离") { vm.openTaskTools(row, tab: 2) }
                        Button("素材与图层") { vm.openTaskTools(row, tab: 3) }
                        Button("画面、合并与恢复原片") { vm.openTaskTools(row) }
                        Button("贴纸") { vm.openTaskTools(row, tab: 4) }
                        Button("特效") { vm.openTaskTools(row, tab: 5) }
                    }
                    Button("导入已导出的成片…") { vm.importTimelineExport(row) }
                }
            }.disabled(row.run.isActive || vm.preparingEditroom || vm.isPostEditing || vm.postEditJobId != nil)
        }
    }
}
