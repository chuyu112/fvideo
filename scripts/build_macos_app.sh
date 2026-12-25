#!/usr/bin/env bash
# 打包 FVideo.app。只有 Command Line Tools、没有 Xcode 时，macOS 27 SDK 会把
# SwiftUI 的 @State 编成外部宏，而 CLT 不带 SwiftUIMacros 插件。这时改用已安装的
# 最新 MacOSX26.x SDK。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MACOS_DIR="$ROOT_DIR/macos"
DEST="$ROOT_DIR/FVideo.app"

developer_dir_is_xcode() {
  local dev_dir="${1:-}"
  [[ "$dev_dir" == *"/Xcode.app/"* || "$dev_dir" == *"/Xcode.app" ]]
}

sdk_requires_swiftui_macros() {
  local sdk="$1"
  local fw iface
  for fw in SwiftUICore.framework SwiftUI.framework; do
    local framework="$sdk/System/Library/Frameworks/$fw"
    [[ -d "$framework" ]] || continue
    while IFS= read -r iface; do
      [[ -n "$iface" ]] || continue
      if grep -q 'StateMacro' "$iface"; then
        return 0
      fi
    done < <(find -L "$framework" -name '*.swiftinterface' 2>/dev/null || true)
  done
  return 1
}

swiftui_macros_plugin_present() {
  local dev_dir="$1"
  local dir candidate
  local dirs=(
    "$dev_dir/usr/lib/swift/host/plugins"
    "$dev_dir/usr/lib/swift/macosx/plugins"
  )
  if [[ -n "${SWIFT_BIN:-}" ]]; then
    dirs+=("$(cd "$(dirname "$SWIFT_BIN")/.." && pwd)/lib/swift/host/plugins")
    dirs+=("$(cd "$(dirname "$SWIFT_BIN")/.." && pwd)/lib/swift/macosx/plugins")
  fi
  for dir in "${dirs[@]}"; do
    [[ -d "$dir" ]] || continue
    for candidate in "$dir"/*SwiftUIMacros*; do
      if [[ -e "$candidate" ]]; then
        return 0
      fi
    done
  done
  return 1
}

newest_macosx26_sdk() {
  local sdks_dir="$1"
  local best="" best_ver="" sdk name ver chosen
  [[ -d "$sdks_dir" ]] || return 0
  shopt -s nullglob
  for sdk in "$sdks_dir"/MacOSX26*.sdk; do
    [[ -d "$sdk" && ! -L "$sdk" ]] || continue
    name="$(basename "$sdk")"
    ver="${name#MacOSX}"
    ver="${ver%.sdk}"
    [[ "$ver" == "26" || "$ver" == 26.* ]] || continue
    if [[ "$ver" == "26" ]]; then
      ver="26.0"
    fi
    if [[ -z "$best_ver" ]]; then
      best="$sdk"
      best_ver="$ver"
      continue
    fi
    chosen="$(printf '%s\n%s\n' "$best_ver" "$ver" | sort -V | tail -n 1)"
    if [[ "$chosen" == "$ver" ]]; then
      best="$sdk"
      best_ver="$ver"
    fi
  done
  shopt -u nullglob
  printf '%s\n' "$best"
}

# 不改环境变量。需要回退时把 SDK 绝对路径打到 stdout；否则什么都不输出。
resolve_build_sdkroot() {
  local dev_dir="$1"
  local default_sdk="$2"
  local fallback
  if developer_dir_is_xcode "$dev_dir"; then
    return 0
  fi
  if [[ ! -d "$default_sdk" ]] || ! sdk_requires_swiftui_macros "$default_sdk"; then
    return 0
  fi
  if swiftui_macros_plugin_present "$dev_dir"; then
    return 0
  fi
  fallback="$(newest_macosx26_sdk "$(dirname "$default_sdk")")"
  printf '%s\n' "$fallback"
}

prepare_swift_sdk() {
  if [[ -n "${SDKROOT:-}" ]]; then
    echo "Using SDKROOT from the environment: $SDKROOT"
    return 0
  fi
  local dev_dir default_sdk chosen
  dev_dir="$(xcode-select -p 2>/dev/null || true)"
  default_sdk="$(xcrun --sdk macosx --show-sdk-path 2>/dev/null || true)"
  if [[ -z "$dev_dir" || -z "$default_sdk" ]]; then
    return 0
  fi
  SWIFT_BIN="$(xcrun --find swift 2>/dev/null || true)"
  chosen="$(resolve_build_sdkroot "$dev_dir" "$default_sdk")"
  if [[ -z "$chosen" ]]; then
    if ! developer_dir_is_xcode "$dev_dir" \
      && [[ -d "$default_sdk" ]] \
      && sdk_requires_swiftui_macros "$default_sdk" \
      && ! swiftui_macros_plugin_present "$dev_dir"; then
      echo "ERROR: Command Line Tools SDK $(basename "$default_sdk") needs SwiftUIMacros, and no MacOSX26.x SDK is installed." >&2
      exit 1
    fi
    return 0
  fi
  export SDKROOT="$chosen"
  echo "No Xcode selected, and $(basename "$default_sdk") needs the SwiftUIMacros plugin which Command Line Tools does not ship. Using SDKROOT=$SDKROOT"
}

run_swift() {
  if [[ -n "${SDKROOT:-}" ]]; then
    xcrun --sdk "$SDKROOT" swift "$@"
  else
    swift "$@"
  fi
}

resolve_sign_identity() {
  if [[ -n "${FVIDEO_SIGN_IDENTITY:-}" ]]; then
    printf '%s\n' "$FVIDEO_SIGN_IDENTITY"
    return 0
  fi
  local found
  found="$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Apple Development:/ {print $2; exit}' || true)"
  if [[ -n "$found" ]]; then
    printf '%s\n' "$found"
  else
    printf '%s\n' "-"
  fi
}

# Replacing an ad-hoc signed host while it or its helper runs can make
# macOS alternate between two identities for the same Documents permission.
check_installation_idle() {
  local executable processes
  processes="$(ps -axww -o comm=)" || return 1
  while IFS= read -r executable; do
    case "$executable" in
      "$DEST/Contents/MacOS/FVideoApp"|"$DEST/Contents/Helpers/Editroom.app/Contents/MacOS/Editroom"|\
      "$ROOT_DIR/workspace/fvideo-app-backups/"*/FVideo.app/Contents/MacOS/FVideoApp|\
      "$ROOT_DIR/workspace/fvideo-app-backups/"*/FVideo.app/Contents/Helpers/Editroom.app/Contents/MacOS/Editroom)
        echo "请先保存并退出 FVideo 和 Editroom，再安装。未替换正在运行的应用。" >&2
        return 1 ;;
    esac
  done <<< "$processes"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  check_installation_idle
  # Clean stale SwiftPM build cache if migrated from a different path/user
  if [ -f "$MACOS_DIR/.build/release.yaml" ] && ! grep -q "$ROOT_DIR" "$MACOS_DIR/.build/release.yaml" 2>/dev/null; then
    echo "Cleaning stale SwiftPM build cache..."
    (cd "$MACOS_DIR"; run_swift package clean)
  fi

  prepare_swift_sdk

  echo "Building FVideoApp (Swift release binary)..."
  cd "$MACOS_DIR"
  run_swift build -c release

  BIN_PATH="$(run_swift build -c release --show-bin-path)/FVideoApp"
  if [ ! -x "$BIN_PATH" ]; then
    echo "ERROR: Compiled binary not found at $BIN_PATH" >&2
    exit 1
  fi

  editor="$MACOS_DIR/.build/editroom/DerivedData/Build/Products/Release/Editroom.app"
  embed=no
  if [[ "$(uname -m)" == arm64 && "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ]] &&
      { [[ -x "$editor/Contents/MacOS/Editroom" ]] || developer_dir_is_xcode "$(xcode-select -p)"; }; then
    "$ROOT_DIR/scripts/ensure_editroom.sh"
    embed=yes
  else
    echo "Editroom needs Apple silicon, macOS 14 and Xcode. Keeping FVideo's built-in editor."
  fi

  echo "Assembling $DEST ..."
  mkdir -p "$ROOT_DIR/workspace"
  STAGE="$(mktemp -d "$ROOT_DIR/workspace/.fvideo-build.XXXXXXXX")"
  trap 'rm -rf "$STAGE"' EXIT
  APP_BUNDLE="$STAGE/FVideo.app"
  mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
  cp "$BIN_PATH" "$APP_BUNDLE/Contents/MacOS/FVideoApp"
  chmod +x "$APP_BUNDLE/Contents/MacOS/FVideoApp"

  # Generate crisp native macOS AppIcon.icns
  ICON_TMP="$STAGE"
  ICONSET_DIR="$ICON_TMP/AppIcon.iconset"
  mkdir -p "$ICONSET_DIR"

  run_swift - "$ICON_TMP/icon_1024.png" <<'SWIFT_ICON'
import AppKit
import Foundation

let outPath = CommandLine.arguments[1]
let size: CGFloat = 1024
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: Int(size),
    pixelsHigh: Int(size),
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!
NSGraphicsContext.saveGraphicsState()
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = ctx
let cg = ctx.cgContext

// Rounded squircle background with deep studio indigo-violet gradient
let rect = CGRect(x: 64, y: 64, width: 896, height: 896)
let path = CGPath(roundedRect: rect, cornerWidth: 200, cornerHeight: 200, transform: nil)
cg.addPath(path)
cg.clip()

let colors = [
    NSColor(calibratedRed: 0.08, green: 0.11, blue: 0.24, alpha: 1.0).cgColor,
    NSColor(calibratedRed: 0.23, green: 0.18, blue: 0.56, alpha: 1.0).cgColor,
    NSColor(calibratedRed: 0.92, green: 0.36, blue: 0.28, alpha: 1.0).cgColor
] as CFArray
let gradient = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0.0, 0.58, 1.0])!
cg.drawLinearGradient(gradient, start: CGPoint(x: 120, y: 920), end: CGPoint(x: 920, y: 100), options: [])

// Subtle top glass highlight
cg.setFillColor(NSColor.white.withAlphaComponent(0.10).cgColor)
cg.fillEllipse(in: CGRect(x: 120, y: 540, width: 784, height: 500))

// Film play badge + "FV" studio monogram
let playPath = CGMutablePath()
playPath.move(to: CGPoint(x: 420, y: 690))
playPath.addLine(to: CGPoint(x: 420, y: 450))
playPath.addLine(to: CGPoint(x: 645, y: 570))
playPath.closeSubpath()
cg.setFillColor(NSColor.white.withAlphaComponent(0.95).cgColor)
cg.addPath(playPath)
cg.fillPath()

let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 170, weight: .heavy),
    .foregroundColor: NSColor.white
]
let title = NSAttributedString(string: "FVideo", attributes: attrs)
let textSize = title.size()
title.draw(at: CGPoint(x: (size - textSize.width) / 2.0, y: 210))

NSGraphicsContext.restoreGraphicsState()
let pngData = rep.representation(using: .png, properties: [:])!
try pngData.write(to: URL(fileURLWithPath: outPath))
SWIFT_ICON

  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$ICON_TMP/icon_1024.png" --out "$ICONSET_DIR/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" "$ICON_TMP/icon_1024.png" --out "$ICONSET_DIR/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET_DIR" -o "$APP_BUNDLE/Contents/Resources/AppIcon.icns"

  cat > "$APP_BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>FVideo</string>
  <key>CFBundleExecutable</key>
  <string>FVideoApp</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.fvideo.studio.macos</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>FVideo</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.2.9</string>
  <key>CFBundleVersion</key>
  <string>12</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSPrincipalClass</key>
  <string>NSApplication</string>
</dict>
</plist>
PLIST

  SIGN_ID="$(resolve_sign_identity)"
  echo "Signing with identity: $SIGN_ID"
  if [[ "$embed" == yes ]]; then
    mkdir -p "$APP_BUNDLE/Contents/Helpers"
    ditto "$editor" "$APP_BUNDLE/Contents/Helpers/Editroom.app"
    codesign --force --sign "$SIGN_ID" "$APP_BUNDLE/Contents/Helpers/Editroom.app"
  fi
  codesign --force --sign "$SIGN_ID" "$APP_BUNDLE"
  codesign --verify --deep --strict "$APP_BUNDLE"
  # Only replace an installed app after a successful build, sign and verification.
  # Keep the previous app intact so switching back never requires a rebuild.
  check_installation_idle
  backup=""
  if [[ -e "$DEST" ]]; then
    backup_root="$ROOT_DIR/workspace/fvideo-app-backups"
    mkdir -p "$backup_root"
    backup="$(mktemp -d "$backup_root/$(date +%Y%m%d-%H%M%S).XXXXXX")/FVideo.app"
    mv "$DEST" "$backup"
    echo "Backup: $backup"
  fi
  if ! mv "$APP_BUNDLE" "$DEST"; then
    if [[ -n "$backup" && ! -e "$DEST" ]]; then mv "$backup" "$DEST"; fi
    exit 1
  fi
  echo "SUCCESS: Built $DEST"
fi
