#!/bin/bash
# Sign and verify the exact helper that's about to be embedded. The SDK and
# external editor are optional on older Macs that can only run the Studio.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
app="$root/macos/.build/editroom/DerivedData/Build/Products/Release/Editroom.app"
bin="$app/Contents/MacOS/Editroom"
build=0
if [[ ! -x "$bin" ]] || ! codesign --verify --strict "$app" 2>/dev/null; then build=1; fi
for file in "$root"/macos/Editroom/{FVideo*.swift,*.py} \
            "$root"/macos/Sources/FVideoApp/EditroomLink.swift "$root"/scripts/build_editroom.sh; do
  if [[ "$file" -nt "$bin" ]]; then build=1; fi
done
if [[ "$build" = 1 ]]; then
  PYTHONDONTWRITEBYTECODE=1 "$root/scripts/build_editroom.sh"
fi
codesign --verify --strict "$app"
"$root/scripts/test_editroom_timeline.sh"
"$root/scripts/test_editroom.sh" "$bin"
"$root/scripts/test_editroom_subtitles.sh" "$bin"
"$root/scripts/test_editroom_render.sh" "$bin"
