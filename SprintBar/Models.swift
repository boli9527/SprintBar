import AppKit
import Combine
import Foundation
import SwiftUI

struct AppStatePayload: Codable {
    let ok: Bool
    let offlineCache: Bool?
    let error: String?
    let syncedAt: String?
    let activePageID: String?
    let dirtyCount: Int?
    let syncMessage: String?
    let syncError: String?
    let iterations: [IterationPayload]?

    enum CodingKeys: String, CodingKey {
        case ok
        case offlineCache = "offline_cache"
        case error
        case syncedAt = "synced_at"
        case activePageID = "active_page_id"
        case dirtyCount = "dirty_count"
        case syncMessage = "sync_message"
        case syncError = "sync_error"
        case iterations
    }
}

struct PlatformSubItem: Codable, Identifiable, Equatable {
    var id: String { subID }
    let subID: String
    let platform: String
    let done: Bool
    let doneDate: String
    let dirty: Bool

    enum CodingKeys: String, CodingKey {
        case subID = "sub_id"
        case platform
        case done
        case doneDate = "done_date"
        case dirty
    }
}

struct TaskLink: Codable, Identifiable, Equatable, Hashable {
    var id: String { url }
    let label: String
    let title: String
    let url: String
    let kind: String
    let fromWiki: Bool?

    enum CodingKeys: String, CodingKey {
        case label
        case title
        case url
        case kind
        case fromWiki = "from_wiki"
    }
}

struct IterationPayload: Codable, Identifiable {
    var id: String { pageID.isEmpty ? title : pageID }
    let pageID: String
    let title: String
    let iterationDate: String
    let daysRemaining: Int?
    let qaDate: String?
    let qaDaysRemaining: Int?
    let qaDevDays: Int?
    let qaEstimated: Bool?
    let pageURL: String
    let dirtyCount: Int?
    let localChangeCount: Int?
    let tasks: [TaskItem]

    enum CodingKeys: String, CodingKey {
        case pageID = "page_id"
        case title
        case iterationDate = "iteration_date"
        case daysRemaining = "days_remaining"
        case qaDate = "qa_date"
        case qaDaysRemaining = "qa_days_remaining"
        case qaDevDays = "qa_dev_days"
        case qaEstimated = "qa_estimated"
        case pageURL = "page_url"
        case dirtyCount = "dirty_count"
        case localChangeCount = "local_change_count"
        case tasks
    }

    // 多端任务按可逐个打钩的子条目数统计，单端任务记 1 项，勾完任意一端顶部进度立刻更新
    var totalCount: Int { tasks.reduce(0) { $0 + $1.checkableTotal } }
    var doneCount: Int { tasks.reduce(0) { $0 + $1.checkableDone } }
    var todoCount: Int { totalCount - doneCount }
    var progress: Double { totalCount == 0 ? 1.0 : Double(doneCount) / Double(totalCount) }
    var totalEffort: Double { tasks.reduce(0.0) { $0 + $1.effortDays } }
    var doneEffort: Double { tasks.reduce(0.0) { $0 + $1.completedEffort } }
    var dirtyTasksCount: Int { tasks.filter { $0.dirty }.count }
    var localChangedTasksCount: Int { tasks.filter { $0.hasLocalChange == true || $0.dirty }.count }
}

struct TaskItem: Codable, Identifiable, Equatable {
    var id: String { taskID }
    let taskID: String
    let pageID: String
    let ticketID: String
    let groupTitle: String
    let subtaskTitle: String
    let rawSubtask: String
    let platforms: [String]
    let effortDays: Double
    let effortText: String
    let branch: String
    let note: String?
    let bannerRaw: String?
    let pageURL: String?
    let links: [TaskLink]?
    let wikiDone: Bool
    let wikiDoneDate: String
    let done: Bool
    let doneDate: String
    let dirty: Bool
    let hasLocalChange: Bool?
    let subItems: [PlatformSubItem]?

    enum CodingKeys: String, CodingKey {
        case taskID = "task_id"
        case pageID = "page_id"
        case ticketID = "ticket_id"
        case groupTitle = "group_title"
        case subtaskTitle = "subtask_title"
        case rawSubtask = "raw_subtask"
        case platforms
        case effortDays = "effort_days"
        case effortText = "effort_text"
        case branch
        case note
        case bannerRaw = "banner_raw"
        case pageURL = "page_url"
        case links
        case wikiDone = "wiki_done"
        case wikiDoneDate = "wiki_done_date"
        case done
        case doneDate = "done_date"
        case dirty
        case hasLocalChange = "has_local_change"
        case subItems = "sub_items"
    }

    var resolvedSubItems: [PlatformSubItem] { subItems ?? [] }
    var isMultiPlatform: Bool { resolvedSubItems.count >= 2 }
    var checkableTotal: Int { isMultiPlatform ? resolvedSubItems.count : 1 }
    var checkableDone: Int {
        if isMultiPlatform {
            return resolvedSubItems.filter { $0.done }.count
        }
        return done ? 1 : 0
    }
    var isPartiallyDone: Bool {
        isMultiPlatform && checkableDone > 0 && checkableDone < checkableTotal
    }
    var completedEffort: Double {
        if isMultiPlatform {
            return effortDays * Double(checkableDone) / Double(max(1, checkableTotal))
        }
        return done ? effortDays : 0.0
    }

    var resolvedLinks: [TaskLink] { links ?? [] }
    var hasExplicitWikiLinks: Bool { resolvedLinks.contains(where: { $0.fromWiki == true }) }
    var cleanNote: String { (note ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var cleanBannerRaw: String { (bannerRaw ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }

    var hasExpandableDetails: Bool {
        !resolvedLinks.isEmpty || !cleanNote.isEmpty || (!cleanBannerRaw.isEmpty && cleanBannerRaw != subtaskTitle) || !(pageURL ?? "").isEmpty
    }

    var copyableTaskText: String {
        let platPrefix = platforms.isEmpty ? "" : "【\(platforms.joined(separator: "/"))】"
        var header = "\(platPrefix)\(subtaskTitle)"
        var meta: [String] = []
        if !ticketID.isEmpty { meta.append(ticketID) }
        if !groupTitle.isEmpty && groupTitle != subtaskTitle { meta.append(groupTitle) }
        if !meta.isEmpty {
            header += "（\(meta.joined(separator: " · "))）"
        }
        return header
    }

    var gitCommitPrefix: String {
        let platTag = platforms.isEmpty ? "" : "【\(platforms.first ?? "")】"
        let reqName = (!groupTitle.isEmpty ? groupTitle : subtaskTitle)
            .replacingOccurrences(of: " ", with: "")
        let detail = subtaskTitle.replacingOccurrences(of: " ", with: "")
        if !ticketID.isEmpty {
            return "\(ticketID)-\(reqName)-\(platTag)\(detail)"
        }
        return "\(reqName)-\(platTag)\(detail)"
    }
}

struct ReportPayload: Codable {
    let ok: Bool
    let period: String
    let days: Int
    let markdown: String
    let completedItems: [String]
    let nextWeekItems: [String]
    let repoCount: Int
    let commitCount: Int
    let wikiOK: Bool
    let wikiTitle: String
    let wikiTaskCount: Int
    let warning: String
    let reportPath: String
    let generatedAt: String

    enum CodingKeys: String, CodingKey {
        case ok, period, days, markdown, warning
        case completedItems = "completed_items"
        case nextWeekItems = "next_week_items"
        case repoCount = "repo_count"
        case commitCount = "commit_count"
        case wikiOK = "wiki_ok"
        case wikiTitle = "wiki_title"
        case wikiTaskCount = "wiki_task_count"
        case reportPath = "report_path"
        case generatedAt = "generated_at"
    }
}

struct EditableConfig {
    var wikiPageID: String = "118637921"
    var wikiPAT: String = ""
    var ownerKeywords: String = ""
    var workspaceDir: String = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("projects").path
    var gitAuthors: String = NSUserName()
    var wikiNoProxy: Bool = false
}

enum MainTab: String, CaseIterable {
    case tasks = "迭代任务"
    case report = "本周周报"
}

enum TaskFilter: String, CaseIterable {
    case all = "全部"
    case todo = "未完成"
    case done = "已完成"
}

struct ToastBanner: Equatable {
    let message: String
    let isError: Bool
}

@MainActor
final class SprintViewModel: ObservableObject {
    @Published var iterations: [IterationPayload] = []
    @Published var selectedPageID: String = ""
    @Published var selectedTab: MainTab = .tasks
    @Published var taskFilter: TaskFilter = .all
    @Published var reportDays: Int = 7

    @Published var isLoadingWiki: Bool = false
    @Published var isSyncingWiki: Bool = false
    @Published var isGeneratingReport: Bool = false
    @Published var isOfflineCache: Bool = false
    @Published var syncedAt: String = ""
    @Published var errorMessage: String = ""
    @Published var toast: ToastBanner? = nil

    @Published var report: ReportPayload? = nil
    @Published var copiedFeedback: Bool = false

    @Published var showSettings: Bool = false
    @Published var editableConfig: EditableConfig = EditableConfig()

    // 远程版本检测与一键热更新状态
    @Published var availableUpdate: AppUpdateInfo? = nil
    @Published var isCheckingUpdate: Bool = false
    @Published var isInstallingUpdate: Bool = false

    // 回调给菜单栏 StatusItem 更新顶部进度文字与徽标（含新版本提示）
    var onStatusUpdate: ((Int, Int, Int, String, String?) -> Void)?

    private var autoSyncTimer: Timer?
    private var updateCheckTimer: Timer?
    private var lastSyncDate: Date?
    private var toastDismissTask: Task<Void, Never>?

    var currentAppVersion: String {
        AppUpdater.currentVersion
    }

    private var configFileURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/weekly-report/config.env")
    }

    // 兼容 Intel / Apple Silicon / 系统自带 Python，支持 App 作为独立 DMG 分发到任意 Mac
    private var resolvedPythonPath: String {
        let candidates = [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            return path
        }
        return "/usr/bin/python3"
    }

    // 优先使用打包进 SprintBar.app/Contents/Resources 的内嵌脚本，确保拖进 /Applications 或分发 DMG 后完全独立运行
    private var resolvedScriptPath: String {
        if let bundled = Bundle.main.path(forResource: "weekly_report", ofType: "py"),
           FileManager.default.fileExists(atPath: bundled) {
            return bundled
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("projects/weekly-report/weekly_report.py").path
    }

    var currentIteration: IterationPayload? {
        if let hit = iterations.first(where: { $0.pageID == selectedPageID }) {
            return hit
        }
        return iterations.first
    }

    var totalDirtyCount: Int {
        iterations.reduce(0) { $0 + $1.dirtyTasksCount }
    }

    var needsPATSetup: Bool {
        editableConfig.wikiPAT.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    init() {
        loadEditableConfig()
        startAutoSyncScheduler()
        NotificationCenter.default.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.refreshIfStale()
            }
        }
    }

    deinit {
        autoSyncTimer?.invalidate()
        updateCheckTimer?.invalidate()
    }

    func bootstrap() {
        loadEditableConfig()
        // 先秒开本地缓存，再静默联网拉取最新 Wiki 任务，兼顾速度与实时性
        Task {
            await loadState(cacheOnly: true, silent: true)
            await loadState(cacheOnly: false, silent: true)
        }
        // 启动后延迟 2.5 秒静默检查 GitHub 远程更新，并开启每 4 小时定时巡检
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            await checkForUpdates(silent: true)
        }
    }

    func startAutoSyncScheduler() {
        autoSyncTimer?.invalidate()
        // 每 30 分钟静默同步一次百联 Wiki 最新任务
        autoSyncTimer = Timer.scheduledTimer(withTimeInterval: 30 * 60, repeats: true) { [weak self] _ in
            Task { @MainActor in
                await self?.loadState(cacheOnly: false, silent: true)
            }
        }
        updateCheckTimer?.invalidate()
        // 每 4 小时静默巡检一次 GitHub 新版本
        updateCheckTimer = Timer.scheduledTimer(withTimeInterval: 4 * 3600, repeats: true) { [weak self] _ in
            Task { @MainActor in
                await self?.checkForUpdates(silent: true)
            }
        }
    }

    func checkForUpdates(silent: Bool = false) async {
        if isCheckingUpdate || isInstallingUpdate { return }
        isCheckingUpdate = true
        defer { isCheckingUpdate = false }
        do {
            let latest = try await AppUpdater.fetchLatestRelease()
            if AppUpdater.isNewerVersion(remote: latest.version, current: currentAppVersion) {
                availableUpdate = latest
                notifyStatusBar()
                if !silent {
                    showToast("发现新版本 v\(latest.version)，可点击一键更新", isError: false)
                }
            } else {
                availableUpdate = nil
                notifyStatusBar()
                if !silent {
                    showToast("当前已是最新版本（v\(currentAppVersion)）", isError: false)
                }
            }
        } catch {
            if !silent {
                showToast(error.localizedDescription, isError: true)
            }
        }
    }

    func performOneClickUpdate() {
        guard let update = availableUpdate, !isInstallingUpdate else { return }
        isInstallingUpdate = true
        showToast("正在下载 v\(update.version) 更新包，完成后将自动重启...", isError: false)
        Task {
            do {
                try await AppUpdater.downloadAndInstall(update: update)
            } catch {
                isInstallingUpdate = false
                showToast(error.localizedDescription, isError: true)
                if case UpdateError.readOnlyVolume = error,
                   let urlStr = update.htmlURL ?? Optional(AppUpdater.repoWebURL),
                   let url = URL(string: urlStr) {
                    NSWorkspace.shared.open(url)
                }
            }
        }
    }

    func openGitHubRepo() {
        if let url = URL(string: AppUpdater.repoWebURL) {
            NSWorkspace.shared.open(url)
        }
    }

    func refreshIfStale() {
        guard let last = lastSyncDate else {
            Task { await loadState(cacheOnly: false, silent: true) }
            return
        }
        if Date().timeIntervalSince(last) >= 25 * 60 {
            Task { await loadState(cacheOnly: false, silent: true) }
        }
    }

    func refreshWiki() {
        Task {
            await loadState(cacheOnly: false, silent: false)
        }
    }

    func loadState(cacheOnly: Bool, silent: Bool) async {
        if !cacheOnly {
            isLoadingWiki = true
        }
        defer {
            if !cacheOnly {
                isLoadingWiki = false
            }
        }

        let args = cacheOnly ? ["--json-state", "--cache-only"] : ["--json-state"]
        do {
            let data = try await runBackend(args: args)
            let payload = try JSONDecoder().decode(AppStatePayload.self, from: data)
            applyStatePayload(payload)
            if !cacheOnly && payload.ok && !(payload.offlineCache ?? false) {
                lastSyncDate = Date()
                if !silent {
                    showToast("已同步最新百联 Wiki 迭代任务", isError: false)
                }
            } else if !silent, let err = payload.error, !err.isEmpty {
                showToast(err, isError: true)
            }
        } catch {
            if !cacheOnly {
                errorMessage = error.localizedDescription
                if !silent {
                    showToast("刷新失败：\(error.localizedDescription)", isError: true)
                }
            }
        }
    }

    func toggleTask(_ task: TaskItem) {
        toggleLocalID(task.taskID)
    }

    func toggleSubItem(_ sub: PlatformSubItem) {
        toggleLocalID(sub.subID)
    }

    private func toggleLocalID(_ targetID: String) {
        Task {
            do {
                let data = try await runBackend(args: ["--toggle-local", targetID])
                let payload = try JSONDecoder().decode(AppStatePayload.self, from: data)
                applyStatePayload(payload)
            } catch {
                showToast("更新本地进度失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func syncCurrentIterationToWiki() {
        guard let cur = currentIteration else { return }
        isSyncingWiki = true
        Task {
            defer { isSyncingWiki = false }
            do {
                let data = try await runBackend(args: ["--sync-wiki", "--page-id", cur.pageID])
                let payload = try JSONDecoder().decode(AppStatePayload.self, from: data)
                applyStatePayload(payload)
                if let err = payload.syncError, !err.isEmpty {
                    showToast(err, isError: true)
                } else {
                    lastSyncDate = Date()
                    showToast(payload.syncMessage ?? "已安全同步到百联 Wiki", isError: false)
                }
            } catch {
                showToast("同步到 Wiki 失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func discardLocalChanges() {
        guard let cur = currentIteration else { return }
        Task {
            do {
                let data = try await runBackend(args: ["--discard-local", "--page-id", cur.pageID])
                let payload = try JSONDecoder().decode(AppStatePayload.self, from: data)
                applyStatePayload(payload)
                showToast("已撤销当前迭代未同步的本地勾选", isError: false)
            } catch {
                showToast("撤销失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func loadOrGenerateReport(force: Bool = false) {
        if report != nil && !force {
            return
        }
        isGeneratingReport = true
        let days = reportDays
        Task {
            defer { isGeneratingReport = false }
            do {
                let data = try await runBackend(args: ["--json-report", "--days", String(days)])
                let payload = try JSONDecoder().decode(ReportPayload.self, from: data)
                self.report = payload
                if force {
                    showToast("周报已更新（近 \(days) 天）", isError: false)
                }
            } catch {
                showToast("生成周报失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    func copyReportToClipboard() {
        guard let md = report?.markdown, !md.isEmpty else {
            showToast("请先生成周报内容", isError: true)
            return
        }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(md, forType: .string)
        copiedFeedback = true
        showToast("周报正文已复制到剪贴板", isError: false)
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            self.copiedFeedback = false
        }
    }

    func generateAndCopyReport() {
        isGeneratingReport = true
        let days = reportDays
        Task {
            defer { isGeneratingReport = false }
            do {
                let data = try await runBackend(args: ["--json-report", "--days", String(days)])
                let payload = try JSONDecoder().decode(ReportPayload.self, from: data)
                self.report = payload
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(payload.markdown, forType: .string)
                self.copiedFeedback = true
                showToast("已生成最新周报并复制到剪贴板", isError: false)
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                self.copiedFeedback = false
            } catch {
                showToast("生成周报失败：\(error.localizedDescription)", isError: true)
            }
        }
    }

    // MARK: - 图形化配置读写

    func loadEditableConfig() {
        var cfg = EditableConfig()
        let defaultWS = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("projects").path
        cfg.workspaceDir = defaultWS
        let fullName = NSFullUserName().trimmingCharacters(in: .whitespacesAndNewlines)
        let shortName = NSUserName().trimmingCharacters(in: .whitespacesAndNewlines)
        cfg.ownerKeywords = [fullName, shortName].filter { !$0.isEmpty }.joined(separator: ",")
        cfg.gitAuthors = [shortName, fullName].filter { !$0.isEmpty }.joined(separator: ",")

        guard let text = try? String(contentsOf: configFileURL, encoding: .utf8) else {
            editableConfig = cfg
            return
        }
        var map: [String: String] = [:]
        for rawLine in text.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.isEmpty || line.hasPrefix("#") || !line.contains("=") { continue }
            // omittingEmptySubsequences: false 防止类似 WIKI_USERNAME= 空值行缺少 parts[1] 导致越界崩溃
            let parts = line.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2 else { continue }
            let k = String(parts[0]).trimmingCharacters(in: .whitespaces)
            var v = String(parts[1]).trimmingCharacters(in: .whitespaces)
            if v.count >= 2 && ((v.hasPrefix("\"") && v.hasSuffix("\"")) || (v.hasPrefix("'") && v.hasSuffix("'"))) {
                v = String(v.dropFirst().dropLast())
            }
            map[k] = v
        }
        if let v = map["WIKI_PAGE_ID"], !v.isEmpty { cfg.wikiPageID = v }
        if let v = map["WIKI_PAT"] { cfg.wikiPAT = v }
        if let v = map["WIKI_OWNER_KEYWORDS"], !v.isEmpty { cfg.ownerKeywords = v }
        if let v = map["WORKSPACE_DIR"], !v.isEmpty { cfg.workspaceDir = v }
        if let v = map["GIT_AUTHORS"], !v.isEmpty { cfg.gitAuthors = v }
        if let v = map["WIKI_NO_PROXY"] {
            cfg.wikiNoProxy = ["true", "1", "yes"].contains(v.lowercased())
        }
        editableConfig = cfg
    }

    func saveEditableConfig() {
        let dir = configFileURL.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let cleanPAT = editableConfig.wikiPAT
            .unicodeScalars
            .filter { $0.value > 32 && $0.value < 127 }
            .map(String.init)
            .joined()
        editableConfig.wikiPAT = cleanPAT

        let updates: [String: String] = [
            "WIKI_BASE_URL": "https://wiki.ibl.cn",
            "WIKI_PAGE_ID": editableConfig.wikiPageID.trimmingCharacters(in: .whitespacesAndNewlines),
            "WIKI_PAT": cleanPAT,
            "WIKI_OWNER_KEYWORDS": editableConfig.ownerKeywords.trimmingCharacters(in: .whitespacesAndNewlines),
            "WORKSPACE_DIR": editableConfig.workspaceDir.trimmingCharacters(in: .whitespacesAndNewlines),
            "GIT_AUTHORS": editableConfig.gitAuthors.trimmingCharacters(in: .whitespacesAndNewlines),
            "WIKI_NO_PROXY": editableConfig.wikiNoProxy ? "true" : "false",
        ]

        var lines: [String] = []
        if let existing = try? String(contentsOf: configFileURL, encoding: .utf8) {
            lines = existing.components(separatedBy: .newlines)
        } else {
            lines = ["# SprintBar / 周报助手私有配置（仅当前用户可读）"]
        }

        var remaining = updates
        var output: [String] = []
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty || trimmed.hasPrefix("#") || !trimmed.contains("=") {
                output.append(line)
                continue
            }
            let parts = trimmed.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            let key = String(parts[0]).trimmingCharacters(in: .whitespaces)
            if let newVal = remaining.removeValue(forKey: key) {
                let formatted = (newVal.contains(" ") || newVal.contains("#")) ? "\"\(newVal)\"" : newVal
                output.append("\(key)=\(formatted)")
            } else {
                output.append(line)
            }
        }
        for (key, val) in remaining.sorted(by: { $0.key < $1.key }) {
            let formatted = (val.contains(" ") || val.contains("#")) ? "\"\(val)\"" : val
            output.append("\(key)=\(formatted)")
        }

        do {
            try (output.joined(separator: "\n") + "\n").write(to: configFileURL, atomically: true, encoding: .utf8)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: configFileURL.path)
            showSettings = false
            showToast("配置已保存，正在同步百联 Wiki...", isError: false)
            refreshWiki()
        } catch {
            showToast("保存配置失败：\(error.localizedDescription)", isError: true)
        }
    }

    func openCurrentWikiInBrowser() {
        let urlStr = currentIteration?.pageURL ?? "https://wiki.ibl.cn/pages/viewpage.action?pageId=\(editableConfig.wikiPageID)"
        if let url = URL(string: urlStr) {
            NSWorkspace.shared.open(url)
        }
    }

    func openReportsFolder() {
        let folderURL: URL
        if let rp = report?.reportPath, !rp.isEmpty {
            folderURL = URL(fileURLWithPath: rp).deletingLastPathComponent()
        } else {
            let preferred = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("projects/weekly-report/reports")
            folderURL = FileManager.default.fileExists(atPath: preferred.path)
                ? preferred
                : FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Documents/SprintBar-Reports")
        }
        try? FileManager.default.createDirectory(at: folderURL, withIntermediateDirectories: true)
        NSWorkspace.shared.open(folderURL)
    }

    func openConfigFile() {
        if !FileManager.default.fileExists(atPath: configFileURL.path) {
            saveEditableConfig()
        }
        NSWorkspace.shared.open(configFileURL)
    }

    private func applyStatePayload(_ payload: AppStatePayload) {
        if let list = payload.iterations {
            iterations = list
        }
        if selectedPageID.isEmpty || !iterations.contains(where: { $0.pageID == selectedPageID }) {
            selectedPageID = payload.activePageID ?? iterations.first?.pageID ?? ""
        }
        isOfflineCache = payload.offlineCache ?? false
        if let ts = payload.syncedAt, !ts.isEmpty {
            syncedAt = ts
        }
        errorMessage = payload.error ?? ""
        notifyStatusBar()
    }

    func notifyStatusBar() {
        guard let cur = currentIteration else {
            onStatusUpdate?(0, 0, 0, "", availableUpdate?.version)
            return
        }
        onStatusUpdate?(cur.doneCount, cur.totalCount, cur.dirtyTasksCount, cur.title, availableUpdate?.version)
    }

    func showToast(_ message: String, isError: Bool) {
        toastDismissTask?.cancel()
        toast = ToastBanner(message: message, isError: isError)
        toastDismissTask = Task {
            try? await Task.sleep(nanoseconds: isError ? 5_000_000_000 : 3_000_000_000)
            if !Task.isCancelled {
                self.toast = nil
            }
        }
    }

    private func runBackend(args: [String]) async throws -> Data {
        let py = self.resolvedPythonPath
        let script = self.resolvedScriptPath
        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: py)
                proc.arguments = [script] + args
                var env = ProcessInfo.processInfo.environment
                env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
                env["LANG"] = "zh_CN.UTF-8"
                env["LC_ALL"] = "zh_CN.UTF-8"
                proc.environment = env

                let outPipe = Pipe()
                let errPipe = Pipe()
                proc.standardOutput = outPipe
                proc.standardError = errPipe

                do {
                    try proc.run()
                    let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                    let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                    proc.waitUntilExit()

                    if !outData.isEmpty {
                        continuation.resume(returning: outData)
                    } else {
                        let errStr = String(data: errData, encoding: .utf8)?
                            .trimmingCharacters(in: .whitespacesAndNewlines) ?? "脚本返回空输出（exit \(proc.terminationStatus)）"
                        continuation.resume(throwing: NSError(
                            domain: "SprintBar",
                            code: Int(proc.terminationStatus),
                            userInfo: [NSLocalizedDescriptionKey: errStr]
                        ))
                    }
                } catch {
                    continuation.resume(throwing: error)
                }
            }
        }
    }
}
