from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from copy_brain.attribution import compute_strategy_weights
from copy_brain.config import CopyBrainConfig
from copy_brain.guardrails import check_brand_guardrails, load_brand_guardrails
from copy_brain.models import CopyRecord
from copy_brain.store import CopyBrainStore
from kernel.guard import GuardedExecutor
from kernel.models import CapabilityRequest, CapabilityType, ReviewVerdict

_WRITER_TOOL_NAMES = [
    "read_playbook_and_guardrails",
    "query_attribution_leaderboard",
    "search_viral_patterns",
    "get_recent_copies",
    "browse_strategy_seeds",
]

DRAFT_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title", "copywriting", "hypothesis"],
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "copywriting": {"type": "string", "minLength": 1},
        "content_format": {"type": "string", "minLength": 1},
        "duration_sec": {"type": "number", "exclusiveMinimum": 0},
        "structure_beats": {
            "type": "array",
            "items": {"type": "string"},
        },
        "hypothesis": {"type": "string", "minLength": 1},
        "explore_mode": {"type": "boolean"},
        "lineage": {
            "type": "object",
            "properties": {
                "content_format": {"type": "string"},
                "tactic_id": {"type": "string"},
                "seed_skeleton_id": {"type": "string"},
                "inspired_by_pattern_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "playbook_version": {"type": "string"},
            },
        },
    },
}

WRITER_DECISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["action"],
    "properties": {
        "action": {"type": "string", "enum": ["call_tool", "finalize_drafts"]},
        "tool": {"type": "string", "enum": _WRITER_TOOL_NAMES},
        "args": {
            "type": "object",
            "properties": {
                "region": {"type": "string"},
                "platform": {"type": "string"},
                "limit": {"type": "integer"},
                "unused_first": {"type": "boolean"},
            },
        },
        "drafts": {
            "type": "array",
            "items": DRAFT_ITEM_SCHEMA,
        },
        "thought": {"type": "string"},
    },
}

WRITER_FORCED_FINALIZE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["action", "drafts"],
    "properties": {
        "action": {"type": "string", "enum": ["finalize_drafts"]},
        "drafts": {
            "type": "array",
            "minItems": 1,
            "items": DRAFT_ITEM_SCHEMA,
        },
        "thought": {"type": "string"},
    },
}

WRITER_REVISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["draft"],
    "properties": {
        "draft": DRAFT_ITEM_SCHEMA,
        "thought": {"type": "string"},
    },
}

REVIEW_VERDICT_SCHEMA: dict[str, Any] = ReviewVerdict.model_json_schema()

_GRADE_RANK = {"S": 0, "A": 1, "B": 2, "C": 3, "NONE": 4}


class CopyBrainWriterAgent:
    """
    Autonomous Tool-Use CopyBrain Writer Agent.

    Separates Dao (north-star front-end lead acquisition + immutable brand guardrails)
    from Shu (open-ended formats, durations, tactics, or freeform experiments).
    """

    def __init__(
        self,
        store: CopyBrainStore,
        executor: GuardedExecutor,
        config: CopyBrainConfig,
    ) -> None:
        self.store = store
        self.executor = executor
        self.config = config

    async def _exec_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        default_region: str,
        default_platform: str,
    ) -> dict[str, Any]:
        if tool_name == "read_playbook_and_guardrails":
            rules = load_brand_guardrails(self.config.brand_guardrails_file)
            playbook_md = self.store.read_playbook()
            region_spec: dict[str, Any] = {"region": default_region}
            try:
                from workflows.shihuaji_assets import get_region_profile

                rp = get_region_profile(default_region)
                region_spec = {
                    "region": rp.name,
                    "script_type": rp.script_type,
                    "currency": rp.currency,
                    "dialogue_language": rp.dialogue_language or rp.tone_guide,
                    "hairstyle_guide": rp.hairstyle_guide,
                    "wardrobe_guide": rp.wardrobe_guide,
                    "landmarks": rp.landmarks,
                    "street_and_scenes": rp.street_and_scenes or rp.local_cues,
                    "cities": rp.cities,
                    "cta_style": rp.cta_style,
                }
            except Exception:
                pass
            return {
                "playbook_version": self.store.current_playbook_version(),
                "playbook_md": playbook_md,
                "playbook_chars": len(playbook_md),
                "region_localization_spec": region_spec,
                "brand_guardrails": {
                    "read_only": True,
                    "brand_names": rules.get("brand_names", []),
                    "require_brand_presence": rules.get("require_brand_presence", True),
                    "allowed_origins": rules.get("allowed_origins", []),
                    "forbidden_origins": rules.get("forbidden_origins", []),
                    "forbidden_jade_terms_sample": list(rules.get("forbidden_jade_terms", []))[:10],
                    "forbid_standalone_jade_char": rules.get("forbid_standalone_jade_char", True),
                    "forbid_arabic_digits": rules.get("forbid_arabic_digits", True),
                    "compliance_risk_terms": rules.get("compliance_risk_terms", []),
                },
            }

        if tool_name == "query_attribution_leaderboard":
            region = str(args.get("region") or "").strip()
            platform = str(args.get("platform") or "").strip()
            limit = max(1, min(100, int(args.get("limit") or 20)))
            cohort_key = f"{platform}:{region}" if (platform and region) else None
            scores = await self.store.list_attribution_scores(cohort_key=cohort_key, limit=200)
            if not scores and cohort_key is not None:
                scores = await self.store.list_attribution_scores(limit=200)

            copies = {c.copy_id: c for c in await self.store.list_copies(limit=500)}
            quadrants = {
                "viral_winner": 0,
                "super_converter": 0,
                "empty_views": 0,
                "underperformer": 0,
            }
            ranked: list[dict[str, Any]] = []
            lineage_pairs: list[tuple[Any, dict[str, Any]]] = []
            for s in scores:
                quadrants[s.archetype_flag] = quadrants.get(s.archetype_flag, 0) + 1
                copy = copies.get(s.copy_id)
                lin = dict(copy.lineage) if copy else {}
                if copy and "content_format" not in lin:
                    lin["content_format"] = copy.content_format
                lineage_pairs.append((s, lin))
                ranked.append(
                    {
                        "copy_id": s.copy_id,
                        "title": copy.title if copy else "",
                        "region": copy.region if copy else "",
                        "content_format": copy.content_format if copy else "freeform",
                        "duration_sec": copy.duration_sec if copy else 30.0,
                        "composite_score": s.composite_score,
                        "lead_efficiency_score": s.lead_efficiency_score,
                        "leads_per_1k_views": s.leads_per_1k_views,
                        "archetype_flag": s.archetype_flag,
                        "lineage": lin,
                    }
                )

            effective_explore = max(0.25, float(self.config.explore_ratio))
            weights = compute_strategy_weights(lineage_pairs, explore_ratio=effective_explore)
            return {
                "cohort_filter": cohort_key or f"{default_platform}:{default_region} (all fallback)",
                "total_scored": len(ranked),
                "quadrants": quadrants,
                "top_copies": ranked[: min(limit, 10)],
                "bottom_copies": list(reversed(ranked[-min(limit, 5) :])) if len(ranked) > 1 else [],
                "strategy_weights": weights,
            }

        if tool_name == "search_viral_patterns":
            region = str(args.get("region") or default_region).strip()
            unused_first = bool(args.get("unused_first", True))
            limit = max(1, min(50, int(args.get("limit") or 10)))

            regional = await self.store.list_viral_patterns(region=region, limit=limit * 2) if region else []
            all_patterns = await self.store.list_viral_patterns(limit=limit * 3)
            seen_ids = {p.pattern_id for p in regional}
            combined = list(regional) + [p for p in all_patterns if p.pattern_id not in seen_ids]

            combined.sort(
                key=lambda p: (
                    _GRADE_RANK.get(p.comment_proof_grade, 4),
                    0 if (unused_first and p.times_used == 0) else 1,
                    p.times_used,
                    -p.unique_inquirer_count,
                )
            )
            selected = combined[:limit]
            # Strictly expose abstract principles & VoC questions — NEVER verbatim competitor scripts.
            return {
                "count": len(selected),
                "patterns": [
                    {
                        "pattern_id": p.pattern_id,
                        "region_hint": p.region_hint,
                        "content_format": p.content_format,
                        "duration_bucket": p.duration_bucket,
                        "attention_mechanism": p.attention_mechanism,
                        "narrative_tactic": p.narrative_tactic,
                        "trust_threshold_device": p.trust_threshold_device,
                        "inquiry_trigger": p.inquiry_trigger,
                        "comment_proof_grade": p.comment_proof_grade,
                        "unique_inquirer_count": p.unique_inquirer_count,
                        "comment_geo_signals": p.comment_geo_signals,
                        "comment_voc_questions": p.comment_voc_questions,
                        "comment_cta_compliance": p.comment_cta_compliance,
                        "abstract_principles": p.abstract_principles,
                        "times_used": p.times_used,
                        "avg_lead_score": p.avg_lead_score,
                    }
                    for p in selected
                ],
            }

        if tool_name == "get_recent_copies":
            region = str(args.get("region") or default_region).strip()
            limit = max(1, min(50, int(args.get("limit") or 15)))
            copies = await self.store.list_copies(region=region or None, limit=limit)
            return {
                "region": region,
                "count": len(copies),
                "recent_copies": [
                    {
                        "copy_id": c.copy_id,
                        "title": c.title,
                        "opening_24": c.copywriting[:24],
                        "content_format": c.content_format,
                        "duration_sec": c.duration_sec,
                        "explore_mode": c.explore_mode,
                        "lineage": c.lineage,
                        "created_at": c.created_at,
                    }
                    for c in copies
                ],
            }

        if tool_name == "browse_strategy_seeds":
            skel_path = Path(self.config.skeletons_path)
            if not skel_path.exists() or not skel_path.is_file():
                return {
                    "available": False,
                    "freeform_allowed": True,
                    "seeds": [],
                    "note": "skeletons.json not found; use freeform or patterns from search_viral_patterns.",
                }
            try:
                raw = json.loads(skel_path.read_text(encoding="utf-8"))
            except Exception as exc:
                return {
                    "available": False,
                    "freeform_allowed": True,
                    "seeds": [],
                    "note": f"Failed to parse skeletons.json ({exc}); use freeform.",
                }
            raw_list = raw.get("skeletons") if isinstance(raw, dict) else []
            seeds = []
            for item in raw_list or []:
                if not isinstance(item, dict) or not item.get("enabled", True):
                    continue
                seeds.append(
                    {
                        "skeleton_id": item.get("id", ""),
                        "name": item.get("name", ""),
                        "family": item.get("family", ""),
                        "mechanism": item.get("mechanism", ""),
                    }
                )
            return {
                "available": True,
                "freeform_allowed": True,
                "seeds": seeds,
                "note": (
                    "Seeds are optional equal inspiration only (never mandatory). "
                    "You may cite a seed_skeleton_id OR set tactic_id='freeform', "
                    "and freely pick any content_format and duration_sec."
                ),
            }

        return {"error": f"Unknown tool: {tool_name}"}

    def _build_writer_system_prompt(
        self,
        *,
        region: str,
        platform: str,
        count: int,
        goal: str,
        brief: str,
        include_skit: bool = False,
    ) -> str:
        from workflows.shihuaji_assets import TAIWAN_COPY_RULE, get_region_profile

        explore_pct = round(max(0.25, float(self.config.explore_ratio)) * 100)
        brief_line = f"\n补充简报：{brief}" if brief.strip() else ""
        regional_copy_rule = f"{TAIWAN_COPY_RULE}\n" if get_region_profile(region).id == "tw" else ""
        skit_rule = (
            "- 短剧模式已手动开启（`include_skit: true`）：除商业宣传片外，"
            "可按需加入情景短剧、主客对话、街头拦截小剧场等剧情形态。\n"
            if include_skit
            else (
                "- 默认宣传片模式（`include_skit: false`，短剧默认关闭）：所有稿件一律按**商业获客宣传片**创作"
                "（如源头探展口播、15s 超短快剪、黑底金字 Q&A 问答卡、自问自答保价清障、货盘微距/实戴混剪等），"
                "**禁止默认输出情景短剧、双人小剧场或剧情演绎**。\n"
            )
        )
        return (
            "你是 CopyBrain 前端获客自主编剧 Agent。\n"
            "核心「道」（不可动摇的第一性原理）：\n"
            "1. 唯一北极星目标 = 获客（让公域刷到视频的人停下来，并带着低阻力理由立刻评论留暗号/问价/问地址/私信）。\n"
            "2. 前端绝不抢后端的活：不在公域长篇讲课、不做深度科普或强行推销。\n"
            "3. 合规底线只读不可违背（由 brand_guardrails.yaml 定义）。\n\n"
            "开放「术」（绝不锁死单一形态或固定时长）：\n"
            "- 你可以自由选择任意商业宣传片形态 `content_format`（如 15s 视觉冲击快剪、20–30s 探展口播、"
            "黑底金字 Q&A 卡、纯高端货运镜、自问自答物流清障或自创 `freeform`）"
            "与任意合适时长 `duration_sec`，无需拘泥于单一骨架。\n"
            f"{skit_rule}"
            f"- 保留至少 {explore_pct}% 的探索配额（`explore_mode: true`）用于验证拆解出的高实证新基因或新形态。\n\n"
            f"本次任务：为地区 `{region}`、平台 `{platform}`、目标 `{goal}` 创作 {count} 条文案。{brief_line}\n"
            "地区全域本土化铁律（地区 → 文案 → 提示词 → 生成视频内容）："
            "目标地区直接决定对白与旁白语言（含字形/货币/双语字幕）、出镜人物发型、气候与阶层服饰穿搭、"
            "城市地标、微观街景与生活场景；写 `copywriting` 与 `structure_beats` 时"
            "务必完整体现该地区的六维本土化细节。\n"
            "真实人设、多元叙事与商业常识铁律（最高准则：写文案要带脑子，懂常识，懂人性，不浮夸！）：\n"
            "1. 叙事结构多元化随机：绝不是每条都写成「访客去逛展厅」！"
            "自由在「品牌/主理人直接推荐」「单品自然光实拍/预算对比」「痛点解答」「偶尔来客逛展」之间多元随机切换。\n"
            "2. 真实人设与身份边界（访客就不是花花！）："
            "若前 15 秒采用当地访客/顾客视角，她就只是普通买家——保持人设简单自然"
            "（一条讲透一个日常场景，绝不硬编复杂职业支线如回某区教琴再被家长追问，"
            "也不编造「请假跨岛/请假去」等刻意折腾），前 15 秒完全可以自然提及「拾花集珠宝」；"
            "转入后段时**严禁突然自称「我是花花 / 我係花花」或写「花花带你挑」**，"
            "应自然承接「这就是拾花集珠宝 / 呢度就係拾花集珠寶」；"
            "只有非访客、由主理人亲自直说时才可自称「我是花花」"
            "（大陆专业做翡翠二十年的团队，照顾当地字形、称呼与货币习惯，不堆砌「呢/啦/喔」尾音）。\n"
            "3. 展厅与收口 CTA 原则：根据主题选择当地展厅体验或品牌直接推荐，开头直接讲货品卖点。"
            "主理人直接推荐不报展厅面积，结尾不用刻意请观众留言要地址。"
            "按实测百条原片数据，八成高转化收口为极简评论口令"
            "（中文数字「一一一/六六六/八八八/加一」或两字词「画册/报价/平安扣/无事牌/翡翠」）"
            "搭配**「发你最新翡翠画册 / 详细报价」**（比空泛的「我带你挑」更有获得感）。"
            "原料产地永远说缅甸翡翠，严禁说「广东源头/四会源头」，口播禁用阿拉伯数字。\n"
            f"{regional_copy_rule}"
            "4. 懂商业地产常识、时间线逻辑与地道行话：\n"
            "   - 三千平米超大展厅（如曼谷三千多平 / 台湾郊区九百多坪）只限于特定大场地，严禁一刀切统一套用到其他地区！"
            "香港、新加坡寸土寸金，展厅面积不可能跟台湾郊区比（严禁写香港三万二千呎、新加坡三万两千平方尺）；"
            "加拿大、澳大利亚即便开展厅也就几百平精品空间。\n"
            "   - 即使在合适地区且确实是来客视角提到面积（同批最多一条，绝不条条复读），"
            "**绝对禁止说「面积超过XXXX的展厅/拾花集」「专程去超过XXXX的拾花集珠宝展厅」**（太假！），"
            "必须拆成真人自然短句（例：「表姐带我去拾花集珠宝，展厅很大，有九百多坪」「我专程去了拾花集珠宝，展厅就在曼谷，有三千多平，很阔气」；"
            "香港则写精致雅致或「展厅很宽敞，有一两千呎」或不报面积）。"
            "香港粤语用字准确（「交畀」勿写「交界」，「夾紅的」勿写「拼紅的士」，「等好翡翠人人戴得起」勿写「讓」，且严禁放工与午休混用等时间线矛盾）；翡翠行话说「打灯看种水、量厚装」，勿造词「看晶底」。\n"
            "工作流程：\n"
            f"- 你有最多 {self.config.max_writer_tool_turns} 轮自主决策机会。"
            "可调用工具：`read_playbook_and_guardrails`、`query_attribution_leaderboard`、"
            "`search_viral_patterns`、`get_recent_copies`、`browse_strategy_seeds`。\n"
            "- 收集足够依据后，输出 `action: \"finalize_drafts\"` 提交最终 `drafts`"
            "（每条必须附带 `hypothesis`、`explore_mode`、`content_format`、"
            "`duration_sec`、`structure_beats`、`lineage`）。"
        )

    async def _review_draft_fresh(
        self,
        *,
        draft: dict[str, Any],
        region: str,
        platform: str,
        goal: str,
        run_id: str,
        preferred_provider: str | None,
        budget_state: dict[str, Any],
    ) -> ReviewVerdict:
        from workflows.shihuaji_assets import TAIWAN_COPY_RULE, get_region_profile

        # Fresh-context Independent Reviewer: no writer tool_trace or thought history.
        regional_copy_rule = f"{TAIWAN_COPY_RULE}\n" if get_region_profile(region).id == "tw" else ""
        prompt = (
            "你是完全独立的前端获客文案质检评审员（全新隔离上下文，未参与创作，禁止为作者辩护）。\n"
            f"目标市场：{region}｜目标平台：{platform}｜北极星目标：{goal}\n"
            "请围绕以下前端获客维度严格评审：\n"
            "1. 前 3 秒停滑抓力（Hook stop-scroll power）；\n"
            "2. 低阻力真实联系/询盘理由（优先用极简评论口令换取「发你最新翡翠画册 / 详细报价」，"
            "不用刻意要地址，也避免空泛的「我带你挑」）；\n"
            "3. 身份边界与人设自然度（访客绝不能前半段演买家、后半段突然自称「我是花花 / 我係花花」；"
            "访客人设保持简单自然，严禁硬编复杂职业支线如回某区教琴再被家长追问，"
            "严禁编造「请假跨岛/请假去」等刻意折腾，严禁放工与午休混用等时间线穿帮；"
            "台湾口播不得连发油腻「呢/啦/喔」尾音）；\n"
            "4. 商业常识 + 地道行话检查（严禁给香港/新加坡或加澳乱套三千平米/三万二千呎超大面积"
            "或「面积超过XXXX的展厅」前置定语腔；非访客直卖不写展厅；"
            "香港粤语不得出现「交界」代「交畀」、「拼紅的士」代「夾紅的」；翡翠行话不得造词「看晶底」）；\n"
            "5. 前端边界（是否过度解释或抢占后端销售讲课，导致说完就走、没有咨询缺口）。\n\n"
            f"{regional_copy_rule}"
            f"待审标题：{draft.get('title', '')}\n"
            f"内容形态与时长：{draft.get('content_format', 'freeform')} / {draft.get('duration_sec', 30)}s\n"
            f"待审文案正文：\n{draft.get('copywriting', '')}\n\n"
            "请严格按 JSON Schema 返回评审结论（verdict: pass|fail|uncertain, score, blocking_issues, "
            "non_blocking_issues, evidence_checked, recommended_next_step）。"
        )
        req = CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id=run_id,
            node_name="copy_brain.writer.review",
            payload={
                "stage": "independent_review",
                "fresh_context": True,
                "prompt": prompt,
                "region": region,
                "platform": platform,
                "goal": goal,
                "draft": {
                    "title": draft.get("title", ""),
                    "copywriting": draft.get("copywriting", ""),
                    "content_format": draft.get("content_format", "freeform"),
                    "duration_sec": draft.get("duration_sec", 30.0),
                },
            },
            output_schema=REVIEW_VERDICT_SCHEMA,
            preferred_provider=preferred_provider,
            idempotent=False,
        )
        res = await self.executor.execute(req, budget_state)
        return ReviewVerdict.model_validate(res.data)

    async def _revise_draft(
        self,
        *,
        draft: dict[str, Any],
        feedback: list[str],
        region: str,
        platform: str,
        goal: str,
        revision_round: int,
        run_id: str,
        preferred_provider: str | None,
        budget_state: dict[str, Any],
    ) -> dict[str, Any]:
        rules = load_brand_guardrails(self.config.brand_guardrails_file)
        prompt = (
            f"你是 CopyBrain 编剧修订器（第 {revision_round} 轮修订）。\n"
            f"地区：{region}｜平台：{platform}｜目标：{goal}\n"
            f"只读品牌红线摘要：品牌名={rules.get('brand_names')}，"
            f"禁用货源={rules.get('forbidden_origins')}，禁混称玉，禁用阿拉伯数字 0-9。\n"
            f"当前稿件：\n{json.dumps(draft, ensure_ascii=False)}\n\n"
            f"必须修复以下阻塞问题：\n- " + "\n- ".join(feedback) + "\n\n"
            "请在保持高获客抓停力与选定内容形态的前提下完成修订，并按 JSON Schema 输出 `{\"draft\": {...}}`。"
        )
        req = CapabilityRequest(
            capability=CapabilityType.LLM_STRUCTURED,
            run_id=run_id,
            node_name=f"copy_brain.writer.revise_{revision_round}",
            payload={
                "stage": "writer_revise",
                "revision_round": revision_round,
                "prompt": prompt,
                "draft": draft,
                "feedback": feedback,
            },
            output_schema=WRITER_REVISION_SCHEMA,
            preferred_provider=preferred_provider,
            idempotent=False,
        )
        res = await self.executor.execute(req, budget_state)
        revised = dict(res.data.get("draft") or {})
        return revised

    def _normalize_draft(
        self,
        raw: dict[str, Any],
        *,
        playbook_version: str,
        provider_used: str,
    ) -> dict[str, Any]:
        lineage = dict(raw.get("lineage") or {})
        content_format = str(raw.get("content_format") or lineage.get("content_format") or "freeform").strip()
        lineage.setdefault("content_format", content_format)
        lineage.setdefault("playbook_version", playbook_version)
        lineage["playbook_version"] = playbook_version
        if provider_used and "model_used" not in lineage:
            lineage["model_used"] = provider_used

        duration_raw = raw.get("duration_sec")
        try:
            duration_sec = float(duration_raw) if duration_raw is not None else 30.0
        except (TypeError, ValueError):
            duration_sec = 30.0
        if duration_sec <= 0:
            duration_sec = 30.0

        return {
            "title": str(raw.get("title") or "").strip(),
            "copywriting": str(raw.get("copywriting") or "").strip(),
            "content_format": content_format or "freeform",
            "duration_sec": duration_sec,
            "structure_beats": list(raw.get("structure_beats") or []),
            "hypothesis": str(raw.get("hypothesis") or "").strip(),
            "explore_mode": bool(raw.get("explore_mode", False)),
            "lineage": lineage,
        }

    async def generate_copies(
        self,
        *,
        region: str,
        platform: str = "tiktok",
        count: int = 3,
        goal: str = "lead_acquisition",
        preferred_provider: str | None = None,
        enable_review: bool = True,
        include_skit: bool = False,
        brief: str = "",
        budget_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        budget = budget_state if budget_state is not None else {}
        run_id = f"cb_writer_{uuid.uuid4().hex[:12]}"
        playbook_version = self.store.current_playbook_version()
        system_prompt = self._build_writer_system_prompt(
            region=region,
            platform=platform,
            count=count,
            goal=goal,
            brief=brief,
            include_skit=include_skit,
        )

        transcript: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": (
                    f"请开始为 {region} ({platform}) 创作 {count} 条以 {goal} 为目标的文案。"
                    "先自主调用所需的研究工具了解数据与基因库，再提交 finalize_drafts。"
                ),
            }
        ]
        tool_trace: list[dict[str, Any]] = []
        raw_drafts: list[dict[str, Any]] = []
        writer_provider_used = ""

        max_turns = max(1, int(self.config.max_writer_tool_turns))
        for turn_idx in range(1, max_turns + 1):
            req = CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=run_id,
                node_name=f"copy_brain.writer.turn_{turn_idx}",
                payload={
                    "stage": "writer_decision",
                    "turn": turn_idx,
                    "max_turns": max_turns,
                    "system_prompt": system_prompt,
                    "messages": transcript,
                    "prompt": f"{system_prompt}\n\n当前对话与工具结果：\n{json.dumps(transcript, ensure_ascii=False)}",
                    "region": region,
                    "platform": platform,
                    "count": count,
                    "goal": goal,
                },
                output_schema=WRITER_DECISION_SCHEMA,
                preferred_provider=preferred_provider,
                idempotent=False,
            )
            res = await self.executor.execute(req, budget)
            writer_provider_used = res.provider
            decision = dict(res.data or {})
            action = decision.get("action")

            if action == "call_tool":
                tool_name = str(decision.get("tool") or "")
                args = dict(decision.get("args") or {})
                tool_output = await self._exec_tool(
                    tool_name,
                    args,
                    default_region=region,
                    default_platform=platform,
                )
                tool_trace.append(
                    {
                        "turn": turn_idx,
                        "tool": tool_name,
                        "args": args,
                        "thought": str(decision.get("thought") or ""),
                        "result": tool_output,
                    }
                )
                transcript.append({"role": "assistant", "content": json.dumps(decision, ensure_ascii=False)})
                transcript.append(
                    {
                        "role": "tool",
                        "tool": tool_name,
                        "content": json.dumps(tool_output, ensure_ascii=False),
                    }
                )
                continue

            if action == "finalize_drafts":
                raw_drafts = [dict(d) for d in (decision.get("drafts") or [])]
                break

        if not raw_drafts:
            force_prompt = (
                f"{system_prompt}\n\n"
                f"你已用完 {max_turns} 轮工具调用，现在必须立即输出 "
                f"`action: \"finalize_drafts\"` 并提交 {count} 条完整文案。\n"
                f"已有工具记录：\n{json.dumps(transcript, ensure_ascii=False)}"
            )
            force_req = CapabilityRequest(
                capability=CapabilityType.LLM_STRUCTURED,
                run_id=run_id,
                node_name="copy_brain.writer.force_finalize",
                payload={
                    "stage": "writer_force_finalize",
                    "system_prompt": system_prompt,
                    "messages": transcript,
                    "prompt": force_prompt,
                    "region": region,
                    "platform": platform,
                    "count": count,
                    "goal": goal,
                },
                output_schema=WRITER_FORCED_FINALIZE_SCHEMA,
                preferred_provider=preferred_provider,
                idempotent=False,
            )
            force_res = await self.executor.execute(force_req, budget)
            writer_provider_used = force_res.provider
            raw_drafts = [dict(d) for d in (force_res.data.get("drafts") or [])]

        # Guardrails + Fresh-Context Independent Review with bounded revision <= 2
        max_revisions = min(2, max(0, int(self.config.max_revision_rounds)))
        persisted_copies: list[dict[str, Any]] = []
        rejected_drafts: list[dict[str, Any]] = []
        review_summary: list[dict[str, Any]] = []
        cited_pattern_ids: list[str] = []

        for idx, raw_draft in enumerate(raw_drafts):
            draft = self._normalize_draft(
                raw_draft,
                playbook_version=playbook_version,
                provider_used=writer_provider_used,
            )
            revisions_used = 0
            approved = False
            last_guardrail_issues: list[str] = []
            last_review: ReviewVerdict | None = None

            for attempt in range(max_revisions + 1):
                guard_issues = check_brand_guardrails(
                    draft["copywriting"],
                    region,
                    guardrails_path=self.config.brand_guardrails_file,
                )
                last_guardrail_issues = guard_issues

                review: ReviewVerdict | None = None
                if enable_review:
                    review = await self._review_draft_fresh(
                        draft=draft,
                        region=region,
                        platform=platform,
                        goal=goal,
                        run_id=run_id,
                        preferred_provider=preferred_provider,
                        budget_state=budget,
                    )
                    last_review = review

                review_failed = review is not None and review.verdict == "fail"
                if not guard_issues and not review_failed:
                    approved = True
                    break

                if attempt >= max_revisions:
                    break

                feedback = list(guard_issues)
                if review_failed and review is not None:
                    if review.blocking_issues:
                        feedback.extend(review.blocking_issues)
                    elif review.non_blocking_issues:
                        feedback.extend(review.non_blocking_issues)
                    else:
                        feedback.append("独立评审未通过（verdict=fail），请增强前3秒停滑与低阻力咨询理由")
                revisions_used += 1
                revised_raw = await self._revise_draft(
                    draft=draft,
                    feedback=feedback,
                    region=region,
                    platform=platform,
                    goal=goal,
                    revision_round=revisions_used,
                    run_id=run_id,
                    preferred_provider=preferred_provider,
                    budget_state=budget,
                )
                draft = self._normalize_draft(
                    revised_raw,
                    playbook_version=playbook_version,
                    provider_used=writer_provider_used,
                )

            summary_item: dict[str, Any] = {
                "draft_index": idx,
                "title": draft["title"],
                "approved": approved,
                "revision_rounds_used": revisions_used,
                "guardrail_issues": last_guardrail_issues,
                "review": last_review.model_dump(mode="json") if last_review else None,
            }

            if approved:
                lineage = dict(draft["lineage"])
                if last_review is not None:
                    lineage["review_verdict"] = last_review.verdict
                    lineage["review_score"] = last_review.score
                record = CopyRecord(
                    region=region,
                    platform_target=platform,
                    goal=goal,
                    content_format=draft["content_format"],
                    title=draft["title"],
                    copywriting=draft["copywriting"],
                    structure_beats=draft["structure_beats"],
                    duration_sec=draft["duration_sec"],
                    hypothesis=draft["hypothesis"],
                    explore_mode=draft["explore_mode"],
                    lineage=lineage,
                )
                await self.store.save_copy(record)
                summary_item["copy_id"] = record.copy_id
                persisted_copies.append(record.model_dump(mode="json"))

                raw_pids = lineage.get("inspired_by_pattern_ids") or []
                if isinstance(raw_pids, list):
                    for pid in raw_pids:
                        if str(pid).strip():
                            cited_pattern_ids.append(str(pid).strip())
            else:
                rejected_drafts.append(
                    {
                        "draft": draft,
                        "guardrail_issues": last_guardrail_issues,
                        "review": last_review.model_dump(mode="json") if last_review else None,
                        "revision_rounds_used": revisions_used,
                    }
                )

            review_summary.append(summary_item)

        if cited_pattern_ids:
            await self.store.increment_pattern_usage(cited_pattern_ids)

        return {
            "copies": persisted_copies,
            "rejected_drafts": rejected_drafts,
            "tool_trace": tool_trace,
            "review_summary": review_summary,
            "playbook_version": playbook_version,
        }
