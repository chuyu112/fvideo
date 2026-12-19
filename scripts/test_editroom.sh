#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
helper="${1:-$root/macos/.build/editroom/DerivedData/Build/Products/Release/Editroom.app/Contents/MacOS/Editroom}"
test -x "$helper"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
ffmpeg -v error -f lavfi -i color=white:s=180x320:r=24:d=1 \
  -f lavfi -i anullsrc=r=48000:cl=stereo:d=1 -c:v libx264 -c:a aac "$dir/竖屏 01.mp4"
ffmpeg -v error -f lavfi -i color=gray:s=320x180:r=30:d=1 -an -c:v libx264 "$dir/横屏.mp4"
printf 'invalid' > "$dir/无效.mp4"
swiftc "$root/macos/Sources/FVideoApp/EditroomLink.swift" "$root/macos/Sources/FVideoApp/EditroomLibrary.swift" "$root/macos/Sources/FVideoApp/EditroomBridge.swift" "$root/macos/Editroom/BridgeSmoke.swift" -o "$dir/check"
"$dir/check" "$dir" "$helper"
