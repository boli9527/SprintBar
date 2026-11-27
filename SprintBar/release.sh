#!/bin/bash
set -euo pipefail

# 用法：
#   bash SprintBar/release.sh 1.1.1 "修复 xxx，新增 xxx"
# 自动完成：修改版本号 -> 编译通用包与 DMG/ZIP -> 生成 latest.json -> 提交推送 Git Tag -> 发布 GitHub Release 并上传安装包

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"
PLIST_PATH="${SCRIPT_DIR}/Info.plist"
OWNER="boli9527"
REPO="SprintBar"

NEW_VERSION="${1:-}"
RELEASE_NOTES="${2:-常规体验优化与问题修复}"

if [[ -z "$NEW_VERSION" ]]; then
  echo "用法: bash SprintBar/release.sh <版本号> [更新说明]"
  echo "示例: bash SprintBar/release.sh 1.1.1 \"新增 xxx 功能\""
  exit 1
fi
NEW_VERSION="${NEW_VERSION#v}"
TAG="v${NEW_VERSION}"

cd "$REPO_DIR"

# 1. 更新 Info.plist 版本号与构建号
CUR_BUILD="$(/usr/libexec/PlistBuddy -c "Print :CFBundleVersion" "$PLIST_PATH" 2>/dev/null || echo "1")"
if [[ "$CUR_BUILD" =~ ^[0-9]+$ ]]; then
  NEXT_BUILD=$((CUR_BUILD + 1))
else
  NEXT_BUILD=1
fi
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${NEW_VERSION}" "$PLIST_PATH"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${NEXT_BUILD}" "$PLIST_PATH"

# 2. 构建 Universal App + SprintBar.zip + SprintBar-<ver>.dmg
VERSION="$NEW_VERSION" bash "${SCRIPT_DIR}/build.sh"

ZIP_PATH="${REPO_DIR}/SprintBar.zip"
DMG_PATH="${REPO_DIR}/SprintBar-${NEW_VERSION}.dmg"
ZIP_SHA256="$(shasum -a 256 "$ZIP_PATH" | awk '{print $1}')"
PUB_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

# 3. 生成双通道兜底清单 latest.json
python3 - "$NEW_VERSION" "$NEXT_BUILD" "$PUB_AT" "$OWNER" "$REPO" "$TAG" "$ZIP_SHA256" "$RELEASE_NOTES" <<'PY'
import json, sys
from pathlib import Path

ver, build, pub_at, owner, repo, tag, sha256, notes = sys.argv[1:9]
manifest = {
    "version": ver,
    "build": build,
    "published_at": pub_at,
    "download_url": f"https://github.com/{owner}/{repo}/releases/download/{tag}/SprintBar.zip",
    "dmg_url": f"https://github.com/{owner}/{repo}/releases/download/{tag}/SprintBar-{ver}.dmg",
    "html_url": f"https://github.com/{owner}/{repo}/releases/tag/{tag}",
    "sha256": sha256,
    "notes": notes,
}
Path("latest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

# 4. 提交并推送代码与 Tag
git add -A
if ! git diff --cached --quiet; then
  git commit -m "release: ${TAG} - ${RELEASE_NOTES}"
fi
git tag -f "$TAG"
git push origin HEAD:main
git push -f origin "$TAG"

# 5. 通过 GitHub REST API 创建/更新 Release 并上传 SprintBar.zip 与 DMG
python3 - "$OWNER" "$REPO" "$TAG" "$NEW_VERSION" "$ZIP_SHA256" "$RELEASE_NOTES" "$ZIP_PATH" "$DMG_PATH" <<'PY'
import json, os, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

owner, repo, tag, ver, sha256, notes, zip_path, dmg_path = sys.argv[1:9]

token = os.environ.get("GITHUB_TOKEN", "").strip()
if not token:
    p = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        timeout=5,
    )
    cred = dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)
    token = cred.get("password", "").strip()

if not token:
    sys.exit("未找到 GitHub Token（可设置 GITHUB_TOKEN 环境变量或登录 git credential），代码与 Tag 已推送，请手动上传 Release 附件。")

headers = {
    "Authorization": f"token {token}",
    "Accept": "application/vnd.github+json",
    "User-Agent": "SprintBar-Release-Script",
}

def api_req(method: str, url: str, data: bytes = None, content_type: str = "application/json"):
    h = dict(headers)
    if data is not None:
        h["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8")) if raw else {}

body_md = f"""{notes}

---
- 首次安装请下载 **`SprintBar-{ver}.dmg`**，拖入 `Applications` 即可。
- 已安装用户可直接在菜单栏 `SprintBar` 内点击 **「一键更新」** 自动无感升级。
- SHA256: `{sha256}`
"""

api_base = f"https://api.github.com/repos/{owner}/{repo}"
release_obj = None
try:
    release_obj = api_req("GET", f"{api_base}/releases/tags/{tag}")
    release_obj = api_req(
        "PATCH",
        f"{api_base}/releases/{release_obj['id']}",
        json.dumps({"name": f"SprintBar {tag}", "body": body_md, "draft": False, "prerelease": False}).encode("utf-8"),
    )
except urllib.error.HTTPError as e:
    if e.code == 404:
        release_obj = api_req(
            "POST",
            f"{api_base}/releases",
            json.dumps(
                {
                    "tag_name": tag,
                    "target_commitish": "main",
                    "name": f"SprintBar {tag}",
                    "body": body_md,
                    "draft": False,
                    "prerelease": False,
                }
            ).encode("utf-8"),
        )
    else:
        raise

rel_id = release_obj["id"]
existing_assets = {a["name"]: a["id"] for a in release_obj.get("assets", [])}

for fpath, ctype in ((zip_path, "application/zip"), (dmg_path, "application/x-apple-diskimage")):
    p = Path(fpath)
    if not p.exists():
        continue
    if p.name in existing_assets:
        req = urllib.request.Request(f"{api_base}/releases/assets/{existing_assets[p.name]}", headers=headers, method="DELETE")
        urllib.request.urlopen(req, timeout=30).read()
    upload_url = f"https://uploads.github.com/repos/{owner}/{repo}/releases/{rel_id}/assets?name={p.name}"
    print(f"Uploading {p.name} ({p.stat().st_size // 1024} KB)...")
    api_req("POST", upload_url, p.read_bytes(), content_type=ctype)

print(f"\nRelease published successfully: {release_obj.get('html_url')}")
print(f"Direct DMG Download: https://github.com/{owner}/{repo}/releases/download/{tag}/SprintBar-{ver}.dmg")
PY
