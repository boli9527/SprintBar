import AppKit
import CryptoKit
import Foundation

struct AppUpdateInfo: Codable, Equatable, Sendable {
    let version: String
    let build: String?
    let publishedAt: String?
    let downloadURL: String
    let dmgURL: String?
    let sha256: String?
    let notes: String?
    let htmlURL: String?

    enum CodingKeys: String, CodingKey {
        case version
        case build
        case publishedAt = "published_at"
        case downloadURL = "download_url"
        case dmgURL = "dmg_url"
        case sha256
        case notes
        case htmlURL = "html_url"
    }
}

private struct GitHubReleaseResponse: Decodable {
    struct Asset: Decodable {
        let name: String
        let browserDownloadURL: String

        enum CodingKeys: String, CodingKey {
            case name
            case browserDownloadURL = "browser_download_url"
        }
    }

    let tagName: String
    let body: String?
    let htmlURL: String?
    let publishedAt: String?
    let assets: [Asset]

    enum CodingKeys: String, CodingKey {
        case tagName = "tag_name"
        case body
        case htmlURL = "html_url"
        case publishedAt = "published_at"
        case assets
    }
}

enum UpdateError: LocalizedError {
    case networkFailure(String)
    case readOnlyVolume
    case parentDirNotWritable(String)
    case invalidArchive
    case checksumMismatch
    case installLaunchFailed(String)

    var errorDescription: String? {
        switch self {
        case .networkFailure(let msg):
            return "检查或下载更新失败：\(msg)"
        case .readOnlyVolume:
            return "当前正从只读磁盘映像（DMG）运行，请先将 SprintBar.app 拖入“应用程序”文件夹后再点一键更新。"
        case .parentDirNotWritable(let dir):
            return "当前应用所在目录（\(dir)）无写入权限，请将 SprintBar.app 移至“应用程序”或个人目录后再试。"
        case .invalidArchive:
            return "更新包解压校验失败，未找到有效的 SprintBar.app。"
        case .checksumMismatch:
            return "更新包 SHA-256 校验不一致，已中止安装以保护本地应用安全。"
        case .installLaunchFailed(let msg):
            return "启动自动替换脚本失败：\(msg)"
        }
    }
}

enum AppUpdater {
    static let githubOwner = "boli9527"
    static let githubRepo = "SprintBar"
    static let repoWebURL = "https://github.com/\(githubOwner)/\(githubRepo)"

    // 三通道高可用元数据：优先走无匿名速率限制的 latest.json（适配办公网共享公网 IP），最后回退 GitHub Releases API
    private static let manifestURLs: [URL] = [
        URL(string: "https://raw.githubusercontent.com/\(githubOwner)/\(githubRepo)/main/latest.json")!,
        URL(string: "https://github.com/\(githubOwner)/\(githubRepo)/raw/main/latest.json")!,
    ]
    private static let releasesAPIURL = URL(string: "https://api.github.com/repos/\(githubOwner)/\(githubRepo)/releases/latest")!

    static var currentVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? "1.0.0"
    }

    static func isNewerVersion(remote: String, current: String) -> Bool {
        let rParts = normalizeVersion(remote)
        let cParts = normalizeVersion(current)
        let count = max(rParts.count, cParts.count)
        for i in 0..<count {
            let rv = i < rParts.count ? rParts[i] : 0
            let cv = i < cParts.count ? cParts[i] : 0
            if rv != cv {
                return rv > cv
            }
        }
        return false
    }

    private static func normalizeVersion(_ v: String) -> [Int] {
        let cleaned = v.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "^[vV]", with: "", options: .regularExpression)
        let mainPart = cleaned.split(separator: "-", maxSplits: 1).first.map(String.init) ?? cleaned
        return mainPart.split(separator: ".").map { Int($0) ?? 0 }
    }

    static func fetchLatestRelease() async throws -> AppUpdateInfo {
        var lastError: Error?

        // 通道 1 & 2：读取分支 latest.json（无 GitHub API 60次/小时共享 IP 匿名限流，办公网毫秒级响应）
        for baseURL in manifestURLs {
            do {
                var urlComp = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)!
                urlComp.queryItems = [URLQueryItem(name: "t", value: String(Int(Date().timeIntervalSince1970)))]
                var req = URLRequest(url: urlComp.url ?? baseURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
                req.setValue("SprintBar/\(currentVersion)", forHTTPHeaderField: "User-Agent")
                let (data, resp) = try await URLSession.shared.data(for: req)
                if let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode) {
                    return try JSONDecoder().decode(AppUpdateInfo.self, from: data)
                }
            } catch {
                lastError = error
            }
        }

        // 通道 3：GitHub Releases API 兜底（防止用户仅手动在网页端创建了 Release 而未跑 release.sh 更新 latest.json）
        do {
            var req = URLRequest(url: releasesAPIURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
            req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
            req.setValue("SprintBar/\(currentVersion)", forHTTPHeaderField: "User-Agent")
            let (data, resp) = try await URLSession.shared.data(for: req)
            if let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode) {
                let rel = try JSONDecoder().decode(GitHubReleaseResponse.self, from: data)
                if let zipAsset = rel.assets.first(where: { $0.name.lowercased().hasSuffix(".zip") }) {
                    let dmgAsset = rel.assets.first(where: { $0.name.lowercased().hasSuffix(".dmg") })
                    let ver = rel.tagName.replacingOccurrences(of: "^[vV]", with: "", options: .regularExpression)
                    let parsedSHA = extractSHA256(from: rel.body ?? "")
                    let cleanNotes = cleanReleaseNotes(rel.body ?? "")
                    return AppUpdateInfo(
                        version: ver,
                        build: nil,
                        publishedAt: rel.publishedAt,
                        downloadURL: zipAsset.browserDownloadURL,
                        dmgURL: dmgAsset?.browserDownloadURL,
                        sha256: parsedSHA,
                        notes: cleanNotes,
                        htmlURL: rel.htmlURL
                    )
                }
            }
        } catch {
            lastError = error
        }

        throw UpdateError.networkFailure(lastError?.localizedDescription ?? "无法连接 GitHub 更新源")
    }

    private static func extractSHA256(from body: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: "(?i)sha-?256\\s*[:：`]*\\s*([a-f0-9]{64})") else {
            return nil
        }
        let ns = body as NSString
        guard let match = regex.firstMatch(in: body, range: NSRange(location: 0, length: ns.length)),
              match.numberOfRanges > 1 else {
            return nil
        }
        return ns.substring(with: match.range(at: 1)).lowercased()
    }

    private static func cleanReleaseNotes(_ body: String) -> String {
        let lines = body.components(separatedBy: .newlines).filter { line in
            let low = line.trimmingCharacters(in: .whitespaces).lowercased()
            return !low.hasPrefix("sha256:") && !low.hasPrefix("sha-256:") && !low.contains("sprintbar.zip sha256")
        }
        return lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func downloadAndInstall(update: AppUpdateInfo) async throws {
        let currentAppURL = Bundle.main.bundleURL.standardizedFileURL
        let currentPath = currentAppURL.path

        // 防止用户在只读 DMG 卷内直接双击运行后点击更新导致替换失败
        if currentPath.hasPrefix("/Volumes/") {
            throw UpdateError.readOnlyVolume
        }
        let parentDir = currentAppURL.deletingLastPathComponent().path
        if !FileManager.default.isWritableFile(atPath: parentDir) {
            throw UpdateError.parentDirNotWritable(parentDir)
        }

        guard let downloadURL = URL(string: update.downloadURL) else {
            throw UpdateError.networkFailure("无效的更新包地址")
        }

        let workDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("sprintbar-update-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: workDir, withIntermediateDirectories: true)

        let zipPath = workDir.appendingPathComponent("SprintBar.zip")
        var req = URLRequest(url: downloadURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 120)
        req.setValue("SprintBar/\(currentVersion)", forHTTPHeaderField: "User-Agent")

        let (tempDownloadedURL, resp) = try await URLSession.shared.download(for: req)
        if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            try? FileManager.default.removeItem(at: workDir)
            throw UpdateError.networkFailure("HTTP \(http.statusCode)")
        }

        if FileManager.default.fileExists(atPath: zipPath.path) {
            try FileManager.default.removeItem(at: zipPath)
        }
        try FileManager.default.moveItem(at: tempDownloadedURL, to: zipPath)

        // 校验 SHA-256，防止网络截断或损坏包覆盖现有应用
        if let expected = update.sha256?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
           expected.count == 64 {
            let fileData = try Data(contentsOf: zipPath)
            let digest = SHA256.hash(data: fileData).map { String(format: "%02x", $0) }.joined()
            if digest != expected {
                try? FileManager.default.removeItem(at: workDir)
                throw UpdateError.checksumMismatch
            }
        }

        // 使用 macOS 原生 ditto 解压，完整保留可执行权限与符号链接
        let unpackDir = workDir.appendingPathComponent("unpacked", isDirectory: true)
        try FileManager.default.createDirectory(at: unpackDir, withIntermediateDirectories: true)
        let dittoProc = Process()
        dittoProc.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        dittoProc.arguments = ["-x", "-k", zipPath.path, unpackDir.path]
        try dittoProc.run()
        dittoProc.waitUntilExit()

        let newAppURL = unpackDir.appendingPathComponent("SprintBar.app", isDirectory: true)
        let newExecPath = newAppURL.appendingPathComponent("Contents/MacOS/SprintBar").path
        guard dittoProc.terminationStatus == 0,
              FileManager.default.isExecutableFile(atPath: newExecPath) else {
            try? FileManager.default.removeItem(at: workDir)
            throw UpdateError.invalidArchive
        }

        // 预先清除隔离属性，确保替换重启后不会触发 Gatekeeper 拦截弹窗
        let xattrProc = Process()
        xattrProc.executableURL = URL(fileURLWithPath: "/usr/bin/xattr")
        xattrProc.arguments = ["-cr", newAppURL.path]
        try? xattrProc.run()
        xattrProc.waitUntilExit()

        // 生成脱离当前进程的原子替换与重启脚本（带 .bak 失败自动回滚）
        let scriptURL = workDir.appendingPathComponent("install_update.sh")
        let scriptContent = """
        #!/bin/bash
        OLD_PID="$1"
        NEW_APP="$2"
        DEST_APP="$3"
        WORK_DIR="$4"

        for _ in $(seq 1 60); do
          if ! kill -0 "$OLD_PID" 2>/dev/null; then
            break
          fi
          sleep 0.15
        done

        BACKUP_APP="${DEST_APP}.bak"
        rm -rf "$BACKUP_APP"
        if [ -d "$DEST_APP" ]; then
          mv "$DEST_APP" "$BACKUP_APP"
        fi

        if mv "$NEW_APP" "$DEST_APP"; then
          rm -rf "$BACKUP_APP"
          /usr/bin/xattr -cr "$DEST_APP" 2>/dev/null || true
          /usr/bin/open "$DEST_APP"
        else
          if [ -d "$BACKUP_APP" ] && [ ! -d "$DEST_APP" ]; then
            mv "$BACKUP_APP" "$DEST_APP"
          fi
          /usr/bin/open "$DEST_APP"
        fi

        rm -rf "$WORK_DIR"
        """
        try scriptContent.write(to: scriptURL, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: scriptURL.path)

        let pid = String(ProcessInfo.processInfo.processIdentifier)
        let launcher = Process()
        launcher.executableURL = URL(fileURLWithPath: "/usr/bin/nohup")
        launcher.arguments = ["/bin/bash", scriptURL.path, pid, newAppURL.path, currentPath, workDir.path]
        launcher.standardOutput = FileHandle.nullDevice
        launcher.standardError = FileHandle.nullDevice
        do {
            try launcher.run()
        } catch {
            try? FileManager.default.removeItem(at: workDir)
            throw UpdateError.installLaunchFailed(error.localizedDescription)
        }

        // 退出旧进程，交由后台脚本完成覆盖并自动拉起新版本
        await MainActor.run {
            NSApp.terminate(nil)
        }
    }
}
