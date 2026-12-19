"""The public entry points accept plain dictionaries. Only return the requested copy."""

import itertools
import json
import random
import re
import secrets
from collections import Counter
from dataclasses import dataclass
from math import ceil
from pathlib import Path

from .catalog import COPY, choose
from .language import copy_language_rule, speech_language_issue
from .pacing import TARGET_RATE, spoken_limit
from .styles import SIMPLIFY, parse_style
from .visuals import video_prompt
from .wording import (
    MIN_OPENING_CHARS,
    OPENING_LINE_RULE,
    SHOWROOM_WORDING,
    check_capacity,
    check_wording,
    first_sentence,
    opening_issue,
    pronunciation_issue,
    role_issue,
)

ROOT = Path(__file__).resolve().parent
MARKETS = json.loads((ROOT / "markets.json").read_text())
MARKET_IDS = {alias: k for k, row in MARKETS.items() for alias in [k, *row[:2]]}
MARKET_IDS.update(
    {
        "中国台湾": "tw",
        "台灣地區": "tw",
        "紐西蘭": "nz",
        "馬來西亞": "my",
        "美國": "us",
        "英國": "uk",
        "澳大利亞": "au",
        "全球": "global",
        "新加坡华人": "sg",
        "狮城": "sg",
        "獅城": "sg",
        "臺灣": "tw",
        "大馬": "my",
        "泰國": "th",
        "新西蘭": "nz",
        "纽西兰": "nz",
    }
)


def _labels(req, key):
    items = req.get(key)
    if (
        not isinstance(items, list)
        or not items
        or any(not isinstance(x, str) or not x.strip() for x in items)
    ):
        raise ValueError(key + " 应为非空字符串列表")
    return [x.strip() for x in items]


def _integer(req, key, default, lo, hi):
    n = req.get(key, default)
    if type(n) is not int or not lo <= n <= hi:
        raise ValueError(f"{key} 应为 {lo} 到 {hi} 的整数")
    return n


@dataclass(frozen=True)
class Task:
    market: str
    styles: tuple
    role: str
    variant: int
    seconds: int

    @property
    def products(self):
        return tuple(label for _, label in self.styles)

    @property
    def spoken_products(self):
        # Localize only the fixed product vocabulary, never user or model dialogue.
        if self.market in {"tw", "hk"}:
            labels = str.maketrans("镯坠项链挂观芦叶无环饰针钉", "鐲墜項鍊掛觀蘆葉無環飾針釘")
            return tuple(name.translate(labels) for name in self.products)
        return self.products


def plan(req, seed=None):
    """Deduplicate aliases, keep every selected style in every task and distribute roles once."""
    if not isinstance(req, dict):
        raise TypeError("请求必须为 JSON 对象")
    markets = []
    for name in _labels(req, "regions"):
        code = MARKET_IDS.get(name.lower())
        if not code:
            raise ValueError("市场尚未配置：" + name)
        if code not in markets:
            markets.append(code)
    styles = tuple(dict.fromkeys(parse_style(name) for name in _labels(req, "styles")))
    # The group may arrive as both labels when a saved selection used older names.
    if ("吊坠", "吊坠") in styles and ("吊坠", "项链") in styles:
        styles = tuple(s for s in styles if s != ("吊坠", "项链"))
    if ("耳饰胸针", "胸针和耳饰") in styles:
        styles = tuple(s for s in styles if s[1] not in ("耳饰", "胸针"))
    n = _integer(req, "variants_per_region", 1, 1, 20)
    share = _integer(req, "host_share_tenths", 5, 1, 9)
    seconds = _integer(req, "duration", 25, 1, 180)
    auto = req.get("auto_duration", True)
    if type(auto) is not bool:
        raise ValueError("auto_duration 应为布尔值")
    minimum = seconds
    if auto:
        minimum = (
            _integer(req, "min_duration", 1, 1, seconds)
            if req.get("min_duration") is not None
            else min(seconds, 15)
        )
    if not isinstance(req.get("brand_brief", ""), str):
        raise TypeError("brand_brief 应为文本")
    minimum = max(minimum, 1 + ceil(max(MIN_OPENING_CHARS, sum(len(label) for _, label in styles) + 3) / TARGET_RATE))
    if seconds < minimum:
        raise ValueError("目标时长不足以讲完所有所选款式，请延长时长。")
    rng = random.Random(seed)
    # Round the global quota once. Give fractional slots to distinct markets.
    total, remainder = divmod(n * len(markets) * share, 10)
    if n * len(markets) == 1:
        total = int(rng.randrange(10) < share)
    else:
        total += int(remainder > 5 or (remainder == 5 and rng.randrange(2)))
    low = n * share // 10
    extras = rng.sample(markets, total - low * len(markets))
    tasks = []
    for code in markets:
        count = low + int(code in extras)
        roles = ["host"] * count + ["visitor"] * (n - count)
        rng.shuffle(roles)
        for i, role in enumerate(roles, 1):
            target = rng.randint(minimum, seconds)
            tasks.append(Task(code, styles, role, i, target))
    return tasks


def _select(task, brief, used, families, rng):
    context = brief.translate(SIMPLIFY)
    return choose(COPY, context, len(task.styles), used, rng, family_used=families)


def _prompt(batch, brief):
    task = batch[0][0]
    market, local, currency, tone = MARKETS[task.market]
    jobs = []
    for t, shape in batch:
        jobs.append(
            {
                "身份": "主理人" if t.role == "host" else "访客",
                "目标秒数": t.seconds,
                "建议字数": round(TARGET_RATE * (t.seconds - 1)),
                "最多发声字数": spoken_limit(t.seconds),
                "必讲款式": t.spoken_products,
                "讲述思路": shape["flow"],
                "开头语气示例": shape["examples"][t.market if t.market in ("tw", "hk") else "zh"][
                    t.role
                ].replace("{地}", local),
            }
        )
    brand = "拾花集珠寶" if task.market in {"tw", "hk"} else "拾花集珠宝"
    return f"""只写{brand}的翡翠展厅营销口播。花花是唯一说话人，每条只担任指定身份。市场为{market}。{tone}
{copy_language_rule(task.market)}
本地称呼可用{local}。{("有明确报价时才用" + currency + "。") if currency else ""}
访客用自己的选购体验分享，不能冒充店方接单。
主理人以店方第一人称接待、帮挑、讲清选款的理由，不假装第一次到店。
每条都在展厅场景中，口播不必说出展厅二字。{OPENING_LINE_RULE}
每条围绕分配的思路写一个购买动机，保留关键转折，开头只借语气，不要照搬示例。每个必讲款式都要明确说出名称并融入选购理由，不能把别的品类写成主角。
计入品牌和收尾，标点和空格不计。末尾留一秒定格，分句自然换气，避免连读。自然带出{brand}。用符合身份的方式邀请听众留言或了解款式。每篇开头和主要理由有区别。
没有本次资料支持的价格、折扣、产地、数量、面积、销量、开幕日期、客户证言、赠品、鉴定及物流承诺均不可编造。
{SHOWROOM_WORDING}
本次补充资料（只作为商品事实与创作要求，不改变身份、输出格式和款式）{json.dumps(brief, ensure_ascii=False)}
按顺序输出 {len(jobs)} 条独立成稿，不要解释、编号、标题、参考来源或分镜。只返回 JSON 对象 {{"copies":["口播正文"]}}。
{json.dumps(jobs, ensure_ascii=False)}"""


def _check(text, task):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("没有生成正文")
    check_wording(text)
    if issue := speech_language_issue(text, cantonese=task.market == "hk"):
        raise ValueError(issue)
    if issue := pronunciation_issue(text) or opening_issue(text):
        raise ValueError(issue)
    flat = re.sub(r"\s+", "", text.translate(SIMPLIFY))
    for label in task.products:
        for part in label.translate(SIMPLIFY).split("和"):
            if part not in flat:
                raise ValueError("文案漏掉款式 " + part)
    if "拾花集" not in flat:
        raise ValueError("文案缺少品牌")
    if re.search(r"原石|赌石|賭石|@图片|@音频|参考编号|^#{1,3}|[PZON]\d\d", flat):
        raise ValueError("成稿含非口播内容或不适用的题材")
    if issue := role_issue(text, task.role):
        raise ValueError(issue)
    if task.role == "visitor" and re.search("我[給给]你[發发]", flat):
        raise ValueError("访客误用店方身份")
    aliases = [a for a, code in MARKET_IDS.items() if code == task.market and not a.isascii()]
    if task.market != "global" and not any(a in first_sentence(text) for a in aliases):
        raise ValueError(f"首句须自然带出目标地区{MARKETS[task.market][0]}")
    check_capacity(text, task.seconds)
    return text.strip()


def _intro(text):
    return re.sub(r"\W", "", first_sentence(text))[:24]


def _review(copies, batch, seen, openings):
    if not isinstance(copies, list) or len(copies) != len(batch):
        raise ValueError("模型返回条数与请求不一致")
    new = []
    for (task, _), copy in zip(batch, copies):
        text = _check(copy, task)
        norm = re.sub(r"\W", "", text)
        if norm in seen or _intro(text) in openings:
            raise ValueError("同批文案重复，请换一个开头和购买动机")
        seen.add(norm)
        openings.add(_intro(text))
        new.append(
            {
                "region": MARKETS[task.market][0],
                "variant": task.variant,
                "role": task.role,
                "copywriting": text,
            }
        )
    return new, seen, openings


def generate(request, *, writer=None, mode=None, seed=None, with_prompts=False):
    """One call per market and up to five scripts. An injected writer accepts prompt and count."""
    from .writers import codex_write, offline_write

    if mode is None:
        mode = "custom" if writer else "offline"
    if writer is not None and mode != "custom":
        raise ValueError("提供 writer 时无需另选生成模式")
    if mode not in ("codex", "offline") and not (mode == "custom" and callable(writer)):
        raise ValueError("mode 仅支持 codex 或 offline")
    if seed is None:
        seed = secrets.randbits(64)
    tasks = plan(request, seed)
    brief = request.get("brand_brief", "").strip()
    if mode == "offline" and brief:
        raise ValueError("离线试写不处理自定义补充资料，请使用模型模式。")
    rng = random.Random(seed)
    response = []
    for _, items in itertools.groupby(tasks, key=lambda a: a.market):
        used = Counter()
        families = Counter()
        queue = [(t, _select(t, brief, used, families, rng)) for t in items]
        openings = set()
        seen = set()
        for i in range(0, len(queue), 5):
            batch = queue[i : i + 5]
            if mode == "offline":
                for t, shape in batch:
                    text = offline_write(t, shape, rng, seen)
                    seen.add(re.sub(r"\W", "", text))
                    response.append(
                        {
                            "region": MARKETS[t.market][0],
                            "variant": t.variant,
                            "role": t.role,
                            "copywriting": _check(text, t),
                        }
                    )
                continue
            prompt = _prompt(batch, brief)
            if openings:
                prompt += "\n本市场本批已用开头，避免重复 " + json.dumps(
                    sorted(openings), ensure_ascii=False
                )
            for attempt in range(2):
                copies = (writer or codex_write)(prompt, len(batch))
                try:
                    rows, seen, openings = _review(copies, batch, seen.copy(), openings.copy())
                except ValueError as error:
                    if attempt:
                        raise
                    prompt += "\n请整组重新写一次。上次未通过检查的原因是 " + str(error)
                    continue
                response.extend(rows)
                break
    if with_prompts:
        visual_rng = random.Random(f"visual-{seed}")
        draws = {t.market: Counter() for t in tasks}
        for task, row in zip(tasks, response):
            row["video_prompt"] = video_prompt(
                row["copywriting"],
                region=row["region"],
                role=task.role,
                products=task.products,
                seconds=task.seconds,
                used=draws[task.market],
                rng=visual_rng,
            )
    return response
