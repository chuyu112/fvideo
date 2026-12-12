"""Shared content rules for showroom drafts. Keep source cases and asset names intact."""

import re

SHOWROOM_WORDING = (
    "标题、口播和分镜都围绕展厅内选货、试戴或展示。不要提互联网或远程购买渠道。"
    "如需说光线，用“自然光下看底子和通透”，不指定靠窗的位置。"
)
_FORBIDDEN = re.compile(r"[线線綫]上|[网網][络絡路上]|窗[边邊邉]")
_SPACING = re.compile(r"[\s\u200b-\u200d\ufeff]+")


def wording_issue(text):
    if _FORBIDDEN.search(_SPACING.sub("", text)):
        return "出现禁用词，请改写。" + SHOWROOM_WORDING
    return None


def check_wording(text):
    issue = wording_issue(text)
    if issue:
        raise ValueError(issue)
    return text


def draft_wording_issue(item):
    # Inspect deliverables, not old skeleton snapshots, attachment paths or usage history.
    for key in ("title", "hook", "cta_keyword", "copywriting", "english_copywriting", "creative_brief", "video_prompt"):
        issue = wording_issue(str(item.get(key) or ""))
        if issue:
            return issue
    parts = ("guest_copy", "pivot_line", "spokesperson_copy")
    return wording_issue("".join(str(item.get(key) or "") for key in parts))
