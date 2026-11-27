#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT_DIR="$(dirname "$SCRIPT_DIR")"
PLIST_SRC="${SCRIPT_DIR}/Info.plist"
VERSION="${VERSION:-$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$PLIST_SRC")}"
APP_BUNDLE="${OUT_DIR}/SprintBar.app"
ZIP_PATH="${OUT_DIR}/SprintBar.zip"
DMG_PATH="${OUT_DIR}/SprintBar-${VERSION}.dmg"
BUILD_TMP="$(mktemp -d)"
trap 'rm -rf "$BUILD_TMP"' EXIT

rm -rf "$APP_BUNDLE"
mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources"
cp "$PLIST_SRC" "${APP_BUNDLE}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "${APP_BUNDLE}/Contents/Info.plist"

# 内嵌后端脚本，确保 SprintBar.app 拖入 /Applications 或通过 DMG 分发到其他 Mac 时完全自包含
cp "${OUT_DIR}/weekly_report.py" "${APP_BUNDLE}/Contents/Resources/weekly_report.py"
chmod +x "${APP_BUNDLE}/Contents/Resources/weekly_report.py"

# 1. 生成原生 AppIcon.icns
ICON_PNG="${BUILD_TMP}/icon_1024.png"
ICONSET="${BUILD_TMP}/AppIcon.iconset"
mkdir -p "$ICONSET"
/usr/bin/swift "${SCRIPT_DIR}/make_icon.swift" "$ICON_PNG"
for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" "$ICON_PNG" --out "${ICONSET}/icon_${sz}x${sz}.png" >/dev/null
  dbl=$((sz * 2))
  sips -z "$dbl" "$dbl" "$ICON_PNG" --out "${ICONSET}/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "${APP_BUNDLE}/Contents/Resources/AppIcon.icns"

# 2. 编译通用二进制（Intel x86_64 + Apple Silicon arm64）；如环境不支持交叉编译则回退本机架构
SRC_FILES=(
  "${SCRIPT_DIR}/Updater.swift"
  "${SCRIPT_DIR}/Models.swift"
  "${SCRIPT_DIR}/ContentView.swift"
  "${SCRIPT_DIR}/SprintBarApp.swift"
)
COMMON_FLAGS=(-O -parse-as-library -framework AppKit -framework SwiftUI -framework Combine -framework CryptoKit)

if /usr/bin/swiftc "${COMMON_FLAGS[@]}" -target x86_64-apple-macosx14.0 "${SRC_FILES[@]}" -o "${BUILD_TMP}/SprintBar_x86_64" \
   && /usr/bin/swiftc "${COMMON_FLAGS[@]}" -target arm64-apple-macosx14.0 "${SRC_FILES[@]}" -o "${BUILD_TMP}/SprintBar_arm64"; then
  lipo -create "${BUILD_TMP}/SprintBar_x86_64" "${BUILD_TMP}/SprintBar_arm64" -output "${APP_BUNDLE}/Contents/MacOS/SprintBar"
  echo "Compiled Universal Binary (x86_64 + arm64) v${VERSION}"
else
  /usr/bin/swiftc "${COMMON_FLAGS[@]}" -target "$(uname -m)-apple-macosx14.0" "${SRC_FILES[@]}" -o "${APP_BUNDLE}/Contents/MacOS/SprintBar"
  echo "Compiled Native Binary ($(uname -m)) v${VERSION}"
fi

codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true
echo "Built App: ${APP_BUNDLE}"

# 3. 打包远程热更新包 SprintBar.zip（使用 ditto 完整保留可执行位与 Bundle 结构）
rm -f "$ZIP_PATH"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$APP_BUNDLE" "$ZIP_PATH"
ZIP_SHA256="$(shasum -a 256 "$ZIP_PATH" | awk '{print $1}')"
echo "Built Update Zip: ${ZIP_PATH} (SHA256: ${ZIP_SHA256})"

# 4. 打包标准 macOS DMG（供新用户首次拖拽安装）
if [[ "${1:-}" != "--no-dmg" ]]; then
  DMG_STAGE="${BUILD_TMP}/dmg_stage"
  mkdir -p "$DMG_STAGE"
  cp -R "$APP_BUNDLE" "${DMG_STAGE}/SprintBar.app"
  ln -s /Applications "${DMG_STAGE}/Applications"
  cat > "${DMG_STAGE}/安装说明.txt" <<'TXT'
SprintBar 迭代助手 安装与自动更新说明：
1. 将 SprintBar.app 拖拽到右侧的 Applications（应用程序）文件夹中（确保后续支持一键远程自动更新）。
2. 打开 SprintBar.app，顶部菜单栏会出现迭代进度图标。
3. 首次使用时，点击弹窗右下角「设置」填入百联 Wiki 个人访问令牌（PAT）与姓名关键字即可。
   （若 macOS 首次提示“无法验证开发者”，请在 Finder 中右键 SprintBar.app -> 打开，或在 系统设置 -> 隐私与安全性 中点“仍要打开”；后续通过应用内“一键更新”升级将不再弹窗。）
TXT
  rm -f "$DMG_PATH"
  hdiutil create \
    -volname "SprintBar ${VERSION}" \
    -srcfolder "$DMG_STAGE" \
    -ov \
    -format UDZO \
    "$DMG_PATH" >/dev/null
  echo "Built DMG: ${DMG_PATH}"
fi
