#!/bin/bash
# Optional companion, deliberately outside the ordinary FVideo build.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
rev=d6427de6c4b187e712a49e058fef199cccad85e6
digest=8ae949c2ddd8f18e8370e4be8b7b27813a6965c0b77cdfc7b0c58dd9280fd4d4
cache="$root/macos/.build/editroom"
mkdir -p "$cache"
stage="$(mktemp -d "$cache/stage.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
archive="$cache/$rev.tar.gz"
if [ ! -f "$archive" ]; then
  curl -fsSL --max-time 120 "https://codeload.github.com/robbietilton/Editroom/tar.gz/$rev" -o "$stage/download"
  echo "$digest  $stage/download" | shasum -a 256 -c -
  mv "$stage/download" "$archive"
fi
echo "$digest  $archive" | shasum -a 256 -c -
tar -xzf "$archive" -C "$stage"
src="$stage/Editroom-$rev"
python3 "$root/macos/Editroom/prepare.py" "$src"
xcodebuild -quiet -project "$src/Editroom.xcodeproj" -scheme Editroom \
  -derivedDataPath "$cache/DerivedData" -configuration Release -destination 'platform=macOS,arch=arm64' \
  PRODUCT_BUNDLE_IDENTIFIER=com.fvideo.studio.editroom DEVELOPMENT_TEAM= \
  CODE_SIGNING_ALLOWED=NO ARCHS=arm64 build
app="$cache/DerivedData/Build/Products/Release/Editroom.app"
cp "$src/LICENSE" "$app/Contents/Resources/Editroom-LICENSE.txt"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
echo "$app"
