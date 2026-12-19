#!/bin/bash
# Test the pinned timeline model with the same patches used for release.
# No app launch, network access, project files or media decoder are required.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -B - <<'PY'
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

build = Path("scripts/build_editroom.sh").read_text()
rev, digest = (re.search("^" + key + "=([0-9a-f]+)$", build, re.M)[1] for key in ("rev", "digest"))
archive = Path("macos/.build/editroom") / (rev + ".tar.gz")
if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
    sys.exit("请先运行 scripts/build_editroom.sh 准备经过校验的 Editroom 源码")
sys.path.insert(0, "macos/Editroom")
from timeline import adapt

with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp)
    with tarfile.open(archive) as tar:
        for file in ("Model/EditorModel.swift", "Model/Project.swift", "Model/ZoomMove.swift",
                     "Model/SpeedRamp.swift", "UI/TimelineCanvas.swift", "UI/TimelinePanel.swift",
                     "UI/PreviewView.swift"):
            path = src / file
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(tar.extractfile(f"Editroom-{rev}/Editroom/{file}").read())
    adapt(src)
    model = src / "Model"
    editor = (model / "EditorModel.swift").read_text()
    project = (model / "Project.swift").read_text()
    # Omit only the file-location helpers. Keep the real clip, split, linkage,
    # trim, selection, insertion and deletion behavior used by the adapter.
    a = project.index("extension Project {\n    /// Records where")
    b = project.index("enum TrackToken", a)
    (model / "Project.swift").write_text(project[:a] + project[b:])
    def member(prefix):
        start = editor.index("    " + prefix)
        line = editor[start:editor.index("\n", start)]
        if line.endswith("}"):
            return line
        return editor[start:editor.index("\n    }", start) + 6]
    methods = [member("func " + name + "(") for name in (
        "payloadDuration", "makeClips", "insert", "deleteSelection",
        "splitAtPlayhead", "split", "clearMediaPicks", "releaseCaptions")]
    selection = member("@Published var selection:")
    drag = editor[editor.index('enum DragPayload'):editor.index('\n}', editor.index('enum DragPayload'))+2]
    harness = Path("macos/Editroom/TimelineSmoke.swift").read_text()
    (model / "EditorModel.swift").write_text(harness.replace("// INSERT UPSTREAM", "\n".join([selection]+methods))
                                                    .replace("// DRAG PAYLOAD", drag))
    subprocess.run(["swiftc", "-parse-as-library", *sorted(model.glob("*.swift")), "-o", src/"check"], check=True)
    subprocess.run([src / "check"], check=True)
PY
