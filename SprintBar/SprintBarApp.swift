import AppKit
import SwiftUI

@main
struct SprintBarLauncher {
    static func main() {
        let app = NSApplication.shared
        // 单实例保护：避免重复双击产生多个菜单栏图标
        let running = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "com.bl.sprintbar")
        if running.count > 1 {
            return
        }
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var popover: NSPopover!
    private let viewModel = SprintViewModel()
    private var eventMonitor: Any?

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.action = #selector(handleStatusBarClick(_:))
            button.target = self
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
            updateStatusButton(done: 0, total: 0, dirty: 0, title: "", updateVersion: nil)
        }

        let contentView = ContentView(vm: viewModel) {
            NSApp.terminate(nil)
        }
        popover = NSPopover()
        popover.contentSize = NSSize(width: 420, height: 600)
        popover.behavior = .transient
        popover.animates = true
        popover.contentViewController = NSHostingController(rootView: contentView)

        viewModel.onStatusUpdate = { [weak self] done, total, dirty, title, updateVersion in
            self?.updateStatusButton(done: done, total: total, dirty: dirty, title: title, updateVersion: updateVersion)
        }

        // 点击弹窗外部自动收起，模拟 CodexBar 原生体验
        eventMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            guard let self, self.popover.isShown else { return }
            self.popover.performClose(nil)
        }

        viewModel.bootstrap()
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let monitor = eventMonitor {
            NSEvent.removeMonitor(monitor)
        }
    }

    private func updateStatusButton(done: Int, total: Int, dirty: Int, title: String, updateVersion: String?) {
        guard let button = statusItem.button else { return }
        let symbolName = (total > 0 && done == total) ? "checkmark.circle.fill" : "checklist"
        let config = NSImage.SymbolConfiguration(pointSize: 13.5, weight: .medium)
        let img = NSImage(systemSymbolName: symbolName, accessibilityDescription: "SprintBar")?
            .withSymbolConfiguration(config)
        img?.isTemplate = true
        button.image = img
        button.imagePosition = .imageLeading

        let upArrow = (updateVersion != nil) ? "↑" : ""
        let upTip = updateVersion.map { " · 可一键升级 v\($0)" } ?? ""
        if total > 0 {
            let dot = dirty > 0 ? "•" : ""
            button.title = " \(done)/\(total)\(dot)\(upArrow)"
            let todo = total - done
            button.toolTip = "\(title)：已完成 \(done)/\(total)（剩余 \(todo) 项待办）" + (dirty > 0 ? "，\(dirty) 项待同步到 Wiki" : "") + upTip
        } else {
            button.title = " 迭代\(upArrow)"
            button.toolTip = "SprintBar 云店迭代助手" + upTip
        }
        button.font = NSFont.monospacedDigitSystemFont(ofSize: 12.5, weight: .medium)
    }

    @objc private func handleStatusBarClick(_ sender: AnyObject?) {
        guard let event = NSApp.currentEvent else {
            togglePopover()
            return
        }
        if event.type == .rightMouseUp {
            showContextMenu()
        } else {
            togglePopover()
        }
    }

    private func togglePopover() {
        guard let button = statusItem.button else { return }
        if popover.isShown {
            popover.performClose(nil)
        } else {
            NSApp.activate(ignoringOtherApps: true)
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            popover.contentViewController?.view.window?.makeKey()
            viewModel.refreshIfStale()
        }
    }

    private func showContextMenu() {
        let menu = NSMenu()
        menu.addItem(NSMenuItem(title: "刷新百联 Wiki 任务", action: #selector(menuRefresh), keyEquivalent: "r"))
        if viewModel.totalDirtyCount > 0 {
            menu.addItem(NSMenuItem(title: "同步 \(viewModel.totalDirtyCount) 项变更到 Wiki", action: #selector(menuSyncWiki), keyEquivalent: "s"))
        } else {
            menu.addItem(NSMenuItem(title: "同步/修复当前迭代 Wiki 行高亮", action: #selector(menuSyncWiki), keyEquivalent: "s"))
        }
        menu.addItem(NSMenuItem(title: "生成并复制本周周报", action: #selector(menuCopyReport), keyEquivalent: "c"))
        menu.addItem(NSMenuItem(title: "在浏览器打开当前迭代 Wiki", action: #selector(menuOpenWiki), keyEquivalent: "o"))
        menu.addItem(.separator())
        if let upd = viewModel.availableUpdate {
            menu.addItem(NSMenuItem(title: "一键更新到 v\(upd.version)", action: #selector(menuInstallUpdate), keyEquivalent: "u"))
        } else {
            menu.addItem(NSMenuItem(title: "检查软件更新...", action: #selector(menuCheckUpdate), keyEquivalent: "u"))
        }
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "退出 SprintBar", action: #selector(menuQuit), keyEquivalent: "q"))

        for item in menu.items {
            item.target = self
        }
        statusItem.menu = menu
        statusItem.button?.performClick(nil)
        // 弹出后立即清空 statusItem.menu，恢复左键直接打开 Popover 的行为
        statusItem.menu = nil
    }

    @objc private func menuRefresh() {
        viewModel.refreshWiki()
    }

    @objc private func menuSyncWiki() {
        viewModel.syncCurrentIterationToWiki()
    }

    @objc private func menuCopyReport() {
        viewModel.generateAndCopyReport()
    }

    @objc private func menuOpenWiki() {
        viewModel.openCurrentWikiInBrowser()
    }

    @objc private func menuCheckUpdate() {
        Task { await viewModel.checkForUpdates(silent: false) }
    }

    @objc private func menuInstallUpdate() {
        viewModel.performOneClickUpdate()
    }

    @objc private func menuQuit() {
        NSApp.terminate(nil)
    }
}
