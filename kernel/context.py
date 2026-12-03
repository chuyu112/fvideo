from __future__ import annotations

import json
from typing import Any

from kernel.models import CanonicalMessage


class ContextCompiler:
    """
    将数据库中的厂商无关事件流，按目标模型动态编译为干净、零污染的 Prompt 序列。
    更换底层模型时，始终保证上下文完整连贯。
    """

    def __init__(self, max_recent_messages: int = 16, max_chars_budget: int = 48_000) -> None:
        self.max_recent_messages = max_recent_messages
        self.max_chars_budget = max_chars_budget

    def compile(
        self,
        *,
        base_system_prompt: str,
        frozen_memory: str,
        active_skill_docs: list[str],
        structured_task_state: dict[str, Any] | None,
        rolling_summary: str,
        recent_messages: list[CanonicalMessage],
    ) -> list[dict[str, Any]]:
        sys_parts = [base_system_prompt.strip()]
        if frozen_memory:
            sys_parts.append(frozen_memory)
        if active_skill_docs:
            sys_parts.append("<loaded_skills>\n" + "\n---\n".join(active_skill_docs) + "\n</loaded_skills>")
        if structured_task_state:
            # 确定性任务状态显式注入，绝不靠聊天记录去猜任务进度
            state_str = json.dumps(structured_task_state, ensure_ascii=False, indent=2)
            sys_parts.append(f"<current_task_state>\n{state_str}\n</current_task_state>")
        if rolling_summary:
            sys_parts.append(f"<earlier_conversation_summary>\n{rolling_summary}\n</earlier_conversation_summary>")

        compiled: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(sys_parts)}]

        selected = recent_messages[-self.max_recent_messages :]
        used_chars = len(compiled[0]["content"])

        kept_tail: list[dict[str, Any]] = []
        for msg in reversed(selected):
            text = msg.content
            if msg.artifacts:
                text += f"\n[Artifacts: {', '.join(msg.artifacts)}]"
            if used_chars + len(text) > self.max_chars_budget and kept_tail:
                break
            entry: dict[str, Any] = {"role": msg.role, "content": text}
            if msg.tool_calls:
                entry["tool_calls"] = msg.tool_calls
            if msg.tool_call_id:
                entry["tool_call_id"] = msg.tool_call_id
            kept_tail.append(entry)
            used_chars += len(text)

        compiled.extend(reversed(kept_tail))
        return compiled
