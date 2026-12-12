"""Run with python3 -m showroom_copy [request.json] [--codex]."""

import argparse
import json
import sys
from pathlib import Path

from .engine import generate


def main():
    parser = argparse.ArgumentParser(description="拾花集 · 展厅系列口播")
    parser.add_argument("input", nargs="?", help="JSON 请求文件，省略则读取标准输入")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="用内置短句离线试写（默认）")
    mode.add_argument(
        "--codex", action="store_true", help="通过已登录的 Codex CLI 发送文案请求、讲述思路和开场示例"
    )
    parser.add_argument("--json", action="store_true", help="返回任务数组，默认只输出文案")
    parser.add_argument("--with-prompts", action="store_true", help="按定稿独立生成视频提示词草案")
    args = parser.parse_args()
    try:
        raw = Path(args.input).read_text() if args.input else sys.stdin.read()
        items = generate(
            json.loads(raw), mode="codex" if args.codex else "offline", with_prompts=args.with_prompts
        )
        print(
            json.dumps(items, ensure_ascii=False, indent=2)
            if args.json
            else "\n\n".join(
                item["copywriting"] + ("\n\n" + item["video_prompt"] if args.with_prompts else "")
                for item in items
            )
        )
    except (TypeError, ValueError, RuntimeError, OSError) as error:
        parser.exit(2, str(error) + "\n")


if __name__ == "__main__":
    main()
