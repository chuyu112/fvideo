"""A read-only local CLI adapter and a no-network preview writer."""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .engine import MARKETS


def codex_write(prompt, count):
    binary = shutil.which("codex")
    if not binary:
        mac = Path(
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        )
        if not mac.is_file():
            raise RuntimeError("未找到 Codex CLI。可选择 --offline 离线试写。")
        binary = str(mac)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["copies"],
        "properties": {
            "copies": {"type": "array", "minItems": count, "maxItems": count, "items": {"type": "string"}}
        },
    }
    with tempfile.TemporaryDirectory(prefix="showroom-") as folder:
        work = Path(folder)
        spec = work / "schema.json"
        out = work / "result.json"
        spec.write_text(json.dumps(schema))
        cmd = [
            binary,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--output-schema",
            str(spec),
            "--output-last-message",
            str(out),
            "-",
        ]
        try:
            result = subprocess.run(
                cmd,
                cwd=folder,
                timeout=180,
                check=False,
                capture_output=True,
                text=True,
                input="只作为文本生成器作答，不读取文件、不执行命令、不调用工具。\n" + prompt,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("文案模型超时，请检查连接或使用离线模式。") from exc
        if result.returncode or not out.is_file():
            msg = "生成失败，请检查 Codex CLI 版本、登录状态和网络。"
            if "quota" in result.stderr.lower() or "usage limit" in result.stderr.lower():
                msg = "文案模型额度不足。"
            raise RuntimeError(msg)
        obj = json.loads(out.read_text())
        if not isinstance(obj, dict) or "copies" not in obj:
            raise ValueError("文案模型未返回预期格式")
        return obj["copies"]


def offline_write(task, shape, rng, seen):
    """Preview the chosen structure, without calling a model or consuming source scripts."""
    locale = task.market if task.market in ("tw", "hk") else "zh"
    sample = shape["examples"][locale]
    market = MARKETS[task.market][1]
    brand = "拾花集珠宝" if locale == "zh" else "拾花集珠寶"
    clause = ("喺" if locale == "hk" else "在") + market + brand + "，"
    opening = sample[task.role].replace("{地}", market)
    if market in opening:
        clause = ("喺" if locale == "hk" else "在") + brand + "，"
    labels = list(task.products)
    rng.shuffle(labels)
    names = "、".join(labels)
    body = sample["body"].replace("{款}", names)
    prefix = (
        ("我帶你睇" if locale == "hk" else "我帶你看" if locale == "tw" else "我带你看")
        if task.role == "host"
        else ("我嚟睇" if locale == "hk" else "我來看" if locale == "tw" else "我来看")
    )
    lead = f"{market}{brand}，{prefix}{names}。"
    for text in (
        opening + clause + body + sample["end"],
        opening + clause + body,
        opening + lead + sample["end"],
        opening + lead,
        lead + sample["end"],
    ):
        if re.sub(r"\W", "", text) not in seen and len(text) <= task.seconds * 5.6:
            return text
    raise ValueError("离线试写无法在当前时长内覆盖所选款式并保持差异，请延长时长或切换到模型生成。")
