import SwiftUI

struct ContentView: View {
    @ObservedObject var vm: SprintViewModel
    let onQuit: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            headerBar
            Divider().opacity(0.6)

            if let toast = vm.toast {
                toastView(toast)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }

            if let update = vm.availableUpdate, !vm.showSettings {
                updateAvailableBanner(update)
            }

            if vm.showSettings {
                settingsBody
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                if let cur = vm.currentIteration {
                    progressOverviewCard(cur)
                        .padding(.horizontal, 14)
                        .padding(.top, 12)
                        .padding(.bottom, 10)
                }

                tabPicker
                    .padding(.horizontal, 14)
                    .padding(.bottom, 8)

                Group {
                    if vm.selectedTab == .tasks {
                        tasksBody
                    } else {
                        reportBody
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }

            Divider().opacity(0.6)
            footerBar
        }
        .frame(width: 420, height: 600)
        .background(Color(nsColor: .windowBackgroundColor).opacity(0.88))
        .animation(.easeInOut(duration: 0.18), value: vm.toast)
        .onChange(of: vm.selectedTab) { _, newTab in
            if newTab == .report {
                vm.loadOrGenerateReport(force: false)
            }
        }
        .onChange(of: vm.selectedPageID) { _, _ in
            vm.notifyStatusBar()
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "checklist.checked")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(Color.accentColor)

                if vm.iterations.count > 1 {
                    Menu {
                        ForEach(vm.iterations) { it in
                            Button {
                                vm.selectedPageID = it.pageID
                            } label: {
                                HStack {
                                    Text(it.title)
                                    if it.pageID == vm.selectedPageID {
                                        Image(systemName: "checkmark")
                                    }
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(vm.currentIteration?.title ?? "云店迭代助手")
                                .font(.system(size: 14, weight: .semibold))
                            Image(systemName: "chevron.down")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(.secondary)
                        }
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                } else {
                    Text(vm.currentIteration?.title ?? "云店迭代助手")
                        .font(.system(size: 14, weight: .semibold))
                }

                if let cur = vm.currentIteration, let rem = cur.daysRemaining {
                    countdownBadge(rem)
                }
            }

            Spacer()

            Button {
                vm.openCurrentWikiInBrowser()
            } label: {
                Image(systemName: "arrow.up.right.square")
                    .font(.system(size: 13))
                    .foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
            .help("在浏览器中打开百联 Wiki 页面")

            Button {
                vm.refreshWiki()
            } label: {
                if vm.isLoadingWiki {
                    ProgressView()
                        .controlSize(.small)
                        .scaleEffect(0.75)
                } else {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(.secondary)
                }
            }
            .buttonStyle(.plain)
            .disabled(vm.isLoadingWiki)
            .help("从百联 Wiki 刷新最新迭代任务")
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
    }

    private func qaCountdownBadge(_ days: Int, hasTodo: Bool) -> some View {
        let text: String
        let color: Color
        if days > 3 {
            text = "提测剩 \(days) 天"
            color = .blue
        } else if days > 0 {
            text = "提测剩 \(days) 天"
            color = .orange
        } else if days == 0 {
            text = "今日提测"
            color = .red
        } else {
            text = "提测已过 \(-days) 天"
            color = hasTodo ? .orange : .secondary
        }
        return Text(text)
            .font(.system(size: 10, weight: .semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(color.opacity(0.14), in: Capsule())
            .foregroundStyle(color)
    }

    private func countdownBadge(_ days: Int) -> some View {
        let text: String
        let color: Color
        if days > 3 {
            text = "剩 \(days) 天"
            color = .blue
        } else if days > 0 {
            text = "剩 \(days) 天"
            color = .orange
        } else if days == 0 {
            text = "今日发版"
            color = .red
        } else {
            text = "已过 \(-days) 天"
            color = .secondary
        }
        return Text(text)
            .font(.system(size: 10.5, weight: .medium))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(color.opacity(0.14), in: Capsule())
            .foregroundStyle(color)
    }

    // MARK: - Progress Overview Card (CodexBar style)

    private func progressOverviewCard(_ iter: IterationPayload) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("我的迭代进度")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.secondary)
                    HStack(spacing: 6) {
                        Text("\(iter.doneCount) / \(iter.totalCount)")
                            .font(.system(size: 18, weight: .bold, design: .rounded))
                            .monospacedDigit()
                        Text("已完成")
                            .font(.system(size: 12))
                            .foregroundStyle(.secondary)
                        if iter.todoCount > 0 {
                            Text("· 剩余 \(iter.todoCount) 项待办")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(.orange)
                        } else if iter.totalCount > 0 {
                            Text("· 全部自测完成")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(.green)
                        }
                    }
                }
                Spacer()
                Text("\(Int((iter.progress * 100).rounded()))%")
                    .font(.system(size: 20, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .foregroundStyle(iter.progress >= 1.0 ? Color.green : Color.accentColor)
            }

            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Color.primary.opacity(0.08))
                    Capsule()
                        .fill(
                            LinearGradient(
                                colors: iter.progress >= 1.0
                                    ? [Color.green.opacity(0.85), Color.mint]
                                    : [Color.accentColor, Color.cyan],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                        .frame(width: max(6, geo.size.width * CGFloat(iter.progress)))
                        .animation(.spring(response: 0.35, dampingFraction: 0.8), value: iter.progress)
                }
            }
            .frame(height: 8)

            HStack {
                Label(
                    String(format: "工时 %.1f / %.1f 人日", iter.doneEffort, iter.totalEffort),
                    systemImage: "clock"
                )
                .font(.system(size: 11))
                .foregroundStyle(.secondary)
                Spacer()
                if !iter.iterationDate.isEmpty {
                    Text("发版日 \(iter.iterationDate)")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
            }

            if let qaDate = iter.qaDate, !qaDate.isEmpty {
                HStack(spacing: 6) {
                    Label(
                        "提测日 \(qaDate)\(iter.qaEstimated == true ? "（推算）" : "")",
                        systemImage: "calendar.badge.clock"
                    )
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    Spacer()
                    if let qaRem = iter.qaDaysRemaining {
                        if qaRem > 0, let devDays = iter.qaDevDays {
                            Text("开发 \(devDays) 天")
                                .font(.system(size: 10, weight: .semibold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.teal.opacity(0.14), in: Capsule())
                                .foregroundStyle(.teal)
                                .help("抛去周末、节假日及提测日当天的剩余开发工作日")
                        }
                        qaCountdownBadge(qaRem, hasTodo: iter.todoCount > 0)
                    }
                }
            }

            if iter.dirtyTasksCount > 0 || iter.localChangedTasksCount > 0 {
                Divider().opacity(0.5)
                HStack(spacing: 8) {
                    Image(systemName: "arrow.triangle.2.circlepath.circle.fill")
                        .foregroundStyle(.orange)
                        .font(.system(size: 13))
                    if iter.dirtyTasksCount > 0 {
                        Text("\(iter.dirtyTasksCount) 项已就绪可同步 Wiki")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(.orange)
                    } else {
                        Text("\(iter.localChangedTasksCount) 项多端任务本地进行中")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(.orange)
                    }
                    Spacer()
                    Button("撤销") {
                        vm.discardLocalChanges()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .disabled(vm.isSyncingWiki)

                    if iter.dirtyTasksCount > 0 {
                        Button {
                            vm.syncCurrentIterationToWiki()
                        } label: {
                            HStack(spacing: 4) {
                                if vm.isSyncingWiki {
                                    ProgressView()
                                        .controlSize(.mini)
                                        .tint(.white)
                                }
                                Text(vm.isSyncingWiki ? "同步中..." : "同步到 Wiki")
                                    .font(.system(size: 11.5, weight: .semibold))
                            }
                            .padding(.horizontal, 10)
                            .padding(.vertical, 4)
                            .background(Color.accentColor, in: Capsule())
                            .foregroundStyle(.white)
                        }
                        .buttonStyle(.plain)
                        .disabled(vm.isSyncingWiki)
                    }
                }
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor).opacity(0.85))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.8)
        )
    }

    // MARK: - Tabs

    private var tabPicker: some View {
        Picker("", selection: $vm.selectedTab) {
            ForEach(MainTab.allCases, id: \.self) { tab in
                Text(tab.rawValue).tag(tab)
            }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
    }

    // MARK: - Tasks Tab

    private var tasksBody: some View {
        VStack(spacing: 0) {
            if let cur = vm.currentIteration {
                HStack(spacing: 6) {
                    filterPill(.all, count: cur.totalCount)
                    filterPill(.todo, count: cur.todoCount)
                    filterPill(.done, count: cur.doneCount)
                    Spacer()
                    Text("点击圆圈本地打钩")
                        .font(.system(size: 10.5))
                        .foregroundStyle(.tertiary)
                }
                .padding(.horizontal, 14)
                .padding(.bottom, 8)

                let todoTasks = cur.tasks.filter { !$0.done || $0.isPartiallyDone }
                let doneTasks = cur.tasks.filter { $0.done && !$0.isPartiallyDone }

                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        if vm.taskFilter == .all || vm.taskFilter == .todo {
                            if !todoTasks.isEmpty {
                                sectionLabel("待完成 (\(cur.todoCount) 项)", color: .orange)
                                ForEach(todoTasks) { task in
                                    TaskRowCard(
                                        task: task,
                                        onToggleTask: { vm.toggleTask(task) },
                                        onToggleSub: { sub in vm.toggleSubItem(sub) }
                                    )
                                }
                            } else if vm.taskFilter == .todo {
                                emptyPlaceholder(icon: "checkmark.seal.fill", text: "当前迭代所有任务已完成，太棒了！")
                            }
                        }

                        if vm.taskFilter == .all || vm.taskFilter == .done {
                            if !doneTasks.isEmpty {
                                sectionLabel("已完成 (\(doneTasks.reduce(0) { $0 + $1.checkableDone }) 项)", color: .green)
                                    .padding(.top, (vm.taskFilter == .all && !todoTasks.isEmpty) ? 6 : 0)
                                ForEach(doneTasks) { task in
                                    TaskRowCard(
                                        task: task,
                                        onToggleTask: { vm.toggleTask(task) },
                                        onToggleSub: { sub in vm.toggleSubItem(sub) }
                                    )
                                }
                            } else if vm.taskFilter == .done {
                                emptyPlaceholder(icon: "tray", text: "还没有已完成的任务")
                            }
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.bottom, 12)
                }
            } else if vm.isLoadingWiki {
                VStack(spacing: 10) {
                    ProgressView()
                    Text("正在拉取百联 Wiki 迭代任务...")
                        .font(.system(size: 12))
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                VStack(spacing: 10) {
                    emptyPlaceholder(
                        icon: vm.needsPATSetup ? "key.fill" : "exclamationmark.triangle",
                        text: vm.needsPATSetup
                            ? "首次使用请先配置百联 Wiki 个人访问令牌（PAT）与姓名关键字"
                            : (vm.errorMessage.isEmpty ? "暂未读取到当前迭代任务，点击右上角刷新重试" : vm.errorMessage)
                    )
                    if vm.needsPATSetup {
                        Button("立即配置") {
                            vm.loadEditableConfig()
                            vm.showSettings = true
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private func filterPill(_ filter: TaskFilter, count: Int) -> some View {
        let selected = vm.taskFilter == filter
        return Button {
            vm.taskFilter = filter
        } label: {
            Text("\(filter.rawValue) \(count)")
                .font(.system(size: 11, weight: selected ? .semibold : .regular))
                .padding(.horizontal, 9)
                .padding(.vertical, 3.5)
                .background(
                    Capsule().fill(selected ? Color.accentColor.opacity(0.16) : Color.primary.opacity(0.05))
                )
                .foregroundStyle(selected ? Color.accentColor : Color.secondary)
        }
        .buttonStyle(.plain)
    }

    private func sectionLabel(_ text: String, color: Color) -> some View {
        HStack(spacing: 5) {
            Circle()
                .fill(color)
                .frame(width: 6, height: 6)
            Text(text)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(.secondary)
        }
        .padding(.leading, 2)
    }

    // MARK: - Weekly Report Tab

    private var reportBody: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Menu {
                    ForEach([7, 10, 14], id: \.self) { d in
                        Button("最近 \(d) 天") {
                            vm.reportDays = d
                            vm.loadOrGenerateReport(force: true)
                        }
                    }
                } label: {
                    HStack(spacing: 3) {
                        Text("最近 \(vm.reportDays) 天")
                            .font(.system(size: 11.5, weight: .medium))
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9))
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
                }
                .menuStyle(.borderlessButton)
                .fixedSize()

                Spacer()

                Button {
                    vm.loadOrGenerateReport(force: true)
                } label: {
                    Label("重新生成", systemImage: "arrow.clockwise")
                        .font(.system(size: 11.5))
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(vm.isGeneratingReport)

                Button {
                    vm.copyReportToClipboard()
                } label: {
                    Label(vm.copiedFeedback ? "已复制" : "复制周报", systemImage: vm.copiedFeedback ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .buttonStyle(.borderedProminent)
                .tint(vm.copiedFeedback ? .green : .accentColor)
                .controlSize(.small)
                .disabled(vm.report == nil)
            }
            .padding(.horizontal, 14)
            .padding(.bottom, 8)

            if vm.isGeneratingReport && vm.report == nil {
                VStack(spacing: 10) {
                    ProgressView()
                    Text("正在扫描最近 \(vm.reportDays) 天 Git 提交并对照 Wiki...")
                        .font(.system(size: 12))
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let rep = vm.report {
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text("周期：\(rep.period)")
                                .font(.system(size: 11.5, weight: .medium))
                                .foregroundStyle(.secondary)
                            Spacer()
                            Text("\(rep.repoCount) 仓库 · \(rep.commitCount) 提交")
                                .font(.system(size: 11))
                                .foregroundStyle(.tertiary)
                        }
                        .padding(.horizontal, 2)

                        reportSectionCard(
                            title: "一、本周已完成工作内容",
                            accent: .green,
                            items: rep.completedItems
                        )

                        reportSectionCard(
                            title: "二、下周计划工作内容",
                            accent: .blue,
                            items: rep.nextWeekItems
                        )

                        HStack {
                            Text("生成于 \(rep.generatedAt)")
                                .font(.system(size: 10.5))
                                .foregroundStyle(.tertiary)
                            Spacer()
                            Button("打开周报目录") {
                                vm.openReportsFolder()
                            }
                            .buttonStyle(.plain)
                            .font(.system(size: 11))
                            .foregroundStyle(Color.accentColor)
                        }
                        .padding(.top, 2)
                    }
                    .padding(.horizontal, 14)
                    .padding(.bottom, 12)
                }
            } else {
                emptyPlaceholder(icon: "doc.text", text: "点击上方「重新生成」即可拉取本周周报")
            }
        }
    }

    private func reportSectionCard(title: String, accent: Color, items: [String]) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                RoundedRectangle(cornerRadius: 2)
                    .fill(accent)
                    .frame(width: 3, height: 13)
                Text(title)
                    .font(.system(size: 12.5, weight: .semibold))
            }

            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                    HStack(alignment: .top, spacing: 6) {
                        Text("\(idx + 1).")
                            .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                            .foregroundStyle(.secondary)
                            .frame(width: 18, alignment: .trailing)
                        Text(item)
                            .font(.system(size: 11.8))
                            .lineSpacing(2.5)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor).opacity(0.85))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.07), lineWidth: 0.8)
        )
    }

    // MARK: - Inline Settings

    private var settingsBody: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text("SprintBar 设置")
                        .font(.system(size: 14, weight: .semibold))
                    Spacer()
                    Button("返回") {
                        vm.showSettings = false
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }

                VStack(alignment: .leading, spacing: 10) {
                    settingField(title: "百联 Wiki 个人访问令牌（PAT）", hint: "百联 Wiki 右上角头像 → 个人设置 → 个人访问令牌") {
                        SecureField("粘贴 PAT 令牌", text: $vm.editableConfig.wikiPAT)
                            .textFieldStyle(.roundedBorder)
                    }

                    settingField(title: "Wiki 姓名匹配关键字（逗号分隔）", hint: "用于从迭代表格中筛选你的任务") {
                        TextField("例如：张三,zhangsan", text: $vm.editableConfig.ownerKeywords)
                            .textFieldStyle(.roundedBorder)
                    }

                    settingField(title: "Wiki 迭代起始页面 ID", hint: "脚本会自动向上追踪最新迭代与跨年目录") {
                        TextField("例如：118637921", text: $vm.editableConfig.wikiPageID)
                            .textFieldStyle(.roundedBorder)
                    }

                    settingField(title: "本地代码工作区目录", hint: "周报功能扫描云店/鸿蒙 Git 仓库的父目录") {
                        TextField("~/projects", text: $vm.editableConfig.workspaceDir)
                            .textFieldStyle(.roundedBorder)
                    }

                    settingField(title: "Git 提交作者匹配（逗号分隔）", hint: "匹配用户名或邮箱") {
                        TextField("例如：zhangsan,zhangsan@bl.com", text: $vm.editableConfig.gitAuthors)
                            .textFieldStyle(.roundedBorder)
                    }

                    Toggle("访问百联 Wiki 时绕过系统代理（内网直连）", isOn: $vm.editableConfig.wikiNoProxy)
                        .font(.system(size: 11.5))
                }
                .padding(12)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(Color(nsColor: .controlBackgroundColor).opacity(0.85))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.8)
                )

                // 软件版本与远程一键更新卡片
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text("软件版本 v\(vm.currentAppVersion)")
                                .font(.system(size: 11.5, weight: .semibold))
                            if let upd = vm.availableUpdate {
                                Text("可升级 v\(upd.version)")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 1.5)
                                    .background(Color.accentColor.opacity(0.15), in: Capsule())
                                    .foregroundStyle(Color.accentColor)
                            }
                        }
                        Button("GitHub: boli9527/SprintBar") {
                            vm.openGitHubRepo()
                        }
                        .buttonStyle(.plain)
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                    }

                    Spacer()

                    if let upd = vm.availableUpdate {
                        Button(vm.isInstallingUpdate ? "更新中..." : "一键更新 v\(upd.version)") {
                            vm.performOneClickUpdate()
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .disabled(vm.isInstallingUpdate)
                    } else {
                        Button(vm.isCheckingUpdate ? "检查中..." : "检查更新") {
                            Task { await vm.checkForUpdates(silent: false) }
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(vm.isCheckingUpdate || vm.isInstallingUpdate)
                    }
                }
                .padding(10)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(Color(nsColor: .controlBackgroundColor).opacity(0.85))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.8)
                )

                HStack {
                    Button("打开原配置文件") {
                        vm.openConfigFile()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)

                    Spacer()

                    Button("保存并同步") {
                        vm.saveEditableConfig()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.regular)
                }
            }
            .padding(14)
        }
    }

    private func settingField<Content: View>(title: String, hint: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.system(size: 11.5, weight: .semibold))
            content()
            Text(hint)
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
    }

    // MARK: - Toast & Footer

    private func updateAvailableBanner(_ update: AppUpdateInfo) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "arrow.down.circle.fill")
                .font(.system(size: 13))
                .foregroundStyle(Color.accentColor)

            VStack(alignment: .leading, spacing: 1) {
                Text("发现新版本 v\(update.version)")
                    .font(.system(size: 11.5, weight: .semibold))
                if let notes = update.notes, !notes.isEmpty {
                    Text(notes.components(separatedBy: .newlines).first ?? "")
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }

            Spacer()

            Button {
                vm.performOneClickUpdate()
            } label: {
                if vm.isInstallingUpdate {
                    HStack(spacing: 4) {
                        ProgressView()
                            .controlSize(.mini)
                        Text("正在更新...")
                    }
                } else {
                    Text("一键更新")
                }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(vm.isInstallingUpdate)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(Color.accentColor.opacity(0.10))
    }

    private func toastView(_ toast: ToastBanner) -> some View {
        HStack(spacing: 6) {
            Image(systemName: toast.isError ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                .font(.system(size: 12))
            Text(toast.message)
                .font(.system(size: 11.5, weight: .medium))
                .lineLimit(2)
            Spacer()
            Button {
                vm.toast = nil
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(toast.isError ? Color.red.opacity(0.14) : Color.green.opacity(0.14))
        .foregroundStyle(toast.isError ? Color.red : Color.green)
    }

    private var footerBar: some View {
        HStack(spacing: 8) {
            HStack(spacing: 5) {
                Circle()
                    .fill(vm.isOfflineCache ? Color.orange : Color.green)
                    .frame(width: 6.5, height: 6.5)
                if vm.isOfflineCache {
                    Text("离线缓存模式")
                        .font(.system(size: 10.5))
                        .foregroundStyle(.orange)
                } else if !vm.syncedAt.isEmpty {
                    Text("同步于 \(String(vm.syncedAt.suffix(8))) · 每30分钟更新")
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                } else {
                    Text("就绪 · 每30分钟自动同步")
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                }
            }

            Spacer()

            Button(vm.showSettings ? "返回" : "设置") {
                if !vm.showSettings {
                    vm.loadEditableConfig()
                }
                vm.showSettings.toggle()
            }
            .buttonStyle(.plain)
            .font(.system(size: 11))
            .foregroundStyle(vm.showSettings ? Color.accentColor : Color.secondary)

            Text("·")
                .foregroundStyle(.tertiary)

            Button("退出") {
                onQuit()
            }
            .buttonStyle(.plain)
            .font(.system(size: 11))
            .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    private func emptyPlaceholder(icon: String, text: String) -> some View {
        VStack(spacing: 8) {
            Image(systemName: icon)
                .font(.system(size: 24))
                .foregroundStyle(.tertiary)
            Text(text)
                .font(.system(size: 12))
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)
        }
        .frame(maxWidth: .infinity, minHeight: 160)
    }
}

private struct TaskRowCard: View {
    let task: TaskItem
    let onToggleTask: () -> Void
    let onToggleSub: (PlatformSubItem) -> Void
    @State private var isHovered = false
    @State private var isExpanded = false
    @State private var copiedKind: String? = nil

    private var mainCircleColor: Color {
        if task.done {
            return task.dirty ? .orange : .green
        }
        if task.isPartiallyDone {
            return .orange
        }
        return .secondary.opacity(0.45)
    }

    private func copyToPasteboard(_ text: String, tag: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        withAnimation(.easeInOut(duration: 0.15)) {
            copiedKind = tag
        }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_300_000_000)
            if copiedKind == tag {
                withAnimation(.easeInOut(duration: 0.15)) {
                    copiedKind = nil
                }
            }
        }
    }

    private func openURLString(_ raw: String) {
        if let u = URL(string: raw) {
            NSWorkspace.shared.open(u)
        }
    }

    private func linkStyle(for kind: String) -> (icon: String, color: Color) {
        switch kind {
        case "prd":
            return ("doc.text.fill", .orange)
        case "design":
            return ("paintbrush.pointed.fill", .pink)
        case "jira":
            return ("ticket.fill", .blue)
        case "wiki":
            return ("book.pages.fill", .teal)
        default:
            return ("link", .indigo)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 10) {
                Button(action: onToggleTask) {
                    ZStack {
                        Circle()
                            .strokeBorder(mainCircleColor, lineWidth: 1.6)
                            .background(
                                Circle().fill(
                                    task.done
                                        ? mainCircleColor
                                        : (task.isPartiallyDone ? Color.orange.opacity(0.16) : Color.clear)
                                )
                            )
                            .frame(width: 19, height: 19)

                        if task.done {
                            Image(systemName: "checkmark")
                                .font(.system(size: 10, weight: .bold))
                                .foregroundStyle(.white)
                        } else if task.isPartiallyDone {
                            Image(systemName: "minus")
                                .font(.system(size: 10, weight: .bold))
                                .foregroundStyle(.orange)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.top, 2)
                .help(task.isMultiPlatform ? "一键全选/取消全部端（也可在下方逐个端打钩）" : "切换本地完成状态")

                VStack(alignment: .leading, spacing: 4) {
                    // 主标题（大字加粗，可直接选中复制，右侧带极简复制按钮与展开小箭头）
                    HStack(alignment: .top, spacing: 5) {
                        Text(task.subtaskTitle)
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(task.done ? .secondary : .primary)
                            .strikethrough(task.done, color: .secondary.opacity(0.6))
                            .lineSpacing(1.5)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)

                        Spacer(minLength: 2)

                        HStack(spacing: 4) {
                            if task.isMultiPlatform {
                                Text("\(task.checkableDone)/\(task.checkableTotal)端")
                                    .font(.system(size: 9.5, weight: .semibold, design: .rounded))
                                    .padding(.horizontal, 5.5)
                                    .padding(.vertical, 1.5)
                                    .background(
                                        (task.done ? Color.green : (task.isPartiallyDone ? Color.orange : Color.blue)).opacity(0.14),
                                        in: Capsule()
                                    )
                                    .foregroundStyle(task.done ? Color.green : (task.isPartiallyDone ? Color.orange : Color.blue))
                            }

                            if task.dirty {
                                Text("待同步")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .padding(.horizontal, 5.5)
                                    .padding(.vertical, 1.5)
                                    .background(Color.orange.opacity(0.16), in: Capsule())
                                    .foregroundStyle(.orange)
                            }

                            // 极简一键复制按钮（悬停或刚复制时高亮展示）
                            Button {
                                copyToPasteboard(task.copyableTaskText, tag: "main")
                            } label: {
                                Image(systemName: copiedKind == "main" ? "checkmark" : "doc.on.doc")
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(copiedKind == "main" ? Color.green : Color.secondary)
                                    .frame(width: 18, height: 18)
                                    .background(
                                        RoundedRectangle(cornerRadius: 4, style: .continuous)
                                            .fill(Color.primary.opacity(isHovered || copiedKind == "main" ? 0.06 : 0.0))
                                    )
                            }
                            .buttonStyle(.plain)
                            .opacity(isHovered || copiedKind == "main" || isExpanded ? 1.0 : 0.45)
                            .help("复制任务信息（右键卡片可复制更多格式）")

                            // 展开关联 PRD / 需求详情的小箭头
                            if task.hasExpandableDetails {
                                Button {
                                    withAnimation(.spring(response: 0.24, dampingFraction: 0.82)) {
                                        isExpanded.toggle()
                                    }
                                } label: {
                                    HStack(spacing: 2) {
                                        if task.hasExplicitWikiLinks {
                                            Image(systemName: "link")
                                                .font(.system(size: 8.5, weight: .semibold))
                                                .foregroundStyle(Color.accentColor)
                                        }
                                        Image(systemName: "chevron.right")
                                            .font(.system(size: 9.5, weight: .semibold))
                                            .foregroundStyle(isExpanded ? Color.accentColor : Color.secondary)
                                            .rotationEffect(.degrees(isExpanded ? 90 : 0))
                                    }
                                    .padding(.horizontal, 4.5)
                                    .frame(height: 18)
                                    .background(
                                        RoundedRectangle(cornerRadius: 4, style: .continuous)
                                            .fill(
                                                isExpanded
                                                    ? Color.accentColor.opacity(0.12)
                                                    : Color.primary.opacity(isHovered ? 0.06 : 0.0)
                                            )
                                    )
                                }
                                .buttonStyle(.plain)
                                .help(isExpanded ? "收起相关详情" : "展开查看 PRD / 需求链接与详情")
                            }
                        }
                    }

                    // 副标题（小字弱化）：展示所属需求分组大标题与工单号
                    if (task.groupTitle != task.subtaskTitle && !task.groupTitle.isEmpty) || !task.ticketID.isEmpty {
                        HStack(spacing: 5) {
                            if task.groupTitle != task.subtaskTitle && !task.groupTitle.isEmpty {
                                Text(task.groupTitle)
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(.tertiary)
                                    .lineLimit(1)
                                    .textSelection(.enabled)
                            }

                            if !task.ticketID.isEmpty {
                                Text(task.ticketID)
                                    .font(.system(size: 9.5, weight: .medium, design: .monospaced))
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 1)
                                    .background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 4))
                                    .foregroundStyle(.tertiary)
                                    .textSelection(.enabled)
                            }
                        }
                    }

                    HStack(spacing: 5) {
                        if !task.isMultiPlatform {
                            ForEach(task.platforms, id: \.self) { p in
                                Text(p)
                                    .font(.system(size: 9.8, weight: .medium))
                                    .padding(.horizontal, 5.5)
                                    .padding(.vertical, 1.5)
                                    .background(Color.accentColor.opacity(0.12), in: Capsule())
                                    .foregroundStyle(Color.accentColor)
                            }
                        }

                        if !task.effortText.isEmpty {
                            Text("\(task.effortText)人日")
                                .font(.system(size: 10))
                                .foregroundStyle(.secondary)
                        }

                        if !task.branch.isEmpty {
                            Text(task.branch)
                                .font(.system(size: 9.8, design: .monospaced))
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Color.purple.opacity(0.12), in: RoundedRectangle(cornerRadius: 4))
                                .foregroundStyle(.purple)
                        }

                        Spacer()

                        if task.done {
                            let label = task.dirty
                                ? "本地 \(task.doneDate.isEmpty ? "已勾" : task.doneDate)"
                                : (task.doneDate.isEmpty ? "已完成" : "\(task.doneDate) 自测过")
                            Text(label)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(task.dirty ? .orange : .green)
                        } else if task.isPartiallyDone {
                            Text("全部端完成后可同步 Wiki")
                                .font(.system(size: 9.5))
                                .foregroundStyle(.orange)
                        }
                    }
                }
            }

            // Wiki 同行多端任务拆分为独立端别子条目，支持挨个打钩
            if task.isMultiPlatform {
                VStack(spacing: 4) {
                    ForEach(task.resolvedSubItems) { sub in
                        Button {
                            onToggleSub(sub)
                        } label: {
                            HStack(spacing: 8) {
                                ZStack {
                                    Circle()
                                        .strokeBorder(
                                            sub.done
                                                ? (sub.dirty ? Color.orange : Color.green)
                                                : Color.secondary.opacity(0.45),
                                            lineWidth: 1.4
                                        )
                                        .background(
                                            Circle().fill(
                                                sub.done
                                                    ? (sub.dirty ? Color.orange : Color.green)
                                                    : Color.clear
                                            )
                                        )
                                        .frame(width: 15, height: 15)

                                    if sub.done {
                                        Image(systemName: "checkmark")
                                            .font(.system(size: 8.5, weight: .bold))
                                            .foregroundStyle(.white)
                                    }
                                }

                                Text(sub.platform)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(sub.done ? .secondary : .primary)
                                    .strikethrough(sub.done, color: .secondary.opacity(0.5))

                                Spacer()

                                if sub.done {
                                    Text(sub.dirty ? "本地 \(sub.doneDate)" : (sub.doneDate.isEmpty ? "已完成" : "\(sub.doneDate) 自测过"))
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(sub.dirty ? .orange : .green)
                                } else {
                                    Text("待完成")
                                        .font(.system(size: 10))
                                        .foregroundStyle(.tertiary)
                                }
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: 6, style: .continuous)
                                    .fill(Color.primary.opacity(sub.done ? 0.025 : 0.045))
                            )
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.leading, 28)
            }

            // 可折叠关联信息面板（PRD / Jira / 设计稿 / 备注 / 快捷复制）
            if isExpanded && task.hasExpandableDetails {
                expandedDetailDrawer
                    .padding(.leading, 28)
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(
                    isHovered
                        ? Color(nsColor: .controlBackgroundColor)
                        : Color(nsColor: .controlBackgroundColor).opacity(task.done ? 0.48 : 0.88)
                )
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(
                    (task.dirty || task.isPartiallyDone)
                        ? Color.orange.opacity(0.35)
                        : Color.primary.opacity(isHovered ? 0.14 : 0.06),
                    lineWidth: 0.8
                )
        )
        .onHover { hovering in
            isHovered = hovering
        }
        .contextMenu {
            Button("复制任务内容") {
                copyToPasteboard(task.copyableTaskText, tag: "main")
            }
            Button("复制纯任务标题") {
                copyToPasteboard(task.subtaskTitle, tag: "main")
            }
            if !task.ticketID.isEmpty {
                Button("复制工单号（\(task.ticketID)）") {
                    copyToPasteboard(task.ticketID, tag: "main")
                }
            }
            Button("复制 Git 提交前缀") {
                copyToPasteboard(task.gitCommitPrefix, tag: "commit")
            }
            if !task.resolvedLinks.isEmpty {
                Divider()
                ForEach(task.resolvedLinks) { link in
                    Button("打开 \(link.label)：\(link.title)") {
                        openURLString(link.url)
                    }
                }
            }
        }
    }

    private var expandedDetailDrawer: some View {
        VStack(alignment: .leading, spacing: 7) {
            if !task.cleanBannerRaw.isEmpty && task.cleanBannerRaw != task.subtaskTitle {
                Text(task.cleanBannerRaw)
                    .font(.system(size: 10.5))
                    .foregroundStyle(.secondary)
                    .lineSpacing(1.5)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !task.cleanNote.isEmpty {
                HStack(alignment: .top, spacing: 5) {
                    Image(systemName: "text.bubble")
                        .font(.system(size: 9.5))
                        .foregroundStyle(.secondary)
                        .padding(.top, 2)
                    Text(task.cleanNote)
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if !task.resolvedLinks.isEmpty {
                VStack(spacing: 4) {
                    ForEach(task.resolvedLinks) { link in
                        let style = linkStyle(for: link.kind)
                        HStack(spacing: 6) {
                            Button {
                                openURLString(link.url)
                            } label: {
                                HStack(spacing: 6) {
                                    Image(systemName: style.icon)
                                        .font(.system(size: 10))
                                        .foregroundStyle(style.color)
                                        .frame(width: 14)

                                    Text(link.label)
                                        .font(.system(size: 10, weight: .semibold))
                                        .foregroundStyle(style.color)
                                        .padding(.horizontal, 5)
                                        .padding(.vertical, 1)
                                        .background(style.color.opacity(0.12), in: RoundedRectangle(cornerRadius: 3.5))

                                    Text(link.title)
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(.primary.opacity(0.85))
                                        .lineLimit(1)

                                    Spacer(minLength: 4)

                                    Image(systemName: "arrow.up.right")
                                        .font(.system(size: 9, weight: .semibold))
                                        .foregroundStyle(.tertiary)
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .help(link.url)

                            Button {
                                copyToPasteboard(link.url, tag: link.url)
                            } label: {
                                Image(systemName: copiedKind == link.url ? "checkmark" : "doc.on.doc")
                                    .font(.system(size: 9.5))
                                    .foregroundStyle(copiedKind == link.url ? Color.green : Color.secondary)
                                    .frame(width: 16, height: 16)
                            }
                            .buttonStyle(.plain)
                            .help("复制链接地址")
                        }
                        .padding(.horizontal, 7)
                        .padding(.vertical, 4.5)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(Color(nsColor: .windowBackgroundColor).opacity(0.65))
                        )
                    }
                }
            }

            // 底部轻量快捷操作栏
            HStack(spacing: 6) {
                drawerActionChip(
                    icon: copiedKind == "commit" ? "checkmark" : "terminal",
                    title: copiedKind == "commit" ? "已复制提交前缀" : "复制提交前缀",
                    isHighlighted: copiedKind == "commit"
                ) {
                    copyToPasteboard(task.gitCommitPrefix, tag: "commit")
                }

                drawerActionChip(
                    icon: copiedKind == "raw" ? "checkmark" : "doc.on.clipboard",
                    title: copiedKind == "raw" ? "已复制原文" : "复制 Wiki 原文",
                    isHighlighted: copiedKind == "raw"
                ) {
                    copyToPasteboard(task.rawSubtask, tag: "raw")
                }

                Spacer()

                if let pURL = task.pageURL, !pURL.isEmpty {
                    Button {
                        openURLString(pURL)
                    } label: {
                        HStack(spacing: 2.5) {
                            Text("Wiki 原表")
                            Image(systemName: "arrow.up.right")
                        }
                        .font(.system(size: 9.8, weight: .medium))
                        .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .padding(8.5)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(Color.primary.opacity(0.035))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.06), lineWidth: 0.7)
        )
    }

    private func drawerActionChip(icon: String, title: String, isHighlighted: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 3.5) {
                Image(systemName: icon)
                    .font(.system(size: 9, weight: .semibold))
                Text(title)
                    .font(.system(size: 9.8, weight: .medium))
            }
            .padding(.horizontal, 6.5)
            .padding(.vertical, 3)
            .background(
                Capsule()
                    .fill(isHighlighted ? Color.green.opacity(0.15) : Color.primary.opacity(0.06))
            )
            .foregroundStyle(isHighlighted ? Color.green : Color.secondary)
        }
        .buttonStyle(.plain)
    }
}
