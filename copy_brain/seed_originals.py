from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from copy_brain.config import CopyBrainConfig
from copy_brain.models import DurationBucket, ReferenceBundle, ViralPatternCard
from copy_brain.store import CopyBrainStore

_ENTRY_RE = re.compile(
    r"^###\s+(\d+)\.\s+(.+?)（([\d.]+)s）\s*$",
    re.MULTILINE,
)

_BRAND_STRIP_TERMS: tuple[str, ...] = (
    "锦蝉珠宝",
    "錦蟬珠寶",
    "老彭的",
    "老彭",
    "圆圆",
    "圓圓",
    "翠玉知音",
    "悦翠而行",
)

_MASTER_TO_FORMAT: dict[str, str] = {
    "线下展会/紧迫感邀约流": "线下探展口播邀约",
    "具象低价/套装锚点流": "价格锚点套装展示口播",
    "反问/悬念地标流": "悬念反问地标探店口播",
    "地域/人群精准筛人流": "地域人群精准筛人口播",
    "情绪价值悦己金句流": "情绪共鸣金句口播",
    "B2B+B2C 批零招商长文案": "批零招商深度口播",
}


def _duration_bucket(sec: float) -> DurationBucket:
    if sec <= 15.0:
        return "<=15s"
    if sec <= 30.0:
        return "16-30s"
    if sec <= 60.0:
        return "31-60s"
    return ">60s"


def _strip_brand_terms(text: str) -> str:
    out = text
    for term in _BRAND_STRIP_TERMS:
        out = out.replace(term, "品牌方")
    out = re.sub(r"品牌方(?:的)?品牌方", "品牌方", out)
    return out.strip()


def _abstract_hook_mechanism(master_type: str, hook: str) -> str:
    clean = _strip_brand_terms(hook)
    if "为什么" in clean or "到底有多" in clean or "知道这是哪里吗" in clean:
        return "地域反问/悬念设问制造认知缺口，前3秒强迫停留找答案"
    if any(k in clean for k in ("开车两小时", "三件大事", "新地标", "蜜雪冰城", "富人圈", "一觉醒来", "眼红", "羡慕")):
        return "反常识强标签/稀缺事件钩子（地标化或跨品类低价锚点）拉停本地刷屏用户"
    if any(k in clean for k in ("预算", "千元", "3000", "底价")):
        return "具象低门槛价格/预算锚点直击高意向人群，降低咨询心理门槛"
    if any(k in clean for k in ("台北", "新北", "35到65", "姐姐", "哥哥", "辛苦赚钱")):
        return "地域城市点名或精准人群/情绪痛点喊话，触发算法人群定向与自我代入"
    if any(k in clean for k in ("展会", "赶到了", "足不出台", "开幕")):
        return "限时线下展事/紧迫感现场播报，用时效窗口驱动即时响应"
    return f"地域精准呼唤 + {master_type} 前3秒悬念拉停"


def _abstract_trust_device(selling_points: str) -> str:
    devices: list[str] = []
    if any(k in selling_points for k in ("源头", "矿区", "直供", "直发", "工厂", "一手", "无中间商")):
        devices.append("源头一手直连去中间商（降价合理化）")
    if any(k in selling_points for k in ("证书", "鉴定", "A 货", "A货", "质保", "售后", "自然光")):
        devices.append("天然A货+自然光实拍/权威鉴定售后兜底（消除怕假顾虑）")
    if any(k in selling_points for k in ("千平", "五层", "上万", "三千", "10 万", "实体空间", "现场")):
        devices.append("超大现货规模/实景体量背书（建立实体实力感）")
    if any(k in selling_points for k in ("包邮", "包清关", "包税", "一件也", "定制", "1 对 1", "DIY")):
        devices.append("低门槛履约承诺（单件起售/跨境清关到门/一对一服务）")
    if any(k in selling_points for k in ("套装", "台币", "报价", "一半", "1/3", "一折", "便宜")):
        devices.append("具象价格对比锚点（降低决策门槛，但需规避违禁极限低价词）")
    return "；".join(devices) if devices else "源头现货直供与低门槛鉴赏体验背书"


def _abstract_cta(cta_line: str) -> str:
    clean = _strip_brand_terms(cta_line)
    if "无暗号" in clean:
        return "线下展会直接到访邀约（无评论暗号，线上留资转化率偏弱，建议补评论触发词）"
    reward = "图册/报价/地址/选品建议"
    if "地址" in clean or "位置" in clean:
        reward = "精准位置/展厅地址"
    elif "报价" in clean or "价目" in clean:
        reward = "款式报价单与目录"
    elif "图册" in clean or "资料" in clean:
        reward = "最新款式图册/展期资料"
    elif "小礼物" in clean:
        reward = "低成本免费小礼品福利"
    elif "渠道" in clean:
        reward = "源头拿货渠道信息"
    if "城市" in clean:
        return f"评论区留「所在城市」触发地理筛选并换取{reward}"
    if "点亮红心" in clean:
        return f"点赞+评论数字暗号双动作换取{reward}"
    return f"极简评论区单字/数字暗号（如扣1/扣数字/关键词）换取{reward}，最低阻力承接私域线索"


def parse_original_24_patterns(doc_path: str | Path) -> list[tuple[ReferenceBundle, ViralPatternCard]]:
    """
    Parse `docs/张圆圆老彭24条原版文案_去重校对版.md` into 24 deterministic,
    brand-stripped, verbatim-free `(ReferenceBundle, ViralPatternCard)` pairs.
    """
    path = Path(doc_path)
    text = path.read_text(encoding="utf-8")
    matches = list(_ENTRY_RE.finditer(text))
    results: list[tuple[ReferenceBundle, ViralPatternCard]] = []

    for idx, m in enumerate(matches):
        num = int(m.group(1))
        title_label = m.group(2).strip()
        duration_sec = float(m.group(3))
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = text[start:end]

        def _extract(field: str) -> str:
            fm = re.search(rf"\*\*{re.escape(field)}\*\*：(.+)", block)
            return fm.group(1).strip() if fm else ""

        master_type = _extract("母版类型") or "口播获客流"
        hook = _extract("黄金 3 秒钩子")
        selling = _extract("核心卖点")
        cta = _extract("结尾暗号（CTA）")

        seed_key = f"seed_orig24_v1:{num:02d}:{title_label}"
        file_hash = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()

        cohort_tag = "老彭" if num <= 12 else "张圆圆"
        content_format = _MASTER_TO_FORMAT.get(master_type, master_type)
        attention = _abstract_hook_mechanism(master_type, hook)
        trust = _abstract_trust_device(selling)
        inquiry = _abstract_cta(cta)

        principles = [
            f"内容形态：{content_format}（{duration_sec:.0f}秒档，对应母版：{master_type}）",
            f"抓停机制：{attention}",
            f"信任降阻：{trust}",
            f"线索钩子：{inquiry}",
        ]
        if any(k in selling for k in ("一折", "500都不用")):
            principles.append("风控修正：原版含极限低价表述，迁移时须改为具象合理区间报价以防审核限流")

        bundle = ReferenceBundle(
            bundle_id=f"local:seed_orig24/{cohort_tag}_{num:02d}:{file_hash[:12]}",
            file_hash=file_hash,
            source_type="local",
            source_uri=f"{path}#entry-{num:02d}",
            video_path=None,
            comment_screenshots=[],
            region_hint="台湾",
            duration_sec=duration_sec,
        )
        card = ViralPatternCard(
            pattern_id=f"pat_orig24_{num:02d}",
            file_hash=file_hash,
            region_hint="台湾",
            content_format=content_format,
            duration_bucket=_duration_bucket(duration_sec),
            attention_mechanism=attention,
            narrative_tactic=f"{master_type}（前端获客向，非深度科普）",
            trust_threshold_device=trust,
            inquiry_trigger=inquiry,
            has_comment_section=False,
            comment_proof_grade="NONE",
            unique_inquirer_count=0,
            comment_to_like_ratio=0.0,
            comment_geo_signals=["台湾"],
            comment_voc_questions=[],
            comment_cta_compliance="",
            abstract_principles=principles,
        )
        results.append((bundle, card))

    return results


async def seed_original_24_to_store(
    store: CopyBrainStore,
    doc_path: str | Path = "docs/张圆圆老彭24条原版文案_去重校对版.md",
) -> dict[str, Any]:
    """Idempotently seed all 24 original Lao Peng + Zhang Yuanyuan abstract pattern cards."""
    pairs = parse_original_24_patterns(doc_path)
    inserted = 0
    skipped = 0
    for bundle, card in pairs:
        existing = await store.get_viral_pattern_by_hash(bundle.file_hash)
        if existing is not None:
            skipped += 1
            continue
        await store.upsert_reference_video(bundle, "DONE")
        await store.save_viral_pattern(card)
        inserted += 1
    return {
        "total_parsed": len(pairs),
        "inserted": inserted,
        "skipped_existing": skipped,
    }


async def seed_default_originals(
    config: CopyBrainConfig | None = None,
    doc_path: str | Path = "docs/张圆圆老彭24条原版文案_去重校对版.md",
) -> dict[str, Any]:
    cfg = config or CopyBrainConfig()
    cfg.ensure_dirs()
    store = CopyBrainStore(cfg)
    await store.init()
    return await seed_original_24_to_store(store, doc_path=doc_path)
