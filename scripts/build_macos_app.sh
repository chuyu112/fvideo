#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MACOS_DIR="$ROOT_DIR/macos"
APP_BUNDLE="$ROOT_DIR/FVideo.app"

# Clean stale SwiftPM build cache if migrated from a different path/user
if [ -f "$MACOS_DIR/.build/release.yaml" ] && ! grep -q "$ROOT_DIR" "$MACOS_DIR/.build/release.yaml" 2>/dev/null; then
  echo "Cleaning stale SwiftPM build cache..."
  rm -rf "$MACOS_DIR/.build"
fi

echo "Building FVideoApp (Swift release binary)..."
cd "$MACOS_DIR"
swift build -c release

BIN_PATH="$(swift build -c release --show-bin-path)/FVideoApp"
if [ ! -x "$BIN_PATH" ]; then
  echo "ERROR: Compiled binary not found at $BIN_PATH" >&2
  exit 1
fi

echo "Assembling $APP_BUNDLE ..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
cp "$BIN_PATH" "$APP_BUNDLE/Contents/MacOS/FVideoApp"
chmod +x "$APP_BUNDLE/Contents/MacOS/FVideoApp"

# Generate crisp native macOS AppIcon.icns
ICON_TMP="$(mktemp -d)"
trap 'rm -rf "$ICON_TMP"' EXIT
ICONSET_DIR="$ICON_TMP/AppIcon.iconset"
mkdir -p "$ICONSET_DIR"

swift - "$ICON_TMP/icon_1024.png" <<'SWIFT_ICON'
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
  <string>1.1.0</string>
  <key>CFBundleVersion</key>
  <string>2</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSPrincipalClass</key>
  <string>NSApplication</string>
</dict>
</plist>
PLIST

# Ad-hoc codesign so macOS Gatekeeper / local launch runs smoothly
codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "SUCCESS: Built $APP_BUNDLE"
