"""Adapt the pinned, disposable Editroom source tree. Never touch an installed app."""
from pathlib import Path
import plistlib
import re
import shutil
import sys

root = Path(sys.argv[1])
src = root / "Editroom"
pbx = root / "Editroom.xcodeproj/project.pbxproj"
# No updater, Swift package downloads or embedded third-party ffmpeg executable.
project = pbx.read_text()
for section in ("PBXCopyFilesBuildPhase", "XCRemoteSwiftPackageReference", "XCSwiftPackageProductDependency"):
    project = re.sub(rf"/\* Begin {section} section \*/.*?/\* End {section} section \*/", "", project, flags=re.S)
pbx.write_text("".join(line for line in project.splitlines(True)
                       if "Sparkle" not in line and "ffmpeg" not in line))
(pbx.parent / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved").unlink(missing_ok=True)
for name in ("UpdateDriver.swift", "Updates.swift"):
    (src / "App" / name).unlink()

app = src / "App/EditroomApp.swift"
text = app.read_text().replace("@main\nstruct EditroomApp", "struct EditroomApp")
app.write_text("".join(line for line in text.splitlines(True)
                       if "Updates.shared." not in line and "Self.carryOverFromCutAndPlay()" not in line))
settings = src / "UI/SettingsView.swift"
text = settings.read_text().split("// MARK: Updates")[0].replace(', updates = "Updates"', '')
settings.write_text("".join(line for line in text.splitlines(True) if "case .updates:" not in line))

# Closing a named project must flush even an intentionally emptied timeline.
# Keep the tab open if the atomic save failed. Preserve untitled recovery behavior.
model = src / "Model/EditorModel.swift"
text = model.read_text()
old = """            guard !quitting, isDirty, !project.clips.isEmpty else { return true }
            if fileURL != nil { autosaveNow(); return true }"""
new = """            if fileURL != nil {
                autosaveNow()
                return !isDirty
            }
            guard !quitting, isDirty, !project.clips.isEmpty else { return true }"""
if text.count(old) != 1:
    raise RuntimeError("Editroom confirmDiscard has changed, review auto-save before building")
text = text.replace(old, new)
# A background save of an older snapshot must finish before a manual/closing
# save. The background writer only dispatches its completion asynchronously.
write = "    private func write(to url: URL) {\n        commitLive()"
if text.count(write) != 1:
    raise RuntimeError("Editroom writer has changed, review auto-save before building")
text = text.replace(write, write + "\n        if autosaveInFlight { autosaveQueue.sync {} }")
# Restore old auto-fitted captions in memory before the timeline and
# preview are built. An open alone must not force a write to the user's file.
anchor = "        var p = p\n        for i in p.assets.indices where p.assets[i].bookmark == nil"
if text.count(anchor) != 1:
    raise RuntimeError("Editroom project loading changed, review subtitle compatibility")
model.write_text(text.replace(anchor, anchor.replace("var p = p", "var p = p\n        p.restoreFVideoSubtitleSizes()")))

# Scope caches/recovery to this build and don't start an agent server by default.
for file in src.rglob("*.swift"):
    text = file.read_text()
    changed = text.replace('"Editroom/', '"FVideo/Editroom/').replace(
        'Library/Application Support/Editroom/', 'Library/Application Support/FVideo/Editroom/'
    ).replace('object(forKey: "agentsEnabled") as? Bool ?? true',
              'object(forKey: "agentsEnabled") as? Bool ?? false')
    if changed != text:
        file.write_text(changed)
from timeline import adapt
adapt(src)
for name in ("FVideoEntry.swift", "FVideoTaskTools.swift"):
    shutil.copyfile(Path(__file__).with_name(name), src / "App" / name)
shutil.copyfile(Path(__file__).parent.parent / "Sources/FVideoApp/EditroomLink.swift", src / "App/EditroomLink.swift")
media = src / "Engine/MediaStore.swift"
media.write_text(media.read_text() + "\n" + Path(__file__).with_name("FVideoRender.swift").read_text())
toolbar = src / "UI/ContentView.swift"
text = toolbar.read_text()
anchor = '                PillButton(title: "Export", prominent: true)'
if text.count(anchor) != 1:
    raise RuntimeError("Editroom toolbar changed")
toolbar.write_text(text.replace(anchor, '                FVideoTaskTools(model: model)\n' + anchor))

info = root / "Info.plist"
plist = plistlib.loads(info.read_bytes())
for key in ("SUEnableAutomaticChecks", "SUFeedURL", "SUPublicEDKey"):
    plist.pop(key, None)
for item in plist["CFBundleDocumentTypes"]:
    item["LSHandlerRank"] = "None"
plist["UTImportedTypeDeclarations"] = plist.pop("UTExportedTypeDeclarations")
info.write_bytes(plistlib.dumps(plist))
