#!/usr/bin/env bash
# 检查 build_macos_app.sh 在没有 Xcode、且默认 SDK 需要 SwiftUIMacros 时，
# 会选中已安装的最新 MacOSX26.x SDK。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=build_macos_app.sh
source "$ROOT/scripts/build_macos_app.sh"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

(
  ps() { echo "$running"; }
  for running in "$DEST/Contents/MacOS/FVideoApp" "$DEST/Contents/Helpers/Editroom.app/Contents/MacOS/Editroom"     "$ROOT_DIR/workspace/fvideo-app-backups/v1/FVideo.app/Contents/MacOS/FVideoApp"; do
    if check_installation_idle 2>/dev/null; then fail "running app was ignored"; fi
  done
  running="/Applications/Other.app/Contents/MacOS/Editroom"
  check_installation_idle || fail "unrelated editor blocked installation"
)

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p \
  "$TMP/CLT/SDKs/MacOSX26.1.sdk/System/Library/Frameworks/SwiftUI.framework/Modules" \
  "$TMP/CLT/SDKs/MacOSX26.5.sdk/System/Library/Frameworks/SwiftUI.framework/Modules" \
  "$TMP/CLT/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUI.framework/Modules" \
  "$TMP/Xcode.app/Contents/Developer/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUI.framework/Modules"

printf '%s\n' '// @State is still a property wrapper' \
  > "$TMP/CLT/SDKs/MacOSX26.5.sdk/System/Library/Frameworks/SwiftUI.framework/Modules/SwiftUI.swiftinterface"
printf '%s\n' '@attached(accessor) macro State<Value>() = #externalMacro(module: "SwiftUIMacros", type: "StateMacro")' \
  > "$TMP/CLT/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUI.framework/Modules/SwiftUI.swiftinterface"
cp "$TMP/CLT/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUI.framework/Modules/SwiftUI.swiftinterface" \
  "$TMP/Xcode.app/Contents/Developer/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUI.framework/Modules/SwiftUI.swiftinterface"
ln -s MacOSX27.2.sdk "$TMP/CLT/SDKs/MacOSX.sdk"

newest="$(newest_macosx26_sdk "$TMP/CLT/SDKs")"
[[ "$newest" == "$TMP/CLT/SDKs/MacOSX26.5.sdk" ]] || fail "newest 26 SDK was $newest"

chosen="$(resolve_build_sdkroot "$TMP/CLT" "$TMP/CLT/SDKs/MacOSX27.2.sdk")"
[[ "$chosen" == "$TMP/CLT/SDKs/MacOSX26.5.sdk" ]] || fail "CLT fallback was $chosen"

xcode_choice="$(resolve_build_sdkroot "$TMP/Xcode.app/Contents/Developer" "$TMP/Xcode.app/Contents/Developer/SDKs/MacOSX27.2.sdk")"
[[ -z "$xcode_choice" ]] || fail "Xcode should keep the default SDK, got $xcode_choice"

old_choice="$(resolve_build_sdkroot "$TMP/CLT" "$TMP/CLT/SDKs/MacOSX26.5.sdk")"
[[ -z "$old_choice" ]] || fail "26.5 SDK should not fall back, got $old_choice"

mkdir -p "$TMP/CLT/usr/lib/swift/host/plugins"
touch "$TMP/CLT/usr/lib/swift/host/plugins/libSwiftUIMacros.dylib"
with_plugin="$(resolve_build_sdkroot "$TMP/CLT" "$TMP/CLT/SDKs/MacOSX27.2.sdk")"
[[ -z "$with_plugin" ]] || fail "plugin present should keep the default SDK, got $with_plugin"

# Real macOS 27.2 layout: StateMacro lives in SwiftUICore.framework (not SwiftUI.framework),
# while MacOSX26.5 SwiftUICore mentions SwiftUIMacros (for @Entry) without StateMacro.
mkdir -p \
  "$TMP/CLT2/SDKs/MacOSX26.5.sdk/System/Library/Frameworks/SwiftUICore.framework/Versions/A/Modules/SwiftUICore.swiftmodule" \
  "$TMP/CLT2/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUICore.framework/Versions/A/Modules/SwiftUICore.swiftmodule"
printf '%s\n' 'module: "SwiftUIMacros", type: "EntryMacro"' \
  > "$TMP/CLT2/SDKs/MacOSX26.5.sdk/System/Library/Frameworks/SwiftUICore.framework/Versions/A/Modules/SwiftUICore.swiftmodule/arm64e-apple-macos.swiftinterface"
printf '%s\n' 'module: "SwiftUIMacros", type: "StateMacro"' \
  > "$TMP/CLT2/SDKs/MacOSX27.2.sdk/System/Library/Frameworks/SwiftUICore.framework/Versions/A/Modules/SwiftUICore.swiftmodule/arm64e-apple-macos.swiftinterface"
core_choice="$(resolve_build_sdkroot "$TMP/CLT2" "$TMP/CLT2/SDKs/MacOSX27.2.sdk")"
[[ "$core_choice" == "$TMP/CLT2/SDKs/MacOSX26.5.sdk" ]] || fail "SwiftUICore fallback was $core_choice"
core_old="$(resolve_build_sdkroot "$TMP/CLT2" "$TMP/CLT2/SDKs/MacOSX26.5.sdk")"
[[ -z "$core_old" ]] || fail "26.5 SwiftUICore should not fall back, got $core_old"

echo "SDK selection checks passed"
