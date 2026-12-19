#!/bin/bash
# Package an opt-in preview without running the production installer or replacing FVideo.app.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
editor="$root/macos/.build/editroom/DerivedData/Build/Products/Release/Editroom.app"
"$root/scripts/ensure_editroom.sh"
swift build --package-path "$root/macos" -c release
bin="$(swift build --package-path "$root/macos" -c release --show-bin-path)"
out="${1:-$root/workspace/editroom-preview}"
mkdir -p "$out"
stage="$(mktemp -d "$out/.pack.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
app="$stage/FVideo Editroom.app"
dest="$out/FVideo Editroom.app"
if [[ -e "$dest" ]]; then
  echo "已保留旧测试版，请指定新的输出目录。$dest" >&2
  exit 1
fi
mkdir -p "$app/Contents/"{MacOS,Resources,Helpers}
cp "$bin/FVideoApp" "$app/Contents/MacOS/"
ditto "$editor" "$app/Contents/Helpers/Editroom.app"
cp "$editor/Contents/Resources/AppIcon.icns" "$app/Contents/Resources/"
python3 - "$app/Contents/Info.plist" <<'PY'
import plistlib
import sys
with open(sys.argv[1], 'wb') as f:
    plistlib.dump(dict(CFBundleIdentifier='com.fvideo.studio.editroompreview',
        CFBundleName='FVideo Editroom', CFBundleDisplayName='FVideo Editroom',
        CFBundleExecutable='FVideoApp', CFBundleIconFile='AppIcon.icns',
        CFBundlePackageType='APPL', CFBundleShortVersionString='1.1', CFBundleVersion='2',
        CFBundleDevelopmentRegion='zh_CN', LSMinimumSystemVersion='14.0',
        NSPrincipalClass='NSApplication', NSHighResolutionCapable=True), f)
PY
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
mv "$app" "$dest"
echo "$dest"
