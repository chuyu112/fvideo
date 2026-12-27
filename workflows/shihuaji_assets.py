# ruff: noqa: E501
"""Domain assets, 11-market presets, 24 master templates, LLM routing catalog & 2.1 SOP gates for shihuaji workflow."""

from __future__ import annotations

import fcntl
import hashlib
import itertools
import json
import os
import random
import re
import unicodedata
from collections import Counter, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from showroom_copy.language import LEGACY_MANDARIN_VOICE, MANDARIN_VOICE, copy_language_rule, speech_language_issue
from showroom_copy.pacing import TARGET_RATE, minimum_seconds, spoken_limit, spoken_range
from showroom_copy.wording import (
    BANGLE_FORM,
    BANGLE_SEPARATION,
    BANGLE_TRAY,
    BANGLE_WRISTS,
    CATALOG_SPREAD,
    HUAHUA_INTERACTION,
    OPENING_LINE_RULE,
    PRIVATE_SHOW_GUIDE,
    SHOWROOM_VALUE_GUIDE,
    SHOWROOM_WORDING,
    SPEECH_SCRIPT,
    STOREFRONT_SPACE,
    STORYBOARD_GUIDELINES,
    WATCH_GESTURE,
    bangle_demo_for,
    bangle_wrist,
    draft_wording_issue,
    first_sentence,
    opening_issue,
    pronunciation_issue,
    private_show_issues,
    role_issue,
    simplified_speech,
    taiwan_voice_issue,
)
from workflows import free_copy, storyboard_format
from workflows.pronunciation import (
    GUIDE_LINE,
    SHOT_CUE_LINE_RE,
    PronunciationMode,
    apply_inline_reading_guide,
    is_cantonese_region_or_prompt,
    reading_guide,
    strip_reading_guides,
)
from workflows.product_showcase_library import (
    extract_copy_categories,
    format_showcase_shots_for_prompt,
    select_showcase_shots,
)
from workflows.social_post import SOCIAL_BRIEF
from workflows.wardrobe_quality import load_ratings, rating_for_path, recommendation_weight

SHIHUAJI_SHOWROOM_AREA = "近千平米"
TAIWAN_COPY_RULE = "台湾版面向全台湾，口播自然亲切，不刻意拗方言，自然轮换留言口令免费发最新画册。"
# Local-unit labels only. Do not hardcode a ping or square-foot figure; speakers convert 近千平米.
SHOWROOM_AREA_BY_UNIT = {
    "坪": "",
    "平方呎": "",
    "平方尺": "近千平米",
    "方尺": "近千平米",
    "平方英尺": "近千平米",
    "平方米": "近千平米",
}
SHIHUAJI_BRAND_ORIGIN = (
    "货源说「缅甸源头翡翠」或直接说「源头翡翠」、产地直营。"
    "原版原句：「全是缅甸源头，天然真翡翠」「全是产地直营批发价」「就是拾花集珠宝，产地源头，直营拿货仓」「源头工坊直出」。"
    "非访客直接推荐时，可自然加上公司实体实力背书：「缅甸翡翠源头直营，公司在广东四会专业做翡翠二十年」（口播用中文「二十年」）。"
    "翡翠只讲强信任：用肯定句，不要质疑，不要反问，不要猜测，口播不要写问号。"
)
SHIHUAJI_SHOWROOM_RULES = (
    "（1）展厅系列按指定视角讲述，访客分享选购体验，主理人介绍翡翠与选款服务。"
    "不用每条都说出展厅二字，不用交代购买渠道。"
    f"（2）展厅面积只有一个事实：展厅{SHIHUAJI_SHOWROOM_AREA}。"
    "不要再写三千平米、九百坪、三万二千呎、三万两千平方尺，也不要写别的面积数字。"
    "台湾口播不要写死坪数；确需提面积时，把近千平米换算成坪来说。"
    "香港、新加坡用近千平米，或把近千平米换算成当地面积单位，禁止再写三万二千呎或三万两千平方尺。"
    "（3）即使确需提面积，也不要每条都报（同批最多一条点到为止），"
    "并且【严禁前置超长定语腔】：绝对禁止说「面积超过XXXX的展厅/拾花集」「专程去超过XXXX的展厅」这种假话！"
    "确需提面积必须拆成自然短句先说地方再说规模，例如：「表姐带我去拾花集珠宝，展厅近千平米」。"
    "台湾把这一事实换算成坪，不要写死坪数。"
)

# =============================================================================
# 1. 11-Market Localization Matrix (拾花集 2.1 SOP Chapter 6.3)
# =============================================================================


@dataclass(frozen=True)
class RegionProfile:
    id: str
    name: str
    flag: str
    script_type: str  # 仅用于对白和旁白，标题与非台词说明使用简体中文
    currency: str
    tone_guide: str
    local_cues: str
    default_selected: bool = False
    landmarks: str = ""
    area_unit: str = "平米"
    cities: str = ""
    pain_points_and_angle: str = ""
    cta_style: str = "底下留言"
    region_markers: tuple[str, ...] = ()
    is_overseas_direct_ship: bool = True
    showroom_location: str = ""
    showroom_area_text: str = ""
    showroom_scale_note: str = ""
    dialogue_language: str = ""
    hairstyle_guide: str = ""
    wardrobe_guide: str = ""
    street_and_scenes: str = ""

    @property
    def showroom_area(self) -> str:
        return self.showroom_area_text

    def localization_block(self, *, include_wardrobe: bool = True) -> str:
        """Render the region-driven 6-pillar localization contract (copy -> prompt -> video)."""
        wardrobe = (
            f"- 地区气候与服饰穿搭：{self.wardrobe_guide or '贴合当地气候季节与高端珠宝客群审美的轻奢、低调贵气、务实稳重穿搭（轻薄高档面料、剪裁挺括，严禁宽松棉麻睡衣感与拖鞋；绑定@图片1主讲人时遵循原貌，同框客人/顾问须严格贴合本规范）'}\n"
            if include_wardrobe else ""
        )
        return (
            f"- 对白与旁白语言：{self.dialogue_language or self.tone_guide}\n"
            f"- 地区人物发型审美：{self.hairstyle_guide or '自然清爽、贴合当地日常审美的发型（绑定@图片1主讲人时严格保持参考图原貌，此规范作用于同框客人/路人/氛围群像）'}\n"
            f"{wardrobe}"
            f"- 城市标志性地标：{self.landmarks or self.name}\n"
            f"- 微观街景与高频生活场景：{self.street_and_scenes or self.local_cues}"
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["region_markers"] = list(self.region_markers)
        data["showroom_area"] = self.showroom_area
        return data


PRESET_REGIONS: list[RegionProfile] = [
    RegionProfile(
        id="tw",
        name="台湾",
        flag="🏮",
        script_type="繁體中文",
        currency="新台币（口播自然说「几千块 / 几万块台币」）",
        tone_guide=(
            "正常通用大白话（口播用繁體中文，不刻意说方言或装台湾腔，说话爽快直接有带货冲击力）。"
            "用肯定句把信任说死，不要质疑、不要反问、不要写问号，绝不把翡翠混称为玉。"
        ),
        local_cues="台北/新北/桃园/台中/台南/高雄生活圈。台湾有实体门市与展厅，缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年，嫌百货专柜差价高。",
        default_selected=False,
        landmarks="台北101晴空或璀璨夜景、信义区豪华商业大道与精品商圈天际线（周边招牌自然虚化无乱码）",
        area_unit="坪",
        cities="台北、新北、桃园、台中、台南、高雄、基隆",
        pain_points_and_angle=(
            "货源按原版说：全是缅甸源头、天然真翡翠，产地直营批发价，公司在广东四会专业做翡翠二十年。"
            "嫌百货专柜中间差价高。【素材池·每条只需挑 1 个核心爽点讲透】："
            "同样预算能挑到更透的翡翠 / 缅甸源头直营、广东四会二十年、自然光实拍 / 几千块台币就能入手天然翡翠。"
            "不要把原版改成「有没有处理过，光看水头哪看得出来」。"
        ),
        cta_style="底下留言「畫冊」，我發給你。",
        region_markers=(
            "台湾", "台灣", "臺灣", "台北", "臺北", "新北", "桃园", "桃園", "台中", "臺中",
            "台南", "臺南", "高雄", "基隆", "台币", "台幣", "宝岛", "寶島",
        ),
        is_overseas_direct_ship=False,
        showroom_location="台湾",
        showroom_scale_note="展厅近千平米。台湾口播不要写死坪数；确需提面积时把近千平米换算成坪来说。",
        dialogue_language="正常通用普通话自然口播（不刻意装台湾腔或方言，100% 保留花花本人清晰普通话原声），对白和旁白（含口播、画外音）直接用繁體中文，标题和非台词说明用简体中文",
        hairstyle_guide="温婉精致自然微卷长发、俐落低盘发或质感锁骨发，偏日台系柔和光泽层次与自然黑棕发色，端庄讲究不邋遢",
        wardrobe_guide="台系亚热带轻奢、低调贵气、务实稳重的高端珠宝客群穿搭（轻薄高档面料为主）：剪裁俐落的重磅桑蚕丝衬衫配高腰垂感西装裤、收腰醋酸/真丝连衣裙、细腻冰丝/精纺薄针织开衫、精致小香风薄款外套或真丝提花轻新中式，搭配精致耳饰、小号皮质手袋与低跟鞋/乐福鞋（男士为高支棉商务衬衫或精纺针织 POLO 衫配西裤）；严禁宽松皱感棉麻/亚麻家居服、睡衣感套装与平底拖鞋，杜绝厚重冬装",
        street_and_scenes="台北信义区 101 豪华商业大道、敦南/仁爱顶级精品商圈、现代高端百货与甲级商厦大堂、开阔大气的豪华旗舰展厅与私享珠宝会所（严禁老旧小巷与窄骑楼）",
    ),
    RegionProfile(
        id="sg",
        name="新加坡",
        flag="🇸🇬",
        script_type="简体中文",
        currency="新币（口播自然用「几百新币 / 五百新币起 / 几千新币」）",
        tone_guide=(
            "正常通用大白话（不要刻意说方言，说话爽快直接有带货冲击力，可自然带新币、乌节路、狮城、逛Mall等大家都懂的当地说法）。"
        ),
        local_cues="乌节路/武吉知马/实龙岗/裕廊/淡滨尼/榜鹅华人圈，嫌乌节路商场铺租贵、看重天然真货；可自然写新加坡线下看货体验或源头直发包邮到家。展厅面积只有一个事实：展厅近千平米，或把近千平米换算成平方尺，不要再写三万两千平方尺。不编造请假跨岛等刻意剧情。",
        default_selected=False,
        landmarks="滨海湾金沙天际线、鱼尾狮晴空或夜景、乌节路繁华绿荫街景（周边店招自然虚化无乱码）",
        area_unit="平方尺",
        cities="新加坡、狮城、乌节路、武吉知马、实龙岗、裕廊、淡滨尼、榜鹅",
        pain_points_and_angle=(
            "新加坡店租人工贵导致乌节路专柜价格翻倍、怕买假货；"
            "主打缅甸翡翠源头直营、自然光看实物、配鉴定证书，线下到店体验或直接包邮寄到家皆可。展厅面积只有一个事实：展厅近千平米。"
        ),
        cta_style="底下留言「六六六 / 八八八 / 加一 / 画册 / 品类词」，发你最新翡翠画册和报价（不用刻意留言要地址）",
        region_markers=(
            "新加坡", "狮城", "獅城", "乌节路", "烏節路", "滨海湾", "濱海灣",
            "武吉知马", "实龙岗", "裕廊", "淡滨尼", "榜鹅", "新币",
        ),
        is_overseas_direct_ship=True,
        showroom_location="新加坡",
        showroom_scale_note="展厅近千平米。新加坡口播用近千平米，或把近千平米换算成平方尺，禁止再写三万两千平方尺或三千平米。非访客品牌直推时走缅甸翡翠源头直营、自然光实拍包邮到家。",
        dialogue_language="自然真诚、干脆实在的中文口播与旁白（大陆专业翡翠团队面向新加坡客户交流，可自然带入新币/PM等当地习惯，无需硬装新加坡人，说话让人舒服），配中英双语或简体中文字幕",
        hairstyle_guide="适配全年热带气候的精致利落低盘发、光泽感微卷锁骨发或干练中短发，妆容清透精致显贵气",
        wardrobe_guide="新加坡热带轻奢、低调贵气、务实稳重的高端珠宝客群穿搭（轻薄高档面料为主）：剪裁利落的重磅桑蚕丝短袖/无袖衬衫配高腰垂感醋酸西装裤、收腰重磅真丝或醋酸A字连衣裙、精致薄款小香风短袖/无袖套装、高端香云纱/真丝提花轻新中式，搭配精致耳饰、小号皮质手袋与低跟凉鞋/乐福鞋（男士穿挺括高支商务短袖衬衫或精纺针织POLO衫配西裤皮鞋）；严禁宽松皱感棉麻/亚麻家居服、睡衣感套装与平底凉拖，严禁大衣、厚毛衣、围巾等秋冬装",
        street_and_scenes="新加坡滨海湾金沙与鱼尾狮晴空、乌节路 ION 豪华奢侈品商业大道、现代高端冷气商场中庭、阔气优雅的豪华商业区旗舰展厅与私享会所（严禁老旧店屋小巷）",
    ),
    RegionProfile(
        id="hk",
        name="香港",
        flag="🇭🇰",
        script_type="繁體中文",
        currency="港币（口播用「几千港币起 / 源头直营价」）",
        tone_guide=(
            "地道香港粤语（口播用繁體中文），像香港本地姐妹自然倾偈，口气真诚爽快（严禁混称玉/玉石）。"
        ),
        local_cues="港岛/九龙/新界/中环/尖沙咀/铜锣湾/沙田，商场金行铺租天价搞到差价翻倍，与缅甸源头一关之隔。",
        default_selected=False,
        landmarks="维多利亚港天际线、中环或尖沙咀现代街景、双层红的士与叮叮车远景（招牌自然虚化无乱码）",
        area_unit="平方呎",
        cities="香港、港岛、九龙、新界、中环、尖沙咀、铜锣湾、沙田",
        pain_points_and_angle=(
            "香港铺租天价搞到金行珠宝行价高；主打「同缅甸源头一关之隔，拾花集珠宝源头供货送到香港屋企，"
            "平过香港珠宝行一半以上、自然光实拍、跟权威证书」。"
        ),
        cta_style="下面留言「畫冊 / 加一 / 翡翠」，我發畀你最新翡翠畫冊（不用刻意留言要地址）",
        region_markers=(
            "香港", "港岛", "港島", "九龙", "九龍", "新界", "中环", "中環",
            "尖沙咀", "铜锣湾", "銅鑼灣", "沙田", "维港", "維港", "港币", "港幣", "港紙", "港纸",
        ),
        is_overseas_direct_ship=True,
        showroom_location="香港",
        showroom_scale_note="展厅近千平米。香港口播用近千平米，或把近千平米换算成平方呎，禁止再写三万二千呎。",
        dialogue_language="地道香港粤语（广东话）自然口播（跨语种复刻花花本人清亮音色讲粤语），对白和旁白（含口播、画外音）直接用繁體中文，标题和非台词说明用简体中文",
        hairstyle_guide="贵气精致港风名媛发型：饱满光泽波浪大卷发、优雅高定低盘发或俐落立体锁骨发，妆容精致明艳有高级气场",
        wardrobe_guide="香港富婆/名媛贵妇奢华穿搭（高定质感面料为主）：精致粗花呢小香风套装、重磅真丝/缎面优雅洋装、剪裁挺括的高定浅色/香槟色西装外套或羊绒披肩、华雅重磅真丝/宋锦盘扣新中式，搭配精致钻石/珍珠耳环、顶级质感小号皮质手袋与尖头高跟鞋/精致低跟鞋（男士为高定西装或挺括高支商务衬衫）；严禁休闲居家感、宽松皱感棉麻或平底拖鞋",
        street_and_scenes="维多利亚港璀璨天际线、中环置地广场与尖沙咀海港城一线豪华商业大道、顶级奢侈品商圈摩天楼、气派奢华的香港商业区旗舰珠宝展厅与高层私享会所（严禁老旧窄巷与社区小街铺）",
    ),
    RegionProfile(
        id="my",
        name="马来西亚",
        flag="🇲🇾",
        script_type="简体中文",
        currency="马币/令吉（口播用「几百马币起」）",
        tone_guide="我们是大陆专业做翡翠二十年的珠宝团队，面向马来西亚华人亲切实在地分享缅甸源头翡翠，可带少量当地称呼与马币习惯，不夸张不硬装本地人，说话让人舒服（严禁混称玉/玉石）。",
        local_cues="吉隆坡/槟城/新山/怡保/马六甲/沙巴华人圈，极爱戴翡翠与贺寿送礼，但本地高水头少且贵。",
        default_selected=False,
        landmarks="吉隆坡双峰塔（KLCC）晴空或夜景、武吉免登柏威年豪华商业大道",
        area_unit="方尺",
        cities="马来西亚、大马、吉隆坡、槟城、新山、怡保、马六甲、沙巴",
        pain_points_and_angle=(
            "大马本地高冰好料稀缺且贵；主打「缅甸源头一手供货，"
            "几百马币起就能挑高冰飘花手镯、光滑平安扣、观音佛公，自然光实拍、带权威证书、全马包邮包清关送上门」。"
        ),
        cta_style="底下留言「六六六 / 加一」或私信我，发最新款式画册和报价目录",
        region_markers=(
            "马来西亚", "馬來西亞", "大马", "大馬", "吉隆坡", "槟城", "檳城",
            "新山", "怡保", "马六甲", "沙巴", "马币", "令吉",
        ),
        is_overseas_direct_ship=True,
        dialogue_language="自然马来西亚华语（亲切热情南洋语感），简体中文配中英双语字幕",
        hairstyle_guide="热带端庄光泽感中长发、精致低盘发或利落优雅短发，讲究打理质感",
        wardrobe_guide="马来西亚热带轻奢、低调贵气、务实稳重的高端珠宝客群穿搭（轻薄高档面料为主）：剪裁得体的重磅桑蚕丝短袖衬衫配高腰西装裤、收腰真丝/醋酸优雅连衣裙、精致薄款小香风套装或香云纱/重磅真丝轻新中式短袖，搭配精致耳饰、小号皮质手袋与低跟鞋/乐福鞋（男士穿挺括高支商务衬衫或精纺针织POLO衫）；严禁宽松皱感棉麻/亚麻家居服、睡衣感穿搭、平底拖鞋及大衣、厚毛衣等秋冬装",
        street_and_scenes="吉隆坡双峰塔（KLCC）核心商务区、武吉免登豪华商业大道、高端购物中心中庭与气派奢华的旗舰展厅/私享会所（严禁老旧小巷与窄骑楼）",
    ),
    RegionProfile(
        id="vn",
        name="越南",
        flag="🇻🇳",
        script_type="简体中文",
        currency="不念几千万越南盾（防绕口），用「不到当地商场一半 / 百来美金起」",
        tone_guide="面向在越华人的干脆真诚口吻，直击假货痛点、强调天然真翡翠与权威鉴定。",
        local_cues="胡志明市（西贡）/河内/海防/岘港/平阳华人圈，极爱戴翡翠手镯但当地酸洗注胶染色假货泛滥。",
        default_selected=False,
        landmarks="胡志明市第一郡金融塔都市街景、河内法式林荫大道与现代天际线",
        area_unit="平方米",
        cities="越南、胡志明市、西贡、河内、海防、岘港、平阳",
        pain_points_and_angle=(
            "越南当地酸洗注胶染色假货很多。拾花集是缅甸源头的天然真翡翠，直营，自然光实拍，件件带权威证书，不到当地商场一半价，包邮包清关送到越南家里。"
            "用肯定句讲，不要反问，不要质疑，不要猜测。"
        ),
        cta_style="底下留言「六六六 / 翡翠」，发最新款式画册和详细报价",
        region_markers=("越南", "胡志明", "西贡", "西貢", "河内", "河內", "海防", "岘港", "峴港", "平阳"),
        is_overseas_direct_ship=True,
        dialogue_language="在越华人干脆真诚自然华语，简体中文配中英或中越双语字幕",
        hairstyle_guide="热带精致光泽长发、利落低盘发或优雅微卷锁骨发",
        wardrobe_guide="东南亚热带轻奢优雅穿搭（轻薄高档面料为主）：剪裁修身的重磅真丝短袖/无袖上衣配高腰西装裤、收腰真丝/醋酸长裙或精致真丝提花改良奥黛风轻新中式，搭配精致耳饰与皮质手袋（严禁宽松皱感棉麻睡衣感穿搭、平底拖鞋及厚冬装）",
        street_and_scenes="胡志明市第一郡法式林荫大道、摩托流与现代金融塔远景、法式咖啡馆与雅致展厅",
    ),
    RegionProfile(
        id="th",
        name="泰国",
        flag="🇹🇭",
        script_type="简体中文",
        currency="泰铢（口播用「几千泰铢起 / 缅甸源头直营一手价」）",
        tone_guide="面向在泰华人的温和真诚口吻，重翡翠护身、观音笑佛吉祥寓意与源头安心品质（严禁混称玉/玉石）。",
        local_cues="曼谷/清迈/芭提雅/普吉/合艾华人圈，当地盛产彩宝但优质天然翡翠稀缺偏贵，看重佛公观音寓意。",
        default_selected=False,
        landmarks="曼谷暹罗商圈与湄南河璀璨夜景、现代都会天际线（近景招牌自然虚化）",
        area_unit="平方米",
        cities="泰国、曼谷、清迈、芭提雅、普吉、合艾",
        pain_points_and_angle=(
            f"主打来自缅甸源头的拾花集珠宝在曼谷开设了{SHIHUAJI_SHOWROOM_AREA}的展厅，可到店试戴和挑选天然翡翠。"
            "按本条主题挑选净瓶观音、大肚笑佛或冰透飘花手镯等品类。"
        ),
        cta_style="底下留言「六六六 / 翡翠」，免费发最新款式画册和报价目录",
        region_markers=("泰国", "泰國", "曼谷", "清迈", "清邁", "芭提雅", "普吉", "合艾", "泰铢"),
        is_overseas_direct_ship=False,
        showroom_location="泰国曼谷",
        showroom_area_text="近千平米",
        showroom_scale_note="展厅近千平米。提面积必须拆短句，绝不放门店前缀",
        dialogue_language="在泰华人温和真诚自然华语，简体中文配中英双语字幕",
        hairstyle_guide="热带温润光泽长发、优雅盘发或柔和斜刘海齐肩发",
        wardrobe_guide="曼谷热带轻奢低调贵气穿搭（轻薄高档面料为主）：剪裁利落的重磅真丝短袖/无袖收腰裙装、米白/香槟色醋酸轻奢套装或真丝薄缎新中式短袖，配精致耳饰与皮质手袋（严禁宽松棉麻家居服、平底拖鞋及大衣毛衣）",
        street_and_scenes="曼谷暹罗高端商场与轻轨街景、湄南河夜景、热带棕榈商业区、高端酒店大堂与曼谷近千平米拱顶展厅",
    ),
    RegionProfile(
        id="ca",
        name="加拿大",
        flag="🇨🇦",
        script_type="简体中文",
        currency="加币（口播用「几百加币起 / 源头直营价」）",
        tone_guide="正常通用大白话（温暖坦率有带货冲击力，自然贴合加拿大华人语境）。",
        local_cues="加拿大华人圈，本地好翡翠极少且翻倍贵、怕买假被税难退换。",
        default_selected=False,
        landmarks="温哥华雪山海景、多伦多 CN Tower 天际线、北美秋日枫叶林荫街景",
        area_unit="平方英尺",
        cities="加拿大、温哥华、列治文、本拿比、多伦多、万锦、卡加利、蒙特利尔",
        pain_points_and_angle=(
            "加拿大本地好翡翠极少且贵、最怕买假被税；主打「缅甸源头供货、加拿大直发专线，"
            "自然光实拍看货、件件权威证书、全加拿大包邮包清关送到家门口」。"
        ),
        cta_style="底下留言「加一 / 六六六」或留城市名，发最新款式画册与报价目录",
        region_markers=(
            "加拿大", "温哥华", "溫哥華", "列治文", "本拿比", "多伦多", "多倫多",
            "万锦", "萬錦", "卡加利", "蒙特利尔", "北美", "加币",
        ),
        is_overseas_direct_ship=True,
        showroom_scale_note="若提及展厅面积，只有一个事实：展厅近千平米。默认直接走缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年、自然光实拍包邮到家",
        dialogue_language="北美华人轻松坦率自然华语，简体中文配中英双语字幕",
        hairstyle_guide="北美都市松弛自然长发、蓬松柔和微卷或随性低盘发",
        wardrobe_guide="北美四季都市质感穿搭：剪裁利落的浅驼/燕麦色羊绒大衣、质感针织衫、极简丝巾或低调轻奢日常装",
        street_and_scenes="温哥华雪山海滨步道、列治文华人商圈、多伦多 CN Tower 与秋日枫叶林荫街、北美独栋住宅客厅与源头展厅",
    ),
    RegionProfile(
        id="au",
        name="澳大利亚",
        flag="🇦🇺",
        script_type="简体中文",
        currency="澳币（口播用「几百澳币起 / 源头直营价」）",
        tone_guide="澳洲华人轻松阳光口吻，随和真实、节奏明快，戳中不用等回国才能买好翡翠的痛点。",
        local_cues="悉尼/墨尔本/布里斯班/珀斯/阿德莱德/堪培拉，南半球难买到正宗高冰翡翠、等回国带太麻烦。",
        default_selected=False,
        landmarks="悉尼歌剧院与海港大桥晴空航拍、墨尔本现代林荫街景与电车远景",
        area_unit="平方米",
        cities="澳大利亚、澳洲、悉尼、墨尔本、布里斯班、珀斯、阿德莱德、堪培拉",
        pain_points_and_angle=(
            "南半球极难买到正宗好翡翠、不用再等回国带；主打「不用等回国才能挑翡翠！"
            "缅甸源头供货，几百澳币起挑高冰飘花好料，自然光实拍带权威证书，全澳包邮包清关直达悉尼墨尔本」。"
        ),
        cta_style="底下留言「六六六 / 加一」，免费领最新款式画册和报价目录",
        region_markers=(
            "澳大利亚", "澳大利亞", "澳洲", "悉尼", "墨尔本", "墨爾本",
            "布里斯班", "珀斯", "阿德莱德", "堪培拉", "澳币",
        ),
        is_overseas_direct_ship=True,
        showroom_scale_note="若提及展厅面积，只有一个事实：展厅近千平米。默认直接走缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年、自然光实拍包邮到家",
        dialogue_language="澳洲华人阳光随和自然华语，简体中文配中英双语字幕",
        hairstyle_guide="阳光松弛自然披肩发、清爽微卷或随意低马尾",
        wardrobe_guide="澳洲明朗轻奢优雅穿搭（高档挺括面料为主）：重磅真丝衬衫、精纺细针织、剪裁利落的浅色轻薄西装外套或收腰都会连衣裙，配皮质手袋与乐福鞋/低跟鞋（严禁宽松皱感棉麻睡衣感与拖鞋）",
        street_and_scenes="悉尼海港大桥与晴空海滨、墨尔本现代电车与咖啡街区、阳光花园洋房与源头展厅",
    ),
    RegionProfile(
        id="us",
        name="美国",
        flag="🇺🇸",
        script_type="简体中文",
        currency="美元/美金（口播用「几百美金起 / 不到当地珠宝店三分之一价」）",
        tone_guide="北美华人直接爽快种草口吻，前 3 秒高张力信息差抓人、消除买假与关税顾虑。",
        local_cues="纽约/洛杉矶/旧金山/湾区/西雅图/休斯顿/波士顿，商场少好翡翠、华埠老店款老价高。",
        default_selected=False,
        landmarks="纽约曼哈顿璀璨天际线、洛杉矶棕榈树林荫大道、旧金山金门大桥晴空",
        area_unit="平方英尺",
        cities="美国、北美、纽约、洛杉矶、旧金山、湾区、西雅图、休斯顿、波士顿",
        pain_points_and_angle=(
            "美国商场少好翡翠、唐人街老店款式老且价高；主打「在美国买天然翡翠不用再飞回国！"
            "缅甸源头供货，自然光视频选货，不到当地珠宝店三分之一价，带权威证书、全美包邮包清关直送家门」。"
        ),
        cta_style="底下留言「加一 / 六六六」或留城市，免费发最新款式画册与报价目录",
        region_markers=(
            "美国", "美國", "北美", "纽约", "紐約", "洛杉矶", "洛杉磯",
            "旧金山", "舊金山", "湾区", "灣區", "西雅图", "休斯顿", "波士顿", "美金", "美元",
        ),
        is_overseas_direct_ship=True,
        dialogue_language="北美华人直爽干脆自然华语，简体中文配中英双语字幕",
        hairstyle_guide="大气自信现代都市长卷发、利落偏分中长发或干练低马尾",
        wardrobe_guide="美式现代老钱/轻奢都市穿搭：纯色羊绒针织、利落风衣/西装外套、真丝衬衫配简洁首饰",
        street_and_scenes="纽约曼哈顿都市街景、加州洛杉矶棕榈大道、旧金山湾区海景商业街、高端家居岛台与源头展厅",
    ),
    RegionProfile(
        id="uk",
        name="英国",
        flag="🇬🇧",
        script_type="简体中文",
        currency="英镑（口播用「几百英镑起 / 不到专柜三分之一价」）",
        tone_guide="在英华人优雅从容分享口吻，注重种水格调与细节透明，克制有说服力。",
        local_cues="伦敦/曼城/伯明翰/爱丁堡/剑桥华人圈，欧洲当地优质翡翠极稀缺，看重权威证书与包清关安心体验。",
        default_selected=False,
        landmarks="伦敦泰晤士河与塔桥晴空、现代英伦林荫街景（周边招牌自然虚化）",
        area_unit="平方英尺",
        cities="英国、伦敦、曼城、伯明翰、爱丁堡、剑桥",
        pain_points_and_angle=(
            "英国几乎找不到正宗高冰翡翠、怕被税；主打「在英国爱翡翠的姐妹不用再等回国！"
            "缅甸源头供货，自然光实拍现挑，不到当地专柜三分之一价，带权威证书、全英包邮包清关送到家」。"
        ),
        cta_style="底下留言「六六六 / 加一」，发最新款式画册与报价目录",
        region_markers=("英国", "英國", "伦敦", "倫敦", "曼城", "伯明翰", "爱丁堡", "剑桥", "英镑"),
        is_overseas_direct_ship=True,
        dialogue_language="在英华人从容优雅自然华语，简体中文配中英双语字幕",
        hairstyle_guide="英伦知性复古低盘发、优雅柔和波浪或精致锁骨发",
        wardrobe_guide="经典英伦质感穿搭：卡其/深米色风衣、羊绒开衫、真丝立领衬衫或低调格纹呢外套",
        street_and_scenes="伦敦泰晤士河与塔桥晴空、石砌建筑英伦林荫街、复古咖啡厅与高端源头展厅",
    ),
    RegionProfile(
        id="jp",
        name="日本",
        flag="🇯🇵",
        script_type="简体中文",
        currency="日元（口播用「几万日元起 / 不到银座专柜三分之一价」）",
        tone_guide="在日华人精致克制、细腻真诚的分享口吻，重材质细节、匠心工艺与自然光真实感，绝不浮夸叫卖。",
        local_cues="东京/大阪/横滨/京都/名古屋/福冈/神户华人圈，银座百货珠宝溢价极高且天然A货翡翠款式少，看重权威证书与靠谱直邮。",
        default_selected=False,
        landmarks="东京晴空塔与都市晴空航拍、银座或表参道干净林荫街景、大阪现代天际线（周边招牌自然虚化无乱码）",
        area_unit="平方米",
        cities="日本、东京、大阪、横滨、京都、名古屋、福冈、神户",
        pain_points_and_angle=(
            "日本百货专柜翡翠稀少且价格极高、代购水深怕买假；主打「在日本想买正宗天然翡翠不用再等回国！"
            "缅甸源头供货，自然光实拍现挑，不到东京专柜三分之一价，带权威证书、全日包邮包清关直达东京大阪」。"
        ),
        cta_style="底下留言「加一 / 六六六」或留城市，免费发最新款式画册和报价目录",
        region_markers=(
            "日本", "东京", "東京", "大阪", "横滨", "橫濱", "京都",
            "名古屋", "福冈", "福岡", "神户", "神戶", "银座", "銀座", "日元",
        ),
        is_overseas_direct_ship=True,
        dialogue_language="面向在日华人，全程中文普通话（国语），台词用简体中文，语气细腻自然。",
        hairstyle_guide="日系轻盈空气感低盘发、温柔层次锁骨发或整洁自然齐肩直发",
        wardrobe_guide="日系极简通勤轻奢穿搭：低饱和莫兰迪色羊绒针织、垂感风衣、精致真丝衬衫或雅致轻新中式",
        street_and_scenes="东京铁塔/晴空塔晴空、银座与表参道极净斑马线与林荫街景、日文竖排店招（自然虚化）、精致咖啡馆与源头展厅",
    ),
    RegionProfile(
        id="nz",
        name="新西兰",
        flag="🇳🇿",
        script_type="简体中文",
        currency="纽币（口播用「几百纽币起 / 源头直营价」）",
        tone_guide="新西兰华人松弛自然、真诚随和的聊天口吻，戳中南半球小众难买正宗天然翡翠、不用等回国带的痛点。",
        local_cues="奥克兰/惠灵顿/基督城/汉密尔顿/皇后镇华人圈，当地几乎买不到正宗缅甸天然A货翡翠、看重包清关直达家门。",
        default_selected=False,
        landmarks="奥克兰天空塔与海港帆船晴空航拍、新西兰洁净绿荫海滨街景（周边招牌自然虚化无乱码）",
        area_unit="平方米",
        cities="新西兰、纽西兰、奥克兰、惠灵顿、基督城、汉密尔顿、皇后镇",
        pain_points_and_angle=(
            "新西兰当地极难买到正宗天然高冰翡翠、怕买错怕清关麻烦；主打「在新西兰爱翡翠的姐妹不用再等回国！"
            "缅甸源头供货，自然光实拍挑选，几百纽币起入手高冰飘花好料，带权威证书、全新西兰包邮包清关直达奥克兰」。"
        ),
        cta_style="底下留言「六六六 / 加一」或留城市，免费发最新款式画册和源头报价",
        region_markers=(
            "新西兰", "新西蘭", "纽西兰", "紐西蘭", "奥克兰", "奧克蘭",
            "惠灵顿", "惠靈頓", "基督城", "汉密尔顿", "皇后镇", "纽币", "紐幣",
        ),
        is_overseas_direct_ship=True,
        dialogue_language="新西兰华人松弛随和自然华语，简体中文配中英双语字幕",
        hairstyle_guide="自然随性柔顺披肩发、轻松低马尾或清爽短发",
        wardrobe_guide="南半球低调贵气轻奢穿搭（高档质感面料为主）：精纺羊绒/细针织衫、挺括真丝衬衫、剪裁轻便风衣或收腰垂感醋酸/真丝裙装，配精致手袋与皮鞋（严禁宽松皱感棉麻家居服与拖鞋）",
        street_and_scenes="奥克兰天空塔与帆船海港、洁净海滨绿荫街道、阳光木质露台家居与源头展厅",
    ),
    RegionProfile(
        id="global",
        name="全球华人",
        flag="🌍",
        script_type="简体中文",
        currency="不报单一外币，统一讲「缅甸源头直营一手批发价、去掉中间商加价」",
        tone_guide="面向全球海外华人的温润共鸣口吻，唤起东方天然翡翠文化情结，直击海外买翡翠难痛点（严禁混称玉）。",
        local_cues="海外各地华人生活圈，评论区引导用户「留下你的国家或城市」，天然筛出高意向地区线索。",
        default_selected=False,
        landmarks="国际大都市璀璨航拍夜景或国际航班云海窗景，切入天然翡翠实拍",
        area_unit="平方米",
        cities="海外华人、全球华人、世界各地",
        pain_points_and_angle=(
            "海外各地买翡翠难、怕假货怕被税；主打「缅甸源头供货，"
            "自然光所见即所得，带权威证书、包邮包清关送到家门口」。"
        ),
        cta_style="底下留下你的国家或城市，免费发你最新款式画册和源头报价",
        region_markers=("海外", "全球", "华人", "華人", "国外", "國外", "世界各地"),
        is_overseas_direct_ship=True,
        dialogue_language="面向全球海外华人的温润自然华语，配中英双语字幕",
        hairstyle_guide="东方温润大气自然长发或优雅低盘发",
        wardrobe_guide="国际都市东方轻奢穿搭：垂感真丝衬衫、雅致浅色西装或现代新中式质感套装",
        street_and_scenes="国际都会天际线、高端现代商业街区、温暖自然光居家桌面与拾花集源头展厅",
    ),
]


def get_region_profile(region_id_or_name: str) -> RegionProfile:
    from workflows.region_agents import resolve_region_id

    key = region_id_or_name.strip()
    region_id = resolve_region_id(key)
    for profile in PRESET_REGIONS:
        if profile.id == region_id or profile.name == key:
            return profile
    return RegionProfile(
        id=f"custom_{hashlib.sha256(key.casefold().encode()).hexdigest()[:12]}",
        name=key,
        flag="🌏",
        script_type="简体中文",
        currency="当地货币（强调缅甸源头直营一手价）",
        tone_guide=f"面向{key}当地华人的自然亲切口播语气，像爱翡翠的姐妹真诚分享，杜绝大陆播音腔、电报体和把翡翠混称为玉。",
        local_cues=f"结合{key}本地华人生活圈，直击海外难买正宗天然翡翠、怕买假货痛点，强调缅甸源头直发包邮包清关。",
        default_selected=False,
        landmarks=f"{key}标志性都市地标天际线或林荫街景（周边店招自然虚化无乱码）",
        area_unit="平方米",
        cities=key,
        pain_points_and_angle=(
            "主打「缅甸源头供货，自然光实拍现挑、带权威证书、一件批发价包邮包清关送到家」。"
        ),
        cta_style="底下留言「六六六 / 加一」，免费发最新款式画册与报价目录",
        region_markers=(key,),
        is_overseas_direct_ship=True,
        dialogue_language=f"面向{key}当地华人，使用自然亲切的中文普通话口播。",
        hairstyle_guide=f"贴合{key}气候与当地高端客群审美的精致利落发型",
        wardrobe_guide=f"贴合{key}气候季节与高端珠宝客群审美的轻奢、低调贵气、务实稳重穿搭（轻薄高档面料、剪裁利落，严禁宽松棉麻睡衣感、平底拖鞋及违背当地气候的衣着）",
        street_and_scenes=f"{key}标志性地标街景、当地日常商业街区与拾花集源头展厅",
    )


def list_preset_regions() -> list[dict[str, Any]]:
    return [r.to_dict() for r in PRESET_REGIONS]


# =============================================================================
# 3. Unified LLM Model Catalog (Codex + AG 反重力 + Active Microkernel Providers)
# =============================================================================

DEFAULT_CODEX_MODEL = "gpt-6.3-astra"
DEFAULT_LLM_MODEL = "agy:gemini-4-neon"
DEFAULT_REASONING_EFFORT = "high"
CODEX_REASONING_EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra"]

AGY_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": DEFAULT_LLM_MODEL,
        "family": "gemini-4-neon",
        "provider_key": "agy.neon4",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Neon（推荐）",
        "efforts": ["low", "medium", "high", "xhigh"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-helium",
        "family": "gemini-helium",
        "provider_key": "agy.helium",
        "provider": "agy",
        "name": "AG 反重力 · Gemini Helium（快速）",
        "efforts": ["low", "medium", "high", "xhigh"],
        "default_effort": "high",
    },
    {
        "id": "agy:claude-opus-5-5",
        "family": "claude-opus-5-5",
        "provider_key": "agy.claude_opus",
        "provider": "agy",
        "name": "AG 反重力 · Claude Opus 5.5（活人口播强）",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:claude-sonnet-5-5",
        "family": "claude-sonnet-5-5",
        "provider_key": "agy.claude_sonnet",
        "provider": "agy",
        "name": "AG 反重力 · Claude Sonnet 5.5（快写）",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-4-hydrogen",
        "family": "gemini-4-hydrogen",
        "provider_key": "agy.hydrogen",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Hydrogen",
        "efforts": ["low", "medium", "high", "xhigh"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-4-carbon",
        "family": "gemini-4-carbon",
        "provider_key": "agy.carbon",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Carbon",
        "efforts": ["low", "medium", "high"],
        "default_effort": "high",
    },
    {
        "id": "agy:gemini-pro-orchestrator-neon",
        "family": "gemini-pro-orchestrator-neon",
        "provider_key": "agy.orchestrator",
        "provider": "agy",
        "name": "AG 反重力 · Orchestrator Neon",
        "efforts": [],
        "default_effort": "high",
    },
]

AGY_FAMILY_META: dict[str, dict[str, Any]] = {entry["family"]: entry for entry in AGY_MODEL_CATALOG}

# FVideo's preferred Grok model comes first, independently of the CLI's login defaults.
GROK_BUILD_EFFORTS = ["low", "medium", "high", "xhigh"]
GROK_BUILD_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "grok:grok-4.7",
        "slug": "grok-4.7",
        "provider": "grok_build",
        "name": "Grok 4.7 (Grok Build)",
        "efforts": list(GROK_BUILD_EFFORTS),
        "default_effort": "high",
    },
    {
        "id": "grok:grok-4.6",
        "slug": "grok-4.6",
        "provider": "grok_build",
        "name": "Grok 4.6 (Grok Build)",
        "efforts": list(GROK_BUILD_EFFORTS),
        "default_effort": "high",
    },
    {
        "id": "grok:grok-4.5",
        "slug": "grok-4.5",
        "provider": "grok_build",
        "name": "Grok 4.5 (Grok Build)",
        "efforts": list(GROK_BUILD_EFFORTS),
        "default_effort": "high",
    },
]


def _clamp_grok_effort(effort: str) -> str:
    eff = (effort or "").strip().lower()
    if eff in GROK_BUILD_EFFORTS:
        return eff
    if eff in {"max", "ultra"}:
        return "xhigh"
    return "high"


def is_agy_model(llm_model: str) -> bool:
    slug = (llm_model or "").strip().lower()
    return slug == "agy" or slug.startswith(("agy:", "agy.", "gemini-", "claude-"))


def resolve_agy_model(llm_model: str, reasoning_effort: str = DEFAULT_REASONING_EFFORT) -> str:
    raw = (llm_model or "").strip()
    if raw.lower().startswith("agy:"):
        raw = raw[4:].strip()
    elif raw.lower().startswith("agy."):
        for entry in AGY_MODEL_CATALOG:
            if entry["provider_key"] == raw:
                raw = entry["family"]
                break
    if not raw or raw.lower() == "agy" or not is_agy_model(raw):
        raw = DEFAULT_LLM_MODEL.removeprefix("agy:")
    meta = AGY_FAMILY_META.get(raw)
    if meta and meta.get("efforts"):
        valid: list[str] = list(meta["efforts"])
        eff = (reasoning_effort or "high").strip().lower()
        if eff not in valid:
            eff = valid[-1] if eff in ("max", "ultra", "xhigh") else ("high" if "high" in valid else valid[-1])
        return f"{raw}-{eff}"
    return raw


def resolve_llm_route(
    llm_model: str = DEFAULT_LLM_MODEL,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> tuple[str, str | None, str | None, str]:
    """
    Map UI/user LLM selection to microkernel router `(preferred_provider, runtime_model, runtime_effort, display_label)`.
    Enables hot routing across `codex.local`, `agy.*`, local `grok.build`, and optional
    OpenAI-compat providers (`kimi.k2`, `glm.4`, cloud `grok.3`).
    """
    raw = (llm_model or "").strip() or DEFAULT_LLM_MODEL
    eff = (reasoning_effort or DEFAULT_REASONING_EFFORT).strip().lower()
    if eff not in CODEX_REASONING_EFFORTS:
        eff = DEFAULT_REASONING_EFFORT

    if raw in ("kimi.k2", "glm.4", "grok.3") or raw.startswith("openai:"):
        prov = raw.removeprefix("openai:")
        return prov, None, None, f"Cloud · {prov}"

    if raw in {"grok", "grok.build"} or raw.startswith("grok:"):
        grok_slug = raw.removeprefix("grok:")
        if raw in {"grok", "grok.build"} or grok_slug in {"", "build"}:
            grok_slug = str(GROK_BUILD_MODEL_CATALOG[0]["slug"])
        grok_eff = _clamp_grok_effort(eff)
        return "grok.build", grok_slug, grok_eff, f"Grok Build · {grok_slug}"

    if is_agy_model(raw):
        resolved_slug = resolve_agy_model(raw, eff)
        provider_key = "agy.neon4"
        for entry in AGY_MODEL_CATALOG:
            fam = entry["family"]
            if resolved_slug == fam or resolved_slug.startswith(f"{fam}-"):
                provider_key = entry["provider_key"]
                break
        return provider_key, resolved_slug, eff, f"AG 反重力 · {resolved_slug}"

    codex_slug = raw.removeprefix("codex:") or DEFAULT_CODEX_MODEL
    return "codex.local", codex_slug, eff, f"Codex · {codex_slug} ({eff})"


def list_llm_models(active_router_providers: set[str] | None = None) -> list[dict[str, Any]]:
    codex_models: list[dict[str, Any]] = []
    cache_path = Path.home() / ".codex" / "models_cache.json"
    cache_exists = False
    try:
        cache_exists = cache_path.is_file()
    except OSError:
        cache_exists = False
    if cache_exists:
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            items = raw.get("models") if isinstance(raw, dict) else raw
            for item in items or []:
                if not isinstance(item, dict) or item.get("visibility") == "hide":
                    continue
                slug = str(item.get("slug") or "").strip()
                if not slug:
                    continue
                display = str(item.get("display_name") or slug).strip()
                efforts = [
                    str(e.get("effort"))
                    for e in (item.get("supported_reasoning_levels") or [])
                    if isinstance(e, dict) and e.get("effort")
                ] or list(CODEX_REASONING_EFFORTS)
                codex_models.append(
                    {
                        "id": slug,
                        "provider": "codex",
                        "name": f"{display} (Codex)",
                        "efforts": efforts,
                        "default_effort": DEFAULT_REASONING_EFFORT if "high" in efforts else efforts[-1],
                    }
                )
        except Exception:
            pass

    if not codex_models:
        codex_models = [
            {
                "id": "gpt-6.2-sol",
                "provider": "codex",
                "name": "GPT-6.2-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
            {
                "id": "gpt-6.2-astra",
                "provider": "codex",
                "name": "GPT-6.2-Astra (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
            {
                "id": "gpt-6.1-sol",
                "provider": "codex",
                "name": "GPT-6.1-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
        ]

    # Keep the preferred Codex choice available even when the local cache is stale.
    if not any(m["id"] == DEFAULT_CODEX_MODEL for m in codex_models):
        codex_models.append({
            "id": DEFAULT_CODEX_MODEL, "name": "GPT-6.3 Astra (Codex)", "provider": "codex",
            "efforts": list(CODEX_REASONING_EFFORTS), "default_effort": DEFAULT_REASONING_EFFORT,
        })
    codex_models.sort(key=lambda m: m["id"] != DEFAULT_CODEX_MODEL)

    agy_models = [
        {
            "id": entry["id"],
            "provider": "agy",
            "name": entry["name"],
            "efforts": list(entry["efforts"]),
            "default_effort": entry["default_effort"],
        }
        for entry in AGY_MODEL_CATALOG
    ]

    grok_models: list[dict[str, Any]] = []
    if active_router_providers is None or "grok.build" in active_router_providers:
        grok_models = [
            {
                "id": entry["id"],
                "provider": "grok_build",
                "name": entry["name"],
                "efforts": list(entry["efforts"]),
                "default_effort": entry["default_effort"],
            }
            for entry in GROK_BUILD_MODEL_CATALOG
        ]

    cloud_models: list[dict[str, Any]] = []
    if active_router_providers:
        for cid, cname in (
            ("kimi.k2", "Kimi K2 (Cloud OpenAI)"),
            ("glm.4", "GLM-4 Plus (Cloud OpenAI)"),
            ("grok.3", "Grok-3 (Cloud OpenAI)"),
        ):
            if cid in active_router_providers:
                cloud_models.append(
                    {
                        "id": cid,
                        "provider": "cloud",
                        "name": cname,
                        "efforts": [],
                        "default_effort": "high",
                    }
                )
    return agy_models + codex_models + grok_models + cloud_models


# =============================================================================
# 4. 拾花集 2.1 SOP Deterministic Quality Gates & Prompt Builder
# =============================================================================

SPOKEN_FORBIDDEN_TERMS: tuple[str, ...] = (
    "中国台湾", "中國台灣",
    "A货", "A貨", "a货", "a貨", "溢价", "溢價",
    "评论区扣", "評論區扣", "工厂价", "工廠價",
    "家人们", "家人們", "买到就是赚到", "買到就是賺到", "不仙图", "不仙圖",
)
# 自家货不能说成「看不出来有没有处理过，鉴定完再决定带不带回家」。
SPOKEN_DOUBT_PHRASES: tuple[str, ...] = (
    "有没有处理过", "有沒有處理過",
    "哪看得出来", "哪看得出來",
    "看不出来", "看不出來",
    "再决定要不要", "再決定要不要",
    "带回家", "帶回家",
    "确认清楚了", "確認清楚了",
)

# 翡翠与玉（和田玉）严格隔离：绝不可把翡翠混称为玉/爱玉/玉友/买玉/玉石
JADE_CONFUSION_TERMS: tuple[str, ...] = (
    "爱玉", "愛玉", "玉友", "买玉", "買玉", "挑好玉",
    "好玉", "美玉", "戴玉", "玉石", "玉文化", "和田玉", "赏玉", "賞玉",
)

PROMPT_FORBIDDEN_TERMS: tuple[str, ...] = (
    "糯种", "糯種", "细糯", "細糯", "通货", "通貨",
    "底子不必那么纯", "底子不必那麼純", "绝不张大嘴", "絕不張大嘴",
    "不噘嘴", "下巴不动", "下巴不動",
)

PROMPT_FORBIDDEN_UNNEGATED_TERMS: tuple[str, ...] = (
    "彩虹蛋面", "彩虹蛋麵", "大红翡翠", "大紅翡翠",
    "正红翡翠", "正紅翡翠", "血红翡翠", "血紅翡翠",
    "鲜红蛋面", "鮮紅蛋面", "荧光红", "螢光紅",
    "墨翠手镯", "墨翠手鐲", "墨翠蛋面", "墨翠蛋麵",
    "飘花蛋面", "飄花蛋面",
)

_NEGATION_PREFIX_RE = re.compile(r"(?:绝无|絕無|严禁|嚴禁|禁止|绝不|絕不|勿|无|無|不|别|別|忌|非|杜绝|杜絕|避免|排除|拒绝|拒絕)")


def _has_unnegated_term(text: str, term: str) -> bool:
    """Return True only when `term` appears positively (not preceded by negation like 绝无/严禁/不含 in the same clause)."""
    start = 0
    while True:
        pos = text.find(term, start)
        if pos < 0:
            return False
        clause_start = max(0, pos - 20)
        prefix = text[clause_start:pos]
        # Keep only the same clause after the last major separator
        sep_match = re.search(r"[，。；！？\n：:()（）【】]([^，。；！？\n：:()（）【】]*)$", prefix)
        local_prefix = sep_match.group(1) if sep_match else prefix
        if not _NEGATION_PREFIX_RE.search(local_prefix):
            return True
        start = pos + len(term)

CANTONESE_MARKERS: tuple[str, ...] = (
    "係", "唔", "喺", "揀", "睇", "抵", "畀", "佢", "嗰", "呢度", "呢排", "啲", "嘅",
    "㗎", "喎", "咁", "邊度", "咩", "乜", "點解", "屋企", "仲有", "平過", "港紙",
    "唔使", "真係", "好抵", "睇啱", "搞掂", "講真", "靚", "搵", "頭先",
)


def is_cantonese_profile(profile: RegionProfile) -> bool:
    return (
        profile.id == "hk"
        or is_cantonese_region_or_prompt(profile.name)
        or "粵語" in profile.tone_guide
        or "粤语" in profile.tone_guide
        or "廣東話" in profile.tone_guide
        or "广东话" in profile.tone_guide
        or "粵語" in profile.dialogue_language
        or "粤语" in profile.dialogue_language
        or "廣東話" in profile.dialogue_language
        or "广东话" in profile.dialogue_language
    )

MIN_VARIANTS_PER_REGION = 1
MAX_VARIANTS_PER_REGION = 20


@dataclass(frozen=True)
class ValueCodename:
    """高性价比/强认知跨界超级代号（纯中文无数字无英文，保 TTS 口播顺滑）。"""
    id: str
    simp: str
    trad: str
    signal: str
    markets: tuple[str, ...] = ()  # 空表示全市场通用；支持地区 id 或 "overseas"


VALUE_CODENAMES: list[ValueCodename] = [
    ValueCodename(
        id="mixue",
        simp="翡翠界蜜雪冰城",
        trad="翡翠界蜜雪冰城",
        signal="价格亲民到离谱、不割韭菜、闭眼入也能挑好几件",
    ),
    ValueCodename(
        id="pangdonglai",
        simp="翡翠界胖东来",
        trad="翡翠界胖東來",
        signal="极致真诚实在、明码标价零套路、免费鉴定口碑封神",
    ),
    ValueCodename(
        id="sams",
        simp="翡翠界山姆",
        trad="翡翠界山姆",
        signal="严选高水头精品、超大仓储展厅、会员级源头一手批发价",
    ),
    ValueCodename(
        id="costco",
        simp="翡翠界好市多",
        trad="翡翠界好市多",
        signal="满坑满谷挑花眼、超大货仓分量惊人、划算到忍不住多挑几件",
        markets=("tw", "us", "ca", "au", "uk", "sg", "hk", "my", "global"),
    ),
    ValueCodename(
        id="outlets",
        simp="翡翠界奥特莱斯",
        trad="翡翠界奧特萊斯",
        signal="专柜同级高冰好货、砍掉层层中间差价直接三分之一到手",
    ),
    ValueCodename(
        id="ikea",
        simp="翡翠界宜家",
        trad="翡翠界宜家",
        signal="超大沉浸式展厅、自由试戴逛两小时逛不完、几乎没人空手走",
    ),
    ValueCodename(
        id="decathlon",
        simp="翡翠界迪卡侬",
        trad="翡翠界迪卡儂",
        signal="品类全到夸张（手镯/平安扣/观音/蛋面全覆盖）、专业实在绝不宰客",
    ),
    ValueCodename(
        id="xiaomi",
        simp="翡翠界小米",
        trad="翡翠界小米",
        signal="专治专柜暴利与信息差、硬生生把高冰天然翡翠价格打下来",
    ),
    ValueCodename(
        id="uniqlo",
        simp="翡翠界优衣库",
        trad="翡翠界優衣庫",
        signal="品质稳定耐看、日常通勤百搭无负担、件件真材实料透明好挑",
    ),
    ValueCodename(
        id="luckin",
        simp="翡翠界瑞幸",
        trad="翡翠界瑞幸",
        signal="把过去高不可攀的贵妇专柜翡翠变成天天戴得起的日常快乐",
    ),
    ValueCodename(
        id="donki",
        simp="翡翠界唐吉诃德",
        trad="翡翠界唐吉訶德",
        signal="宝藏淘货天堂、上万件新款满满当当、逛到上头停不下来",
        markets=("tw", "hk", "sg", "my", "jp"),
    ),
    ValueCodename(
        id="pxmart",
        simp="翡翠界全联",
        trad="翡翠界全聯",
        signal="台湾家喻户晓的实在好逛代号、买天然真翡翠绝不花专柜冤枉钱",
        markets=("tw",),
    ),
    ValueCodename(
        id="dutyfree",
        simp="翡翠界免税店",
        trad="翡翠界免稅店",
        signal="绕开海外商场天价铺租与层层加价、源头直发包邮包清关",
        markets=("overseas",),
    ),
]


def get_region_codenames(profile: RegionProfile) -> list[dict[str, str]]:
    """Return localized super-codenames appropriate for the given target market."""
    is_trad = profile.script_type == "繁體中文"
    out: list[dict[str, str]] = []
    for item in VALUE_CODENAMES:
        if item.markets:
            ok = profile.id in item.markets or ("overseas" in item.markets and profile.is_overseas_direct_ship)
            if not ok:
                continue
        out.append(
            {
                "id": item.id,
                "name": item.trad if is_trad else item.simp,
                "signal": item.signal,
            }
        )
    return out


def get_prioritized_region_codenames(profile: RegionProfile, *, limit: int = 4) -> list[str]:
    """Return top localized super-codenames prioritized for the target region (honoring Trad/Simp)."""
    available = {c["id"]: c["name"] for c in get_region_codenames(profile)}
    region_prefs: dict[str, tuple[str, ...]] = {
        "tw": ("mixue", "pxmart", "costco", "pangdonglai", "sams"),
        "hk": ("sams", "costco", "mixue", "pangdonglai", "donki"),
        "jp": ("donki", "uniqlo", "sams", "mixue", "costco"),
        "us": ("costco", "sams", "outlets", "mixue", "ikea"),
        "ca": ("costco", "sams", "outlets", "mixue", "ikea"),
        "au": ("costco", "sams", "outlets", "mixue", "ikea"),
        "nz": ("costco", "sams", "outlets", "mixue", "ikea"),
        "uk": ("ikea", "costco", "outlets", "sams", "mixue"),
        "de": ("ikea", "outlets", "sams", "mixue", "decathlon"),
        "ch": ("ikea", "outlets", "sams", "mixue", "decathlon"),
    }
    prefs = region_prefs.get(profile.id, ("mixue", "sams", "costco", "pangdonglai", "donki"))
    picked: list[str] = []
    for cid in prefs:
        if cid in available and available[cid] not in picked:
            picked.append(available[cid])
    for name in available.values():
        if name not in picked:
            picked.append(name)
    return picked[: max(1, int(limit))]


def _pick_codename(profile: RegionProfile, preferred_id: str, fallback_id: str = "sams") -> str:
    available = {c["id"]: c["name"] for c in get_region_codenames(profile)}
    if preferred_id in available:
        return available[preferred_id]
    if fallback_id in available:
        return available[fallback_id]
    return next(iter(available.values()), "翡翠界蜜雪冰城")


HOOK_ARCHETYPES: list[tuple[str, str, str | None]] = [
    (
        "地域羡慕/信息差型",
        "开场直接制造强烈地域羡慕或信息差悬念（如「这下全都要羡慕<地区>的朋友了！」/「<地区>的翡翠圈最近都传开了！」），绝不先自我介绍品牌。",
        None,
    ),
    (
        "量贩仓代号·翡翠界好市多/山姆型",
        "前3秒抛出「{codename}」爆火代号，瞬间传递超大货仓、上万件高水头严选任挑、源头一手批发价的震撼感。",
        "costco",
    ),
    (
        "专柜反差代号·翡翠界奥特莱斯型",
        "前3秒用「{codename}」直击当地专柜贵痛点，顺势引出「在专柜买一件的预算，这里居然能挑好几件！」的强烈反差。",
        "outlets",
    ),
    (
        "亲民宝藏代号·翡翠界蜜雪冰城型",
        "用闺蜜挖到宝藏好去处的兴奋感切入，喊出「圈里都叫它{codename}」，强调高水头却亲民到离谱、忍不住多挑几件。",
        "mixue",
    ),
    (
        "走心悦己共鸣型",
        "用肯定句走心（「每天辛苦赚钱，也该给自己留一件天然真翡翠」）。不要反问，不要质疑，不要猜测。本条不用品牌代号。",
        None,
    ),
    (
        "零套路口碑代号·翡翠界胖东来型",
        "打出「{codename}」代号，讲明码标价和自然光实拍。自家货就是天然真翡翠，不要写成看不出有没有处理过。",
        "pangdonglai",
    ),
    (
        "飘花手镯控专场型",
        "聚焦天然飘花/冰透白底手镯长阵，以手镯上手显白提气质、一眼惊艳的水头质感做核心抓手。",
        None,
    ),
    (
        "百搭质感代号·翡翠界优衣库型",
        "用「{codename}」切入光滑圆润的高冰翡翠平安扣与日常挂件，强调品质极稳、日常通勤天天戴无负担、真材实料不虚高。",
        "uniqlo",
    ),
    (
        "观音佛公吉祥寓意型",
        "聚焦立体细腻的净瓶观音与大肚笑佛公，主打护身安心与东方吉祥寓意，节奏温润真诚。",
        None,
    ),
    (
        "打爆暴利代号·翡翠界小米型",
        "打出「{codename}」代号，直戳专柜暴利与层层加价信息差，强调硬生生把高冰天然翡翠价格打下来、真货透明不坑新手。",
        "xiaomi",
    ),
    (
        "好逛展厅代号·翡翠界宜家型",
        "喊出「{codename}」代号，以「亲自逛了一圈源头超大展厅，逛两小时根本逛不完、几乎没人空手走」的第一视角震撼代入。",
        "ikea",
    ),
    (
        "闺蜜私藏揭秘型",
        "用八卦聊天口吻切入（「难怪身边懂翡翠的闺蜜最近天天换新款，原来早就绕开商场专柜了！」）。",
        None,
    ),
    (
        "送妈妈/长辈贺寿温情型",
        "围绕给妈妈或长辈挑一份体面又保真的天然翡翠心意，强调长辈一眼欢喜、戴一辈子的仪式感。",
        None,
    ),
    (
        "全品类专业代号·翡翠界迪卡侬型",
        "用「{codename}」切入，强调手镯、平安扣、观音、佛公、蛋面全品类一站配齐，随便挑随便试、专业实在绝不宰客。",
        "decathlon",
    ),
    (
        "本土王炸代号·翡翠界全联/免税店型",
        "前3秒直接抛出高度本土化的「{codename}」代号，强调绕开天价铺租与中间商，源头一手直出、省心划算到笑。",
        "pxmart_or_dutyfree",
    ),
    (
        "日常快乐代号·翡翠界瑞幸型",
        "用「{codename}」打破「天然翡翠高不可攀」的刻板印象，把贵妇专柜翡翠变成普通姐妹也能轻松入手的日常小确幸。",
        "luckin",
    ),
    (
        "人生第一只天然翡翠仪式感型",
        "面向准备入手第一件天然翡翠的姐妹，给足安心指南与选款底气，降低决策心理门槛。",
        None,
    ),
    (
        "淘货上头代号·翡翠界唐吉诃德/山姆型",
        "用「{codename}」代号点燃淘货兴奋感，主打上万件新款满满当当、自然光现挑种水起胶起荧光、懂行姐妹逛到停不下来。",
        "donki",
    ),
    (
        "蛋面戒指轻奢高光犒赏型",
        "聚焦高鼓饱满、纯色纯净绝不飘花的高冰天然翡翠蛋面钻戒（仅用白冰、晴水、满绿、黄翡、紫罗兰、粉紫六类温润显白纯色天然翡翠），围绕生日或纪念日犒赏自己，主打叠戴高级感与聚会吸睛气质。",
        None,
    ),
    (
        "东方美学久戴越润型",
        "从海外华人刻在骨子里的东方翡翠情结切入，强调天然矿石的温润光泽与代代相传的珍藏感。",
        None,
    ),
]


# SHJ-5S × 6 Engines Orthogonal Production Matrix (extracted from 24 verified master templates)
OPENING_VISUAL_STYLES: tuple[str, ...] = (
    "城市地标航拍快推→瞬切展厅惊喜回眸",
    "当地豪华商业大道/顶级商圈轻快步行回眸→瞬切展厅",
    "展厅花花近景高速后拉铺开宏伟拱顶纵深",
    "干脆掀开黑绒布亮整盘冰透飘花手镯神开场",
    "展厅VIP鉴赏区图册摊平，左右两页各一张满版无字翡翠实物全貌照，花花抬头微笑",
    "拱顶大展厅高位广角滑轨俯冲+微雨/晚霞都市转场",
)

TRUST_ACTION_STYLES: tuple[str, ...] = (
    "花花在柜台外轻转戴好一只纯玉飘花手镯的左腕，右腕保留手表",
    "花花与几位当地姐妹同排举手机俯拍满盘翡翠（从众热销）",
    "俯拍花花白皙双手缓缓打开无字深绿丝绒礼盒盖露出冰润手镯",
    "过肩侧后视角专业鉴定师白手套单手强光小手电动态打灯验货（安静示意）",
    "过肩侧后视角珠宝搭配师一对一帮花花搭配整套翡翠（微笑示意）",
    "展厅驻场工坊镶嵌定制+茶席老客满意回购远景（零挡脸）",
    "展厅自然光下看底子和通透，实拍不加滤镜",
)

CTA_KEYWORD_POOL: tuple[str, ...] = ("加一", "六六六", "八八八", "翡翠", "你的城市")


def _resolve_archetype_for_variant(profile: RegionProfile, variant_num: int) -> tuple[str, str, str | None]:
    name, desc, code_key = HOOK_ARCHETYPES[(variant_num - 1) % len(HOOK_ARCHETYPES)]
    codename: str | None = None
    if code_key == "pxmart_or_dutyfree":
        codename = _pick_codename(profile, "pxmart" if profile.id == "tw" else "dutyfree", "outlets")
    elif code_key:
        codename = _pick_codename(profile, code_key, "sams")
    if codename:
        desc = desc.format(codename=codename)
    return name, desc, codename


def _resolve_matrix_slot(profile: RegionProfile, variant_num: int) -> dict[str, Any]:
    """Map variant 1..20 to a 5D orthogonal slot (Engine × Opening × Codename × Trust × CTA)."""
    name, desc, codename = _resolve_archetype_for_variant(profile, variant_num)
    opening = OPENING_VISUAL_STYLES[(variant_num - 1) % len(OPENING_VISUAL_STYLES)]
    trust = TRUST_ACTION_STYLES[(variant_num - 1) % len(TRUST_ACTION_STYLES)]
    cta = CTA_KEYWORD_POOL[(variant_num - 1) % len(CTA_KEYWORD_POOL)]
    return {
        "variant": variant_num,
        "name": name,
        "desc": desc,
        "codename": codename,
        "opening": opening,
        "trust": trust,
        "cta": cta,
    }

SINGLE_REGION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["variant", "duration", "title", "hook", "copywriting", "video_prompt", "social_copy"],
                "properties": {
                    "variant": {"type": "integer"},
                    "duration": {
                        "type": "integer",
                        "description": "按每秒 5 个发声字向上取整的实际秒数（如 20、22、25，不得超过上限）。",
                    },
                    "title": {"type": "string"},
                    "hook": {"type": "string"},
                    "copywriting": {"type": "string"},
                    "social_copy": {"type": "string"},
                    "video_prompt": {"type": "string"},
                },
            },
        }
    },
}


def _spoken_only(text: str) -> str:
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))


def _count_spoken_chars(text: str) -> int:
    return len(_spoken_only(text))


def estimate_copywriting_duration_sec(
    copywriting: str,
    *,
    min_duration: int = 4,
    max_duration: int = 30,
) -> int:
    """Round partial spoken seconds up, respecting the selected duration floor."""
    required = minimum_seconds(_count_spoken_chars(copywriting))
    return min(max_duration, max(min_duration, required))


_DURATION_HEADER_RE = re.compile(r"^【本条视频总时长：[^\n]*?】\s*")


def _duration_header(duration: int) -> str:
    return f"【本条视频总时长：{duration}秒｜花花连续口播至{duration:.1f}秒，按全文均匀分配时间，最后一句随画面自然结束】"


def sync_prompt_duration_spec(video_prompt: str, duration: int, *, free_copy: bool = False) -> str:
    simple = free_copy or re.match(r"^\s*【本条视频总时长：\d+(?:\.\d+)?秒】", video_prompt or "")
    header = f"【本条视频总时长：{duration}秒】" if simple else _duration_header(duration)
    stripped = (video_prompt or "").strip()
    if not stripped:
        return header
    if _DURATION_HEADER_RE.match(stripped):
        return _DURATION_HEADER_RE.sub(header + "\n", stripped, count=1)
    return f"{header}\n{stripped}"


def _target_char_range(duration: int) -> tuple[int, int]:
    return spoken_range(duration)


def speech_capacity_issue(item: dict[str, Any], duration: int) -> str | None:
    if duration <= 0:
        return None
    text = str(item.get("copywriting") or "")
    if item.get("skeleton_id") == "FREE":
        text = storyboard_format.spoken_copy_text(text, str(item.get("video_prompt") or ""))
        duration = min(duration, free_copy.MAX_SECONDS)
        if minimum_seconds(_count_spoken_chars(text)) > duration:
            return f"原稿已保留。按当前配音速度约需 {minimum_seconds(_count_spoken_chars(text))} 秒，超过视频时长 {duration} 秒"
        return None
    chars = _count_spoken_chars(text)
    limit = spoken_limit(duration)
    if chars > limit:
        return f"{duration} 秒口播最多 {limit} 个发声字，当前 {chars} 字（含品牌收尾），请精简后重写"
    return None


def _has_first_3s_region_marker(copywriting: str, hook: str, profile: RegionProfile) -> bool:
    markers = profile.region_markers or (profile.name,)
    opening_3s = _spoken_only(copywriting)[:16]
    in_opening = any(m in opening_3s for m in markers)
    if not hook.strip():
        return in_opening
    return in_opening and any(m in hook for m in markers)


def detect_prompt_ref_slots(video_prompt: str) -> list[str]:
    """Flexibly detect whether a prompt binds 4 refs (花花+门头+大厅+音频) or 3 refs (花花+大厅+音频)."""
    uses_four = any(tok in video_prompt for tok in ("图片3", "圖片3", "音频4", "音頻4"))
    if uses_four:
        return ["protagonist", "storefront", "lobby", "reference_audio"]
    return ["protagonist", "lobby", "reference_audio"]


_WAN_AUDIO_ONE_MODELS = {
    "wan_3_0",
    "magi_2",
    "happywan",
    "happywan_prime",
    "dreamina_happywan",
    "dreamina_wan_3_0",
    "dreamina_wan_3_0_prime",
    "flova_happywan",
    "flova_wan_3_0",
}


def normalize_prompt_audio_mentions(video_prompt: str, model_id: str) -> str:
    """
    Normalize audio mention syntax before submitting to a video model so voice-timbre binding
    hits the exact uploaded `audioList[0]` slot cleanly (no slash ambiguity like `@音频1/@音频3`).
    """
    text = str(video_prompt or "")
    if not text:
        return text
    # Clean slash ambiguity universally first
    if model_id in _WAN_AUDIO_ONE_MODELS:
        # Wan / HappyWan `mixed2video` always indexes the single reference audio as `@音频1`
        text = re.sub(r"@?[音][频頻][134]\s*/\s*@?[音][频頻][134]", "@音频1", text)
        text = re.sub(r"@?[音][频頻][34]", "@音频1", text)
        text = text.replace("@音頻1", "@音频1")
    else:
        uses_four = any(tok in text for tok in ("图片3", "圖片3", "音频4", "音頻4"))
        target_tag = "@音频1" if uses_four else "@音频3"
        text = re.sub(r"@?[音][频頻][134]\s*/\s*@?[音][频頻][134]", target_tag, text)
    return text


_GUANGDONG_SHOWROOM = re.compile(
    r"在\s*[广廣][东東](?:省)?\s*(?:有|[开開]|建|[设設]立|打造)[^，,。！？!?；;\n{}]{0,24}展[厅廳]"
    r"|展[厅廳]\s*(?:在|位[于於]|坐落[于於])\s*[广廣][东東]"
    r"|[广廣][东東]源[头頭]\s*(?:直[营營]\s*)?"
    r"(?:(?:超[过過]\s*)?(?:三千|3[ ,，]?000)\s*(?:平方米|平米|㎡)\s*的?\s*)?"
    r"(?:(?:直[营營]|[实實][体體]|拱[顶頂]|天然翡翠|大)\s*)*展[厅廳]"
)
_SHOWROOM_AREA_MENTION_RE = re.compile(
    r"(?:近\s*千\s*(?:平方米|平方公尺|平米|㎡)"
    r"|九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)"
    r"|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)"
    r"|(?:上?千多?|一?千多?)\s*(?:平方米|平方公尺|平米|㎡|平大?展[厅廳])"
    r"|[一两兩二三四五六七八九几幾]{1,3}千多?\s*(?:平方)?[尺呎]"
    r"|(?:几百|幾百|[三四五六七八]百多?)\s*(?:平方米|平方公尺|平米|㎡|坪|平方(?!尺|呎)))"
)
_WRONG_SHOWROOM_AREA_RE = re.compile(
    r"(?:九百多?\s*坪"
    r"|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]"
    r"|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)"
    r"|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)"
    r"|[一两兩]千多?\s*(?:平方)?呎"
    r"|(?:几百|幾百)\s*(?:平方米|平方公尺|平米|㎡))"
)
_ATTRIBUTIVE_AREA_MODIFIER_RE = re.compile(
    r"(?:面[积積]\s*(?:超[过過]|逾|达|達|有)?|(?:去|逛|到|[进進]|来|來|[连連][线線]|飞去|飛去)[^，,。！？!?；;\n]{0,10})"
    r"(?:超[过過]|逾|足足|近)?\s*(?:九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)|[一两兩二三四五六七八九几幾]{1,3}[千百]多?\s*(?:平方)?[尺呎平米坪])"
    r"\s*(?:的|嘅)?\s*(?:源[头頭]|直[营營]|大|拱[顶頂]|翡翠)?\s*(?:拾花集|展[厅廳])"
    r"|(?:超[过過]|逾)\s*(?:九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)|[一两兩二三四五六七八九几幾]{1,3}[千百]多?\s*(?:平方)?[尺呎平米坪])"
    r"\s*(?:的|嘅)\s*(?:源[头頭]|直[营營]|大|拱[顶頂]|翡翠)?\s*拾花集"
    r"|(?:面[积積]\s*(?:超[过過]|逾)|(?<!开了个)(?<!開了個)(?:超[过過]|逾))\s*(?:九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)|[一两兩二三四五六七八九几幾]{1,3}[千百]多?\s*(?:平方)?[尺呎平米坪])"
    r"\s*(?:的|嘅)\s*(?:源[头頭]|直[营營]|大|拱[顶頂]|翡翠)?\s*展[厅廳]"
)
_AWKWARD_SHOWROOM_RE = re.compile(
    r"(?:[连連][线線]|飞去|飛去|直飞|直飛|搭早班[机機]飞去|搭早班[机機]飛去)\s*(?:超[过過])?"
    r"[^，,。！？!?；;\n]{0,14}(?:平方[尺呎米]|方尺|坪|展[厅廳])"
)
_CANTONESE_TYPO_RE = re.compile(r"(?:放心|交)\s*交界|交界\s*拾花")
_CANTONESE_UNNATURAL_RE = re.compile(r"拼[红紅]的")
_WEAK_MOMENTS_OPENER_RE = re.compile(
    r"刚到一批|剛到一批|快[转轉][给給]|来[看看]|來看看|[搭搭配].{0,8}(?:有精神|很好看|挺好看|顯氣質|显气质)|先比一下|種水差不多|种水差不多|省一[笔筆]|[贵貴]一截|我嫌[贵貴]"
)
_AD_HOOK_PUNCH_RE = re.compile(
    r"千万|千萬|不要去|不要再|不[要再]去|[别別]再|[别別]去|[别別]急|[别別][买買]|[别別]花|[别別][划滑]|"
    r"[别別]信|[别別][乱亂]|[别別]瞎|[别別]等|[别別]被|[别別]委屈|[别別][犹猶]豫|[别別]舍不得|[别別]捨不得|"
    r"先[别別]|先停|[别別]刷|[别別][冲衝]|唔好|千祈|咪急|[拦攔劝勸拉]住|注意了|[绕繞][开開]|跳[过過]|根本不去|"
    r"最[亏虧蚀蝕]|[亏虧]大了|吃[亏虧]|冤枉[钱錢]|冤大[头頭]|水[鱼魚]|搵笨|挨宰|交[学學][费費]|"
    r"[后後]悔|差[点點]|踩坑|第一个坑|第一個坑|避坑|[买買][贵貴]|[买買][错錯]|最怕|白花|白跑|暴利|"
    r"[传傳][疯瘋开開]|全在[传傳]|都在[传傳]|人[传傳]人|大事|好消息|眼[红紅]|[羡羨]慕|惊呆|驚呆|"
    r"九成|十[个個].{0,4}九[个個]|藏不住|[凭憑]什么|[凭憑]什麼|[难難]怪|[谁誰][说說]|赢很大|贏很大|"
    r"敢[说說]|敢公[开開]|敢把|源[头頭]底[价價]|大[实實][话話]|绝对不会告诉|絕對不會告訴|偷偷|"
    r"新玩法|[换換]了新|反而|算清|算明白|[这這][笔筆][账賬]|只[认認][这這][两兩][条條]|[记記]住[这這]三[条條]|"
    r"[抢搶]不到|[抢搶]挑|在[抢搶]|最省[钱錢]|不用花大[钱錢]|[捡撿]到大便宜|"
    r"[四五六七八]十[岁歲]以上|[三四五六]十.{0,3}[五六七]十[岁歲]|[六七八]零[后後]|"
    r"居然|竟然|都在[涨漲]|[疯瘋][涨漲]|[样樣][样樣][贵貴涨漲]|差(?:出)?一(?:大截|半)|"
    r"省(?:下|了|快|掉)?(?:快)?一(?:半|大半)|便宜(?:差不多|快)?(?:一半|一大截)|"
    r"只要(?:专柜|專櫃)?一半|一半(?:预算|預算|[价價][钱錢格]?)|平(?:過|过)?(?:.*?一半|.*?一大截)|"
    r"(?:拿|挑|[带帶]走|[买買]|揀)[两兩]?三件"
)
_AI_JARGON_RE = re.compile(r"看晶底|看[种種]水量厚[装裝]")
_ONLINE_SELL_RE = re.compile(
    r"[网網][络絡上](?:[购購买買成交]|[睇看选選挑拣揀][啱好款货貨]?)|[网網][购購]|"
    r"[线線]上(?:直[卖賣营營]|售[卖賣]|[睇看选選挑拣揀][啱好款货貨]?|[购購]?[买買]|成交|下[单單])|"
    r"源[头頭]直[卖賣]"
)
_LAB_REPORT_CLICHE_RE = re.compile(
    r"(?:并排|並排|放埋一[齐齊])[^，,。！？!?\n]{0,6}(?:看|影|比)|"
    r"正面看[^。！？!?\n]{0,18}[侧側]面看|"
    r"大小[、，,]?[颗顆][数數]|"
    r"量[过過][两兩][枚只隻件]|"
    r"厚度差不多|粗幼相近|深[浅淺]疏密|"
    r"[转轉]一圈[给給]你看|逐[样樣][对對]|"
    r"棉絮(?:都)?(?:看|睇)得清|"
    r"[看睇]清[种種]水[同和与與]厚薄"
)
_CLUNKY_CURRENCY_QUOTE_RE = re.compile(
    r"(?:新[台臺][币幣]|新[币幣]|港[币幣]|港[纸紙])\s*(?:報[价價]|报价)|"
    r"用(?:[台臺新港][币幣]|港[纸紙])(?:标|標)清楚|"
    r"(?:[台臺新港][币幣]|港[纸紙])[实實][价價]逐件[标標]明"
)
_EXAGGERATED_PRICE_GAP_RE = re.compile(
    r"(?:几|幾|好几|好幾|数|數)[万萬][^。！？!?\n]{0,24}(?:几|幾)千"
)
_LOW_PRICE_HIGH_ICE_RE = re.compile(
    r"(?:几|幾)(?:百|千)[^，,。！？!?；;\n]{0,14}(?:高冰|玻璃[种種]|冰[种種])"
)
_FLAT_DIARY_OPENING_RE = re.compile(
    r"^(?:(?:上|这|這|趁)?(?:周末|週末)|(?:前几|前幾|昨|前|那|这|這)天|"
    r"(?:礼拜|禮拜|星期)[一二三四五六日天]|(?:下班|放工)(?:后|後)|午休)"
)
_STRONG_HOOK_SIGNAL_RE = re.compile(
    r"千万|千萬|别再|別再|别去|別去|别买|別買|不要|唔好|差点|差點|幸好|还好|還好|"
    r"拦住|攔住|拉住|劝住|勸住|踩坑|冤枉|白花|省了|省一|别滑|別滑|注意|居然|竟然|没想到|沒想到"
)
_FORCED_LEAVE_RE = re.compile(
    r"(?:特意|专门|專門|特地)?[请請]假[^，,。！？!?；;\n]{0,10}(?:跨[岛島城]|去拾花集|去展[厅廳]|挑翡翠|看翡翠)"
)
_GUEST_SELF_HUAHUA_RE = re.compile(
    r"(?:我是花花|我係花花|花花[带帶][你妳]|花花把|花花公[开開]|(?:PM|pm|私[信訊])\s*花花|"
    r"我[们們](?:的|做翡翠|在[广廣][东東]|四[会會])|我哋(?:嘅|做翡翠|喺[广廣][东東]|四[会會]))"
)
# A country explicitly identifying a showroom differs from e.g. the origin of a visitor.
_SHOWROOM_MARKETS = (
    r"[台臺][湾灣]|香港|新加坡|[马馬][来來]西[亚亞]|越南|泰[国國]|曼谷|加拿大|澳大利[亚亞]|澳洲|"
    r"美[国國]|英[国國]|日本|新西[兰蘭]|[纽紐]西[兰蘭]"
)
_EXPLICIT_SHOWROOM_LOCATION = re.compile(
    rf"(?P<before>{_SHOWROOM_MARKETS})(?:的|嘅)?(?:拾花集(?:珠[宝寶])?)?"
    r"(?:(?:新?[开開]|[设設]立|有)了?(?:一?[家座間间个個])?)?"
    r"(?:翡翠|旗[舰艦]|[专專][营營]|拱[顶頂]|大){0,3}展[厅廳]"
    rf"|展[厅廳](?:就在|在|喺|位[于於]|坐落[于於])(?P<after>{_SHOWROOM_MARKETS})"
)


def _area_speech_example(profile: RegionProfile) -> str:
    """Return a region-accurate natural split-sentence area example without leaking other cities."""
    if profile.id == "tw":
        return "例：「表姐帶我去拾花集珠寶，展廳近千平米」。台湾口播不要写死坪数，把近千平米换算成坪来说"
    if profile.id == "hk":
        return "例：「表姐帶我去拾花集珠寶，展廳近千平米」（或把近千平米换算成平方呎，绝不写三万二千呎）"
    if profile.id == "th":
        return "例：「表姐带我去拾花集珠宝，展厅近千平米」「我专程去了拾花集珠宝，展厅就在曼谷，近千平米」"
    return f"例：「表姐带我去拾花集珠宝，展厅{SHIHUAJI_SHOWROOM_AREA}」"


def spoken_issue(item: dict[str, Any], profile: RegionProfile) -> str | None:
    if item.get("skeleton_id") == "FREE":
        return free_copy.delivery_issue(item)
    return speech_language_issue(
        str(item.get("copywriting") or combine_skeleton_copy(item)),
        str(item.get("video_prompt") or ""),
        cantonese=profile.id == "hk",
    )


def visual_continuity_issue(prompt: str) -> str | None:
    """Check physical constraints shared by free and scripted storyboards."""
    return storefront_scene_issue(prompt) or wrist_accessory_issue(prompt)


def showroom_fact_issue(item: dict[str, Any], profile: RegionProfile) -> str | None:
    """Flag forbidden wording and wrong showroom claims in generated copy and prompts."""
    if issue := draft_wording_issue(item):
        return issue
    if issue := spoken_issue(item, profile):
        return issue
    prompt = str(item.get("video_prompt") or "")
    if issue := visual_continuity_issue(prompt):
        return issue
    text = "\n".join(str(item.get(field) or "") for field in ("copywriting", "hook", "title", "video_prompt"))
    location_text = re.sub(r"(?<=\d)[,，](?=\d{3}(?!\d))", "", text)
    if profile.id in {"tw", "th", "hk"} and _GUANGDONG_SHOWROOM.search(location_text):
        return f"展厅地点有误。{SHIHUAJI_BRAND_ORIGIN}请按所选地区写展厅地址。"
    if profile.id != "global":
        for match in _EXPLICIT_SHOWROOM_LOCATION.finditer(location_text):
            place = (match["before"] or match["after"]).replace("臺", "台")
            if place not in profile.name and place not in profile.region_markers:
                return f"展厅地点与所选地区不符。请按{profile.name}版写展厅，核对「{match.group()}」。"
    if _WRONG_SHOWROOM_AREA_RE.search(text):
        return (
            f"展厅面积违背常识：唯一事实是展厅{SHIHUAJI_SHOWROOM_AREA}。"
            "不要再写三千平米、九百坪、三万二千呎、三万两千平方尺或其他面积数字。"
            "台湾口播不要写死坪数，把近千平米换算成坪；香港和新加坡用近千平米，或把近千平米换算成当地单位。"
        )
    return None


def copy_issues(
    item: dict[str, Any], profile: RegionProfile, *, role_mode: str = "", max_duration: int | None = None,
) -> list[str]:
    """Check the current spoken text, including edits and legacy jobs without segment metadata."""
    copy = str(item.get("copywriting") or "").strip()
    chars = _count_spoken_chars(copy)
    if not chars:
        return ["口播文案须有发声字"]
    if item.get("skeleton_id") == "FREE":
        prompt = str(item.get("video_prompt") or "")
        if issue := free_copy.delivery_issue(item) or visual_continuity_issue(prompt):
            return [issue]
        if not _count_spoken_chars(storyboard_format.spoken_copy_text(copy, prompt)):
            return ["口播文案须有发声字"]
        cap = max_duration or item.get("duration") or free_copy.MAX_SECONDS
        return [issue] if (issue := speech_capacity_issue(item, int(cap))) else []
    issues = []
    if all(field in item for field in SKELETON_COPY_FIELDS):
        for field in SKELETON_COPY_FIELDS:
            if not _count_spoken_chars(str(item.get(field) or "")):
                issues.append(f"{field} 须有发声字，不能只含标点或空格")
    if issue := showroom_fact_issue(item, profile):
        issues.append(issue)
    if issue := huahua_speaker_issue(copy, str(item.get("video_prompt") or "")):
        issues.append(issue)
    if issue := opening_issue(copy):
        issues.append(issue)
    opening = first_sentence(copy).casefold().replace("臺", "台")
    markers = (*profile.region_markers, profile.name)
    if profile.id == "tw" and (issue := taiwan_voice_issue(copy)):
        issues.append(issue)
    elif profile.id != "global" and not any(m and m.casefold().replace("臺", "台") in opening for m in markers):
        issues.append(f"首句未提到所选地区「{profile.name}」，请自然带出地区名")
    role = role_mode or str(item.get("role_mode") or "")
    if role in {"host", "visitor"} and (issue := role_issue(copy, role)):
        issues.append(issue)
    if max_duration is None and isinstance(item.get("duration"), int):
        max_duration = item["duration"]
    snapshot = item.get("skeleton_snapshot") or {}
    if (item.get("skeleton_id") or snapshot.get("id")) == "S10" and not snapshot.get("jadeReference"):
        issues.extend(private_show_issues(copy, market=profile.id, duration=max_duration))
    if max_duration is not None and (issue := speech_capacity_issue(item, max_duration)):
        issues.append(issue)
    return issues


def validate_sop_item(
    item: dict[str, Any],
    idx: int,
    profile: RegionProfile,
    duration: int,
    *,
    auto_duration: bool = False,
    min_duration: int = 4,
    max_duration: int = 30,
) -> list[str]:
    """Deterministic 拾花集 2.1 SOP quality gate (supports 3-ref/4-ref and per-item auto duration)."""
    issues: list[str] = []
    copy = str(item.get("copywriting") or "")
    hook = str(item.get("hook") or "")
    prompt = str(item.get("video_prompt") or "")
    if speaker_issue := pronunciation_issue(copy) or huahua_speaker_issue(copy, prompt):
        issues.append(speaker_issue)
    doubt = [phrase for phrase in SPOKEN_DOUBT_PHRASES if phrase in copy or phrase in hook]
    if doubt:
        issues.append(
            f"版本#{idx} 这句不能这么说：{', '.join(doubt)}。"
            "原版是「全是缅甸源头，天然真翡翠」「全是产地直营批发价」。"
        )
    if fact_issue := showroom_fact_issue(item, profile):
        issues.append(f"版本#{idx} {fact_issue}")
    if _AWKWARD_SHOWROOM_RE.search(copy):
        issues.append(
            f"版本#{idx} 口播出现生硬违和的跨地区展厅表述（如「连线/飞去几万平方尺展厅」），"
            "直接讲在展厅挑选翡翠的体验，不编造跨地区行程。"
        )
    if _ATTRIBUTIVE_AREA_MODIFIER_RE.search(copy):
        issues.append(
            f"版本#{idx} 禁止用「面积超过XXX的展厅/拾花集」这种前置定语腔，太假！"
            f"如确需提面积，必须拆成自然短句（{_area_speech_example(profile)}）。"
        )
    if is_cantonese_profile(profile) and _CANTONESE_TYPO_RE.search(copy):
        issues.append(f"版本#{idx} 港式粵語出現錯別字「交界」，託付/交給請寫「交畀」。")

    eff_duration = min(duration, max_duration) if auto_duration else duration

    if issue := opening_issue(copy):
        issues.append(issue)
    if not _has_first_3s_region_marker(copy, hook, profile):
        sample_markers = " / ".join((profile.region_markers or (profile.name,))[:5])
        issues.append(
            f"版本#{idx} 前3秒（口播前16字内及hook）缺少【{profile.name}】地区标识，"
            f"必须在开头第一句明确带出地区或代表城市（如：{sample_markers}）"
        )

    chars = _count_spoken_chars(copy)
    if issue := speech_capacity_issue(item, eff_duration):
        issues.append(f"版本#{idx} {issue}")

    if eff_duration >= 14:
        sentence_breaks = len(re.findall(r"[。！？?!]", copy))
        comma_count = len(re.findall(r"[，,]", copy))
        if sentence_breaks < 3:
            issues.append(
                f"版本#{idx} 口播呈现「一逗到底电报清单体」（仅有 {sentence_breaks} 个句末标点），"
                "必须改成 4–6 句肯定句，用惊叹和亲身分享把信任说死（使用 ！/。 分段）。不要质疑，不要反问，不要猜测。"
            )
        longest_comma_run = max((len(re.findall(r"[，,]", seg)) for seg in re.split(r"[。！？?!]", copy)), default=0)
        if longest_comma_run >= 7:
            issues.append(
                f"版本#{idx} 单个句子内连续出现 {longest_comma_run} 个逗号无句末停顿，明显像机械报菜名，请重写为自然流畅的口语聊天句子！"
            )
        avg_clause = chars / max(1, comma_count + sentence_breaks)
        if comma_count >= 12 and avg_clause < 5.5:
            issues.append(
                f"版本#{idx} 口播逗号过密（{chars}字塞了{comma_count}个逗号，平均每小节仅{avg_clause:.1f}字），明显把自然口语剁成了4字电报词组！"
            )

    bad_jade = [term for term in JADE_CONFUSION_TERMS if term in copy]
    if bad_jade:
        issues.append(
            f"版本#{idx} 口播把翡翠和玉（和田玉）混为一谈，出现禁止词：{', '.join(bad_jade)}"
            "（翡翠是翡翠，玉通常是和田玉，两回事！一律改说「翡翠 / 天然翡翠 / 爱翡翠的姐妹 / 懂翡翠的朋友 / 翠友 / 挑好翡翠」）"
        )
    bad_spoken = [term for term in SPOKEN_FORBIDDEN_TERMS if term in copy]
    if re.search(r"千\s*平(?!方米|米)", copy):
        bad_spoken.append("千平")
    if bad_spoken:
        issues.append(
            f"版本#{idx} 口播含 SOP 禁用/易错读词：{', '.join(bad_spoken)}（须改用天然翡翠/画册/缅甸源头/底下留言/中间差价）"
        )
    if eff_duration >= 12 and "拾花集" not in copy:
        issues.append(f"版本#{idx} 口播缺少品牌收尾「拾花集珠宝，拾花集里，拾美好」")

    if is_cantonese_profile(profile):
        if eff_duration >= 12:
            matched_canto = {tok for tok in CANTONESE_MARKERS if tok in copy}
            if len(matched_canto) < 2:
                issues.append(
                    f"版本#{idx} 【{profile.name}】口播未體現地道香港粵語（廣東話）口語特徵"
                    "（請改寫為純正港式粵語，自然使用 係/唔使/喺呢度/揀/睇/好抵/平過/畀你/嘅/啲 等表達，切勿寫成普通話書面語）"
                )
        if not any(tok in prompt for tok in ("粤语", "粵語", "广东话", "廣東話", "Cantonese", "cantonese")):
            issues.append(
                f"版本#{idx} 【{profile.name}】video_prompt 未明確標註「地道香港粵語（廣東話）口播/配音」，"
                "請在聲音總控與每個鏡頭畫外音行寫明「粵語（廣東話）」，避免視頻模型讀成普通話"
            )
        if "花花" not in prompt or not any(
            tok in prompt for tok in ("音色", "声线", "聲線", "原声", "原聲", "声纹", "聲紋")
        ):
            issues.append(
                f"版本#{idx} 【{profile.name}】video_prompt 未強鎖定「主播花花本人音色/聲紋」，"
                "必須明確要求跨語種 100% 復刻 @音频1 花花原聲，嚴禁漂移為陌生港配女聲"
            )

    if re.search(r"@?[音][频頻][134]\s*/\s*@?[音][频頻][134]", prompt):
        issues.append(
            f"版本#{idx} video_prompt 出現「@音频1/@音频3」斜杠混寫，會削弱花花音色綁定，請僅保留單一精確引用標籤（4素材用 @音频1，3素材用 @音频3）"
        )

    needed_slots = detect_prompt_ref_slots(prompt)
    missing_refs: list[str] = []
    if "图片1" not in prompt and "圖片1" not in prompt:
        missing_refs.append("图片1")
    if "图片2" not in prompt and "圖片2" not in prompt:
        missing_refs.append("图片2")
    if len(needed_slots) == 4:
        if "图片3" not in prompt and "圖片3" not in prompt:
            missing_refs.append("图片3")
        if not any(tok in prompt for tok in ("音频1", "音頻1", "音频4", "音頻4")):
            missing_refs.append("音频1/音频4")
    else:
        if not any(tok in prompt for tok in ("音频1", "音頻1", "音频3", "音頻3")):
            missing_refs.append("音频1/音频3")
    if missing_refs:
        issues.append(f"版本#{idx} video_prompt 缺少锁定参考绑定：{', '.join(missing_refs)}")

    bad_visual = [term for term in PROMPT_FORBIDDEN_TERMS if term in prompt]
    bad_visual.extend(term for term in PROMPT_FORBIDDEN_UNNEGATED_TERMS if _has_unnegated_term(prompt, term))
    if bad_visual:
        issues.append(f"版本#{idx} video_prompt 含禁写降质词或嘴部否定词：{', '.join(bad_visual)}")

    if "no music" not in prompt.lower() and "无背景音乐" not in prompt and "無背景音樂" not in prompt:
        issues.append(f"版本#{idx} video_prompt 缺少「全程无背景音乐（no music）」声明")
    if "镜头1" not in prompt and "鏡頭1" not in prompt:
        issues.append(f"版本#{idx} video_prompt 缺少逐秒分镜结构（镜头1…镜头N）")
    if not re.search(r"\d+(?:\.\d+)?\s*(?:秒|s\b)", prompt, flags=re.IGNORECASE):
        issues.append(f"版本#{idx} video_prompt 未写明具体时长与逐秒分镜时间戳（如「本条视频总时长：25秒」「0-3.0秒」）")
    if eff_duration >= 14 and len(prompt) < 750:
        issues.append(
            f"版本#{idx} video_prompt 过于简略（仅 {len(prompt)} 字），必须按 拾花集 2.1 SOP 输出完整精细分镜、光学融合与翡翠器型描写（建议 1600–2800 字）"
        )

    return issues


def build_shot_timeline_guide(duration: int) -> str:
    speak_end = float(duration)
    if duration <= 7:
        t1 = round(min(2.5, duration * 0.45), 1)
        return (
            f"总时长 {duration} 秒（超短抓停版，花花连续口播至 {speak_end} 秒）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态开场 + 前3秒带地区标识强钩子；\n"
            f"- 镜头2（{t1}–{duration}秒）：快切拱顶大展厅俯拍满盘飘花手镯，沿盘面缓慢平移 + 花花拎无字莲花袋指向下方留言区自然收尾。"
        )
    if duration <= 13:
        t1 = 2.8
        t2 = round(duration * 0.48, 1)
        t3 = round(duration * 0.74, 1)
        return (
            f"总时长 {duration} 秒（紧凑高完播 4 镜版，花花连续口播至 {speak_end} 秒）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态抓停 + 前3秒带地区标识钩子；\n"
            f"- 镜头2（{t1}–{t2}秒）：切入拱顶大展厅快推与人群融合赏翡翠；\n"
            f"- 镜头3（{t2}–{t3}秒）：1.5秒/镜 展柜远景切近景（近景俯拍整盘冰透飘花手镯，每只镯圈完整[最小50mm圈口，涵盖50–53mm小圈口/54–58mm常规款/59–62mm大圈口] + 有大有小按20–38mm真实梯次排布的光滑无凹槽高冰平安扣/各具适配真实尺寸的无隔断纯黑丝绒扁平观音笑佛与多色天然蛋面，全部物理静止绝不自转）；\n"
            f"- 镜头4（{t3}–{duration}秒）：尾镜融合（{CATALOG_SPREAD} → 纯净背景拎无字金色莲花手提袋指向下方留言区 + 品牌收尾）。"
        )
    t1 = round(min(3.0, max(2.5, duration * 0.13)), 1)
    t2 = round(min(6.5, t1 + max(2.8, duration * 0.15)), 1)
    t3 = round(t2 + max(4.0, duration * 0.26), 1)
    tail_b = round(min(3.8, max(2.8, duration * 0.16)), 1)
    tail_a = round(min(2.8, max(2.2, duration * 0.12)), 1)
    t5 = round(duration - tail_b, 1)
    t4 = round(t5 - tail_a, 1)
    if t4 <= t3 + 1.5:
        t3 = round(t2 + (t4 - t2) * 0.58, 1)
    return (
        f"总时长 {duration} 秒（拾花集 2.1 完整 6 镜黄金漏斗，花花连续口播至 {speak_end} 秒）：\n"
        f"- 镜头1（0–{t1}秒｜前3秒当地视觉地标 + 强动态抓停开场，绝不站桩、绝不门前假排队）：{OPENING_LINE_RULE}\n"
        f"- 镜头2（{t1}–{t2}秒｜源头大展厅广角快推 + 7类真实顾客生态 + 花花同画质同光影融在人群中赏翡翠）；\n"
        f"- 镜头3（{t2}–{t3}秒｜中段 1.2–1.8秒/镜 展柜全景切到货盘近景，每件货各具真实适配尺寸、所有翡翠完全静止绝不自转）：① 近景俯拍整盘冰透白底飘花手镯，每只镯圈完整，彼此轮廓分明（**主打灵动飘蓝花与飘绿花/阳绿花**，搭配白冰、晴水、淡春彩、紫罗兰、粉紫、黄翡，绝无黑沉手镯，**必须有真实圈口大小区分，最小 50mm 圈口**：涵盖 50–53mm 秀气小圈口、54–58mm 常规女款圈口、59–62mm 大圈口，条形粗细与每只飘蓝花/飘绿花走向各不相同）；② 浅米绒展盘光滑无凹槽高冰平安扣（**可含灵动飘蓝花与飘绿花**，搭配白冰、晴水、满绿、黄翡、紫罗兰、粉紫，**必须按 20–38mm 真实规格有大有小梯次陈列**：20–24mm 秀气款、25–30mm 经典女款、32–38mm 大气厚庄款，尺寸对比自然清晰，绝不全盘一般大）；③ 平整无隔断纯黑丝绒盘扁平浅浮雕高冰净瓶观音、大肚笑佛公等雕刻件（白冰/晴水/满绿/黄翡/紫罗兰，**亦可少量点缀黑亮起胶的高档墨翠雕刻件**，精致挂件 25–35mm 与经典大气件 38–52mm 错落排布）与五六十枚高鼓纯色天然翡翠蛋面钻戒（**蛋面必须高度纯净无瑕、匀净纯色绝不飘花**，按 7–10mm 精致款与 11–16mm 饱满大蛋面错落陈列，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫六类温润显白纯色，绝不出现黑沉或过艳失真杂色）；\n"
        f"- 镜头4（{t3}–{t4}秒｜核心信任与高光交互快切，配角可正面同框，花花画外音，画面中无人开口）：① 花花右腕保留手表，左腕已戴好一只完整纯玉手镯，手腕自然轻转，或与顾客同排举手机俯拍满盘翡翠；② 过肩侧后视角单手强光小手电动态打灯查验或花花双手缓缓打开无字深绿丝绒礼盒盖；\n"
        f"- 镜头5（{t4}–{t5}秒｜尾镜A · {CATALOG_SPREAD}）；\n"
        f"- 镜头6（{t5}–{duration}秒｜尾镜B · 纯净柔和虚化展厅背景，完全无人或仅极远景模糊人影，花花一手轻提米金色无字金色莲花手提袋，另一手清晰做出手指轻点指向屏幕下方留言区动作，{speak_end}秒前说完正式 Slogan——注意「拾花集里，拾美好」逗号仅为约 0.1–0.2 秒极短轻气口小停顿、连贯自然带过绝不停顿过久，尾句随画面自然结束）。"
    )


def build_shihuaji_director_prompt(
    *,
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    brand_brief: str,
    model_name: str,
    revision_feedback: str,
    variant_numbers: list[int] | None = None,
    auto_duration: bool = True,
    min_duration: int = 4,
) -> str:
    lo_chars, hi_chars = _target_char_range(duration)
    target_variants = list(variant_numbers) if variant_numbers else list(range(1, variants + 1))
    batch_size = len(target_variants)
    feedback_block = (
        f"\n【上一轮 FMcore 2.1 SOP 质检门控打回意见（本轮必须逐项 100% 修正）】\n{revision_feedback}\n"
        if revision_feedback
        else ""
    )
    extra_brief = (
        f"用户本批补充重点卖点/活动要求（在不违背 拾花集 2.1 SOP 铁律的前提下重点融入）：\n{brand_brief.strip()}"
        if brand_brief.strip()
        else "用户本批补充卖点：未额外指定，默认按拾花集 2.1 SOP 全品类精品天然翡翠直出。"
    )
    is_cantonese = is_cantonese_profile(profile)
    audio_ref_tag = "@音频1"
    # @图片2 一律叫「拱顶大展厅」，不把地区名焊进参考图名称，避免口播跟着写成「美国展厅」。
    showroom_ref = "展厅参考图" if profile.id == "global" else "拱顶大展厅"

    variant_lines: list[str] = []
    for v in target_variants:
        slot = _resolve_matrix_slot(profile, v)
        code_tag = f"｜超级代号「{slot['codename']}」" if slot["codename"] else ""
        variant_lines.append(
            f"- variant {v}【{slot['name']}{code_tag}】：{slot['desc']}\n"
            f"  ↳ 5D正交绑定：S1开场「{slot['opening']}」｜S4信任动作「{slot['trust']}」｜S5留言口令「{slot['cta']}」"
        )
    variant_hooks_guide = "\n".join(variant_lines)
    codenames_pool_text = "、".join(
        f"「{c['name']}」（{c['signal']}）" for c in get_region_codenames(profile)
    )
    variant_list_str = ", ".join(str(v) for v in target_variants)
    if profile.id == "th":
        market_guard = f"展厅在{profile.showroom_location}，访客视角主打曼谷到店逛展。"
    elif profile.id in {"tw", "hk"}:
        market_guard = f"展厅在{profile.showroom_location}。"
        if profile.id == "tw":
            market_guard += TAIWAN_COPY_RULE
    else:
        market_guard = f"拾花集珠宝可以在{profile.name}开展厅，按所选地区描写当地的展厅和选款体验。" if profile.id != "global" else "面向全球华人，介绍拾花集珠宝展厅和顾客的选款体验。"
    slogan_target = "拾花集珠寶，拾花集裡，拾美好。" if profile.script_type == "繁體中文" else "拾花集珠宝，拾花集里，拾美好。"
    slogan_pause = slogan_target.split("，", 1)[1].rstrip("。")
    timeline_guide = build_shot_timeline_guide(duration)
    marker_examples = "、".join((profile.region_markers or (profile.name,))[:6])

    cantonese_rule_line = (
        "\n- **【香港粤语（广东话）口播与花花音色强锁铁律】**：全片口播必须使用**地道香港粤语（广东话）**！"
        "`copywriting`、`hook` 一律用纯正港式粤语口语（自然运用 係/唔使/喺呢度/揀/睇啱/好抵/平過/畀你/嘅/啲/啦/呀/喎 等字词，绝不写成普通话书面语或台湾腔）；"
        f"并且在 `video_prompt` 声音总控与每个镜头末尾画外音行**严格锁定唯一精确标签 `{audio_ref_tag}`（绝不写 `@音频1/@音频3` 斜杠混写）**，显式写明「**跨语种 100% 复刻 {audio_ref_tag} 主播花花本人音色、清亮声线、音高、共鸣与亲切尾音质感，仅将语言切换为地道香港粤语（广东话）自然口播，严禁漂移或替换成陌生粤语配音员/标准港配女声，全程 no music**」！"
        if is_cantonese
        else ""
    )
    voiceover_line_guide = (
        f"每个镜头末尾必须附纯粤语画外音台词行（标明「【纯粤语画外音旁白｜地道香港广东话｜100%复刻 {audio_ref_tag} 主播花花本人音色与声线，绝不换陌生港配女声｜画面内所有人物均无对白】」，尾镜加注「『拾花集珠寶，拾花集裡，拾美好』中『拾花集裡，拾美好』逗号仅为约0.1至0.2秒极短轻气口小停顿、紧凑连贯说完，不要停顿太久」），拼接后与 `copywriting` 完全一致！"
        if is_cantonese
        else f"每个镜头末尾必须附纯画外音台词行（固定使用单一精确标签 `{audio_ref_tag}`，绝不写斜杠混写；尾镜加注「『{slogan_pause}』逗号仅为约0.1至0.2秒极短轻气口小停顿、紧凑连贯说完，不要停顿太久」），拼接后与 `copywriting` 完全一致！"
    )

    ref_section = (
        f"- 4 份锁定参考绑定（@图片1=花花、@图片2=门头、@图片3={showroom_ref}、@音频1=花花纯净干声；请固定写 `@音频1`，绝不写 `@音频1/@音频3` 斜杠混写）"
        f"\n- 有门头镜头时，{STOREFRONT_SPACE}"
    )
    if auto_duration:
        natural_lo = min(
            duration,
            max(min_duration, 19 if (min_duration <= 4 and duration >= 22) else min_duration),
        )
        nat_lo_chars = _target_char_range(natural_lo)[0]
        nat_hi_chars = hi_chars
        duration_rule_text = (
            f"画幅 {ratio}；**采用「随文案自动定秒」动态区间模式（{natural_lo}～{duration} 秒，严禁超过上限 {duration} 秒，也不必每条硬拉满 {duration} 秒！）**："
            f"请按每条钩子与内容节奏在 **{natural_lo}～{duration} 秒** 之间自然定秒，"
            f"口播纯发声字数落在 **{nat_lo_chars}～{nat_hi_chars} 字**（含品牌收尾，按每秒 {TARGET_RATE} 字向上取整计算该条实际整数秒数填入 `duration` 字段，且该条 `video_prompt` 首行总时长与逐秒分镜严格对齐其自身 `duration`）；结尾带 **`{slogan_target}`**。"
        )
        timeline_header = (
            f"（⚠️ 动态时长区间 {natural_lo}–{duration}s：下方 6 镜漏斗以单条上限 {duration}s 为参考比例，请按每条实际 `duration` 等比排布各镜起止秒数并写清具体秒数！）\n"
            + timeline_guide
        )
    else:
        duration_rule_text = (
            f"成片固定 {duration} 秒（`duration` 字段填 {duration}），画幅 {ratio}；`copywriting` 纯发声字数落在 **{lo_chars}～{hi_chars} 字**"
            f"（含品牌收尾，最多 {spoken_limit(duration)} 字，全程口播）；结尾带 **`{slogan_target}`**。"
        )
        timeline_header = timeline_guide

    matched_cats = extract_copy_categories(brand_brief, profile.pain_points_and_angle)
    showcase_block = format_showcase_shots_for_prompt(
        select_showcase_shots(
            duration_sec=duration,
            copywriting=brand_brief,
            focus_category=" ".join(matched_cats),
        ),
        matched_categories=matched_cats,
    )
    showcase_section = f"\n{showcase_block}\n" if showcase_block else ""
    prompt = f"""你是【拾花集珠宝 × 主播花花】的顶级出海翡翠短视频首席导演与爆款口播编剧。仅做纯文本创作，不执行任何 shell 命令，不读写任何文件。
请严格按照《拾花集AI视频制作SOP（2.1版）》，专门针对【{profile.name}】市场，直接新写以下 {batch_size} 条**完全不同钩子、不同口播内容与不同分镜侧重**、可直接送入 {model_name}（全能参考 mixed2video）的高活人感爆款口播文案与完整电影级纪实分镜视频提示词（对应 variant 编号：[{variant_list_str}]）。不要加载或照抄任何母版文案。

================ 一、项目核心定位与参考素材 ================
- {SHOWROOM_WORDING}
- 品牌与供货来源：{SHIHUAJI_BRAND_ORIGIN}
- 创作总心法：**写文案要带脑子，懂常识，懂人性，不浮夸！** 叙事结构必须多元化随机（绝不是每条都写成“访客去逛展厅”），说人话、讲真细节、让人听着舒服放心。
- 主角人设：**花花**，大陆专业做翡翠二十年的珠宝团队真诚分享者（说话大方舒服、绝不刻意硬装台湾人或新加坡人、不堆砌夸张口癖）；来客在玻璃柜台外侧自然逛展，主理人推荐时展示实拍货盘。
{STORYBOARD_GUIDELINES}
- 同框时只有 @图片1 花花讲述，配角的提问由花花转述，配角以动作回应。
{ref_section}

================ 二、目标地区【{profile.name}】全域本土化契约（⚠️地区决定文案、决定提示词、决定生成视频内容！） ================
- 标题 `title`、画面和声音指示等非台词说明用简体中文。对白和旁白（含口播、画外音、`copywriting` 和 `hook`）直接用{profile.script_type}写作。
{profile.localization_block(include_wardrobe=False)}
{copy_language_rule(profile.id)}
- 货币与预算锚点：{profile.currency}
- 展厅规模与常识原则：本地区用「{profile.area_unit}」。{profile.showroom_scale_note or f"展厅面积只有一个事实：展厅{SHIHUAJI_SHOWROOM_AREA}。"} 仅当「来客/顾客到店逛展」视角确需体现空间感时才偶尔提及（同批最多一条，绝不条条硬报）；**绝对禁止「面积超过XXXX的展厅/拾花集」「去超过XXXX的展厅」这类前置定语腔（太假！）**，提面积必须拆成自然短句（{_area_speech_example(profile)}）；主理人直接推荐时聚焦翡翠和品牌。
- 城市/区域点名池：{profile.cities}
- 语气口吻：{profile.tone_guide}{cantonese_rule_line}
- 当地痛点素材池：{profile.pain_points_and_angle}
- {market_guard}
- 当地 CTA 习惯：{profile.cta_style}
- {extra_brief}
{showcase_section}
================ 三、爆款口播「活人感」灵魂法则 ================
1. **绝对禁止电报体/报菜名清单 & 严禁混称「翡翠」和「玉（和田玉）」！**
   - ❌ 极差反例：`台灣愛玉姊妹，專櫃先等等，產地直營，天然翡翠，水頭超清亮，一件也算，產地批發價，幾千塊新台幣，就挑得到，附權威證書，留言寫翡翠，免費傳妳，最新畫冊跟報價，拾花集珠寶，拾花集裡，拾美好。`
   - ✅ 正确爆款写法：像真正爱翡翠的姐妹面对面聊天，每条只聚焦 **1 个核心情绪钩子 + 最多 2–3 个支撑卖点**，写 **4～6 句肯定句（带 `！/。`，不要问号）**。翡翠只讲强信任：不要质疑，不要反问，不要猜测。严禁四字切逗号！
   - **品类铁律**：翡翠是翡翠，玉一般是和田玉，两回事严禁混为一谈！严禁出现 `爱玉 / 愛玉 / 玉友 / 买玉 / 挑好玉 / 好玉 / 美玉 / 戴玉 / 玉石 / 和田玉`。

2. **第一句**：{OPENING_LINE_RULE} 可用地区词：{marker_examples}。
3. **多版本差异化钩子与「高性价比超级代号」打法**：
   - 超级代号心法：像「翡翠界蜜雪冰城」一样，用大众 1 秒秒懂的国民级口碑品牌做类比代号，瞬间下载“亲民/好逛/严选/透明/源头价”心智，严禁使用廉价感品牌伤翡翠高冰质感；**每条视频最多只用 1 个代号**，严禁多代号堆砌！
   - 本市场适配代号池：{codenames_pool_text}
{variant_hooks_guide}
4. **时长、字数与结尾**：{duration_rule_text}（⚠️ 品牌收尾 **`{slogan_target}`** 念法铁律：「{slogan_pause}」之间的逗号**仅为约 0.1–0.2 秒极短轻气口小停顿**，吐字清楚，句间自然换气，不抢读、不吞字！）
5. **口播黑名单**：严禁 `中国台湾/图册/A货/溢价/评论区扣/工厂价/家人们/买到就是赚到/不仙图`。面积用完整单位，唯一事实是展厅近千平米。翡翠只讲强信任，用肯定句：不要质疑，不要反问，不要猜测，不要写问号。货源请说「缅甸源头翡翠」或直接说「源头翡翠」（原版原句如「全是缅甸源头，天然真翡翠」「全是产地直营批发价」「直营拿货仓」「源头工坊直出」）。品牌收尾必须带「{slogan_target}」。

================ 四、video_prompt 2.1 电影级纪实分镜与零穿帮完整结构 ================
每条 `video_prompt` 写成高密度导演脚本（建议 1600–2800 字），**第一行必须写明该条具体总时长与口播截止秒数**（格式：`【本条视频总时长：XX秒｜花花连续口播至XX.0秒】`），并严格包含：① 参考资产与声音总控（全程 `no music`，严格绑定单一精确音频标签 `{audio_ref_tag}` 100% 复刻花花本人音色，并明确写明「{slogan_pause}」逗号仅为 0.1–0.2 秒极短小停顿、绝不停顿过久）；② `【真实顾客探店纪实与 2.1 快切零穿帮规范】`（微单 35–50mm 手持纪实、三大光学融合铁律、禁降质词与嘴部否定词、翡翠起量满盘静止不自转且**每件品类按真实行业尺寸各有大小、绝不全盘一般大**（手镯必有真实圈口梯次、最小 50mm 圈口，涵盖 50–53mm 小圈口 / 54–58mm 常规款 / 59–62mm 大圈口；光滑无凹槽平安扣按 20–38mm 有大有小梯次陈列：20–24mm 秀气款 / 25–30mm 经典款 / 32–38mm 厚庄大扣；无隔断黑绒盘扁平观音笑佛 25–52mm 有大小差异；蛋面钻戒 7–16mm 错落饱满）、**品类色系与花色铁律（video_prompt 须用纯正向描写，不要把任何禁项词写进反向否定句里）**：手镯与平安扣均可带灵动飘花（飘蓝花、飘绿花，花色自然各异）及白冰、晴水、淡春彩、满绿、紫罗兰、粉紫、黄翡（手镯只呈现浅亮透润色系、不出现深黑发暗料）；雕刻件（观音/笑佛等）可用白冰/晴水/满绿/黄翡/紫罗兰，亦可少量点缀黑亮高档墨翠雕刻件；多色翡翠蛋面钻戒必须高度纯净起荧光、纯色匀净绝不飘花，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫六类温润显白纯色（video_prompt 中勿出现多色彩虹词、刺眼深红或深黑蛋面等反向字眼，避免视频模型反向出红出黑）、**手镯直接拍已戴好的一只纯玉闭环，手表与手镯不戴在同一腕，后弧被腕部自然遮住**、配角可正面同框，安静互动，只有花花发声、无字金色莲花袋）；③ 逐秒分镜 `镜头1（0-3.0秒）` ~ `镜头N（…-XX.0秒）`（每个镜头起止秒数严格对齐该条 `duration`）：
{timeline_header}
{voiceover_line_guide}
{SPEECH_SCRIPT}
{feedback_block}
{SOCIAL_BRIEF}
请严格按 JSON Schema 输出 `items`（长度必须正好为 {batch_size}，variant 字段严格依次为 [{variant_list_str}]，每条口播与分镜角度完全独立不雷同）。"""
    return prompt


def _compact_preview(market: str, locale: str, host: bool, variant: int) -> tuple[str, str, str, str]:
    """Short offline openings use one product and one observable selection detail."""
    if locale == "hk":
        place = "喺香港拾花集"
        action = "我幫你揀件" if host else "我自己揀件"
        details = ("先睇通透度", "要試戴先知", "先比下顏色", "要睇清尺寸")
    elif locale == "tw":
        place = "在台灣拾花集"
        action = "我幫妳挑選" if host else "我親自挑選"
        details = ("先看通透度", "要試戴看看", "先比比顏色", "再核對尺寸")
    else:
        place = f"在{market}拾花集"
        size = min(2, max(0, _count_spoken_chars(market) - 2))
        action = (("我帮你挑选", "我帮你挑", "帮你挑") if host else ("我亲自挑选", "我亲自挑", "我来挑"))[size]
        details = ("先看通透度", "要试戴看看", "先比比颜色", "再核对尺寸")
    products = ("手镯", "戒指", "吊坠", "手串", "耳饰") if locale == "zh" else ("手鐲", "戒指", "吊墜", "手串", "耳飾")
    group, product = divmod(variant - 1, len(products))
    return place + "，", action, "翡翠" + products[product] + "，", details[group % len(details)] + "。"


def build_fallback_sop_items(
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    *,
    auto_duration: bool = True,
    min_duration: int = 4,
    variant_start: int = 1,
    role_mode: str = "visitor",
) -> list[dict[str, Any]]:
    """Deterministic offline-safe showroom preview."""
    from showroom_copy.catalog import COPY

    examples = [shape for shape in COPY.values() if shape.get("enabled", True)]
    if not examples:
        raise ValueError("没有启用的展厅文案骨架")
    is_cantonese = is_cantonese_profile(profile)
    is_trad = profile.script_type == "繁體中文"
    slogan = "拾花集珠寶，拾花集裡，拾美好。" if is_trad else "拾花集珠宝，拾花集里，拾美好。"
    showroom_scene = f"{profile.showroom_location}拱顶展厅" if profile.showroom_location else "拱顶展厅参考场景"
    cta_pool = ["六六六", "八八八", "加一"]
    out: list[dict[str, Any]] = []

    if variant_start < 1 or role_mode not in {"host", "visitor"}:
        raise ValueError("预览序号须从 1 开始，身份须为 host 或 visitor")
    host = role_mode == "host"
    speaker_scene = "主理人身份在展厅帮助顾客挑货" if host else "访客身份在柜台外侧逛展分享"
    locale = "hk" if is_cantonese else "tw" if profile.id == "tw" else "zh"
    market = {"global": "海外", "tw": "台灣"}.get(profile.id, profile.name)
    capacity = spoken_limit(duration)

    for v in range(variant_start, variant_start + variants):
        cta = cta_pool[(v - 1) % len(cta_pool)]
        shape = examples[(v - 1) % len(examples)]
        angle_name = shape["name"]
        example = shape["examples"][locale]
        s1 = example[role_mode].replace("{地}", market)
        s3 = example["body"].replace("{款}", "手鐲" if is_trad else "手镯")
        if is_cantonese:
            s2 = "拾花集珠寶嘅香港展廳精緻好逛，揀啱圈口，仲可以逐隻試戴。"
            s4 = f"想睇新款畫冊，下面留言{cta}我發畀你！{slogan}"
        elif profile.id == "tw":
            s2 = f"拾花集珠寶的台灣展廳{SHIHUAJI_SHOWROOM_AREA}，適合慢慢試戴比較。"
            s4 = f"想看新款畫冊，底下留言{cta}我發妳！{slogan}"
        else:
            s2 = "在拾花集珠宝展厅里，挑到喜欢的款式，再核对尺寸，上手试一试。"
            s4 = f"想看新款画册，底下留言{cta}我发你！{slogan}"
        if profile.id == "th":
            s2 = f"来自缅甸源头的拾花集珠宝，在曼谷开了个{profile.showroom_area}的展厅！"
        if _count_spoken_chars(s1 + s2 + s3 + s4) > capacity:
            s4 = f"留言{cta}看畫冊。{slogan}" if is_trad else f"留言{cta}看画册。{slogan}"
        if _count_spoken_chars(s1 + s2 + s3 + s4) > capacity:
            s3 = "上手試戴，再看哪只更襯膚色。" if is_trad else "上手试戴，再看哪只更衬肤色。"
        if _count_spoken_chars(s1 + s2 + s3 + s4) > capacity:
            s2 = "自然光下看底子。" if not is_cantonese else "自然光下睇底子。"
            s3 = "上手試戴。" if is_trad else "上手试戴。"
            s4 = f"留言{cta}。{slogan}"
        if _count_spoken_chars(s1 + s2 + s3 + s4) > capacity:
            s4 = slogan
        if _count_spoken_chars(s1 + s2 + s3 + s4) > capacity:
            s1, s2, s3, s4 = _compact_preview(market, locale, host, v)
            if duration >= 7:
                s4 += slogan
        copy = s1 + s2 + s3 + s4
        if _count_spoken_chars(copy) > capacity:
            raise ValueError(f"{market}的完整预览口播无法放进 {duration} 秒，请延长时长。")
        item_dur = (
            estimate_copywriting_duration_sec(copy, min_duration=min_duration, max_duration=duration)
            if auto_duration
            else duration
        )
        speak_end = float(item_dur)
        total = _count_spoken_chars(copy)
        t1, t2, t3 = (
            round(speak_end * _count_spoken_chars(part) / total, 1)
            for part in (s1, s1 + s2, s1 + s2 + s3)
        )
        voice = _CANTONESE_VOICE_LOCK if is_cantonese else MANDARIN_VOICE
        voice_ctrl = (
            f"@音频3 严格锁定全片唯一说话人花花的真实音色。{voice}"
            "全片由花花独播，台词只念每镜引号内的原话，逗号停顿约 0.1–0.2 秒。全程无背景音乐（no music）。\n\n"
        )
        prompt = (
            f"{_duration_header(item_dur)}\n"
            f"@图片1 严格锁定女性主角花花的高清锐利五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅妆容（完全遵循 @图片1 原貌，不做服装或饰品改动）；"
            f"@图片2 严格锁定{showroom_scene}的空间格局与浅米白香槟金展柜；"
            f"{voice_ctrl}"
            f"【主题角度：{angle_name}｜展厅纪实与 2.1 快切零穿帮规范】\n"
            f"高端便携微单 35mm-50mm 真实手持随拍纪实质感，{ratio} 满屏构图无黑边、无字幕、无花字、无水印。花花全程以{speaker_scene}，与人群同画质同光影融为一体绝无贴图感；男顾客不背双肩包、室内不打伞；{BANGLE_WRISTS}{BANGLE_FORM}{BANGLE_TRAY}翡翠静止稳放，每类货品皆按真实佩戴尺寸有大有小绝不千篇一律一般大：手镯长阵有清晰圈口梯次（最小50mm圈口，涵盖50–53mm小圈口、54–58mm常规女款、59–62mm大圈口）；平安扣表面绝对光滑如镜无同心凹槽、正中极小针孔，且按20–38mm真实规格有大有小分排陈列（20–24mm秀气款、25–30mm经典女款、32–38mm大气厚庄款）；观音佛公25–52mm大小错落、均为背面平整扁平浅浮雕平躺于无隔断纯黑丝绒盘；手提袋仅印极简金色莲花徽标绝无英文字母。\n\n"
            f"{SHOT_STORYBOARD_HEADING}\n"
            f"镜头1（0-{t1}秒）：动态推进{profile.landmarks}，花花轻快转身回眸浅笑招手。\n"
            f"花花画外音：「{s1}」\n\n"
            f"镜头2（{t1}-{t2}秒）：广角快推 @图片2 拱顶大展厅，花花与华人顾客在长柜外欣赏天然翡翠，华人销售在柜内闭唇递盘，顾客微笑点头，镜头对焦花花正脸，只有花花开口讲解。\n"
            f"花花同步对白：「{s2}」\n\n"
            f"镜头3（{t2}-{t3}秒）：展柜远景切近景。近景俯拍整盘冰透白底飘花手镯，每只镯圈完整，彼此轮廓分明（主打灵动飘蓝花与飘绿花，搭配白冰/晴水/紫罗兰/粉紫/黄翡，最小50mm圈口，涵盖50–62mm大中小圈口）、浅米绒光滑无凹槽高冰平安扣（可带灵动飘蓝花与飘绿花，搭配白冰/晴水/满绿/紫罗兰/黄翡，20–38mm有大有小错落排布，涵盖20–24mm/25–30mm/32–38mm绝不一般大）、无隔断纯黑丝绒扁平浅浮雕观音笑佛等雕刻件（25–52mm各具适配尺寸，涵盖白冰/晴水/满绿/黄翡/紫罗兰及少量黑亮高档墨翠雕刻件）与多色高冰纯色天然翡翠蛋面钻戒（7–16mm大小错落，每枚蛋面必须高度纯净无瑕、纯色匀净绝不飘花，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫，温润显白真实天然翡翠质感，盘中翡翠全部静止绝不自转）；切到花花左腕已戴好一只纯玉飘花手镯，右腕保留手表。花花轻转左腕，镯身前弧清晰连续。\n"
            f"花花画外音：「{s3}」\n\n"
            f"镜头4（{t3}-{speak_end}秒）：{CATALOG_SPREAD}切回 @图片2 纯净虚化展厅背景。\n"
            f"花花画外音：「{s4}」"
        )
        out.append(
            {
                "region": profile.name,
                "variant": v,
                "duration": item_dur,
                "title": f"{profile.name}·{angle_name} #{v}",
                "hook": first_sentence(copy),
                "role_mode": role_mode,
                "copywriting": copy,
                "social_copy": "",  # Local fallback is built against the delivered captions.
                "video_prompt": prompt,
            }
        )
    return out


# =============================================================================
# 7. Protagonist Wardrobe (花花衣柜：每条视频自动顺序轮换或随机切换一套衣服)
# =============================================================================

WARDROBE_MODES: tuple[str, ...] = ("sequential", "random")
DEFAULT_WARDROBE_MODE: str = "sequential"


def normalize_wardrobe_mode(mode: str | None) -> str:
    raw = str(mode or "").strip().lower()
    if raw in {"random", "rand", "shuffle", "随机", "随机穿搭"}:
        return "random"
    return DEFAULT_WARDROBE_MODE


def normalize_wardrobe_items(
    raw_wardrobe: list[Any] | None,
    fallback_protagonist_path: str = "",
    *,
    require_existing: bool = True,
) -> list[dict[str, str]]:
    """Normalize protagonist wardrobe entries into validated `[{id, name, path}]` dicts."""
    normalized: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    ratings = load_ratings()
    for idx, entry in enumerate(raw_wardrobe or [], start=1):
        if isinstance(entry, dict):
            path_str = str(entry.get("path") or "").strip()
            raw_id = str(entry.get("id") or "").strip()
            raw_name = str(entry.get("name") or "").strip()
        elif isinstance(entry, str):
            path_str = entry.strip()
            raw_id = ""
            raw_name = ""
        else:
            continue
        if not path_str:
            continue
        p = Path(path_str)
        if require_existing and not p.is_file():
            continue
        rating = rating_for_path(p, ratings)
        weight = recommendation_weight(rating)
        if weight == 0:
            continue
        oid = raw_id or f"outfit_{idx:02d}"
        if oid in seen_ids:
            oid = f"{oid}_{idx}"
        seen_ids.add(oid)
        name = raw_name or p.stem or f"穿搭 {idx}"
        item = {"id": oid, "name": name, "path": str(p)}
        if rating:
            item["recommendation_weight"] = str(weight)
        normalized.append(item)

    if not normalized:
        fb = str(fallback_protagonist_path or "").strip()
        if fb and recommendation_weight(rating_for_path(fb, ratings)) > 0:
            fb_path = Path(fb)
            if not require_existing or fb_path.is_file():
                normalized.append(
                    {
                        "id": "outfit_default",
                        "name": fb_path.stem or "默认穿搭",
                        "path": str(fb_path),
                    }
                )
    return normalized


def select_wardrobe_outfits(
    outfits: list[dict[str, str]],
    count: int,
    mode: str = DEFAULT_WARDROBE_MODE,
    *,
    start_index: int = 0,
    rng: random.Random | None = None,
) -> list[dict[str, str]]:
    """
    Pick one protagonist outfit per video job from `outfits`:
      - sequential: cycles in wardrobe order starting from `start_index`
      - random: balanced shuffled-deck sampling with zero consecutive repeats when len(outfits) >= 2
    """
    outfits = [outfit for outfit in outfits if outfit.get("recommendation_weight") != "0"]
    n = len(outfits)
    if n == 0 or count <= 0:
        return []
    if n == 1:
        return [dict(outfits[0]) for _ in range(count)]

    normal = [outfit for outfit in outfits if outfit.get("recommendation_weight") == "3"]
    mixed = 0 < len(normal) < n
    eff_mode = normalize_wardrobe_mode(mode)
    if eff_mode == "sequential":
        cycle = outfits + normal + normal if mixed else outfits
        base = int(start_index) % len(cycle)
        return [dict(cycle[(base + i) % len(cycle)]) for i in range(count)]

    gen = rng if rng is not None else random.Random()
    if mixed:
        weights = [3 if outfit.get("recommendation_weight") == "3" else 1 for outfit in outfits]
        return [dict(outfit) for outfit in gen.choices(outfits, weights, k=count)]
    picked: list[dict[str, str]] = []
    bag: list[int] = []
    prev_idx: int | None = None
    for _ in range(count):
        if not bag:
            bag = list(range(n))
            gen.shuffle(bag)
            if prev_idx is not None and bag[0] == prev_idx:
                swap_pos = gen.randrange(1, n)
                bag[0], bag[swap_pos] = bag[swap_pos], bag[0]
        cur_idx = bag.pop(0)
        prev_idx = cur_idx
        picked.append(dict(outfits[cur_idx]))
    return picked


def build_wardrobe_tryon_prompt(
    *,
    has_garment_image: bool,
    outfit_desc: str = "",
    extra_prompt: str = "",
    ratio: str = "16:9",
    keep_emerald_pendant: bool = True,
    accessory_slots: tuple[str, ...] = (),
    has_bangle_reference: bool = False,
) -> str:
    """
    Build a surgical in-place image-editing try-on prompt that locks @图片1's exact face pixels,
    multi-view layout, pose, and clean background while swapping ONLY the garment.
    """
    if accessory_slots:
        labels = {
            "garments": "目标服装", "hairstyles": "目标发型", "jewelry": "目标首饰",
            "watches": "目标手表", "shoes": "目标鞋子",
        }
        slots = (("garments",) if has_garment_image else ()) + accessory_slots
        bindings = ["@图片1 为主人公花花的身份与五官锚点"]
        bindings.extend(f"@图片{idx} 为{labels[slot]}" for idx, slot in enumerate(slots, start=2))
        edits = ["严格锁定 @图片1 的同一张脸、五官与妆容，按各参考图准确替换所选单品。"]
        if outfit_desc.strip():
            edits.append(f"穿搭说明：{outfit_desc.strip()}。")
        if keep_emerald_pendant and "jewelry" not in accessory_slots:
            edits.append("保留 @图片1 原有的翡翠吊坠、耳饰与戒指。")
        edits.append("保留未指定的服饰、发型及原有多视图排版、姿势、背景和光线。")
        if has_garment_image:
            edits.append("服装面料必须经高温蒸汽精熨般平整顺滑、挺括垂坠，自动抚平参考衣图上的胸腰拉扯折痕、压痕与杂乱褶皱，绝不照搬原图皱褶。")
        if extra_prompt.strip():
            edits.append(f"补充要求：{extra_prompt.strip()}。")
        edits.append("单手腕最多一只翡翠手镯，绝不与手表叠戴在同一只手腕。")
        if "watches" in accessory_slots:
            prefix = "" if has_bangle_reference else "如画面中有翡翠手镯，"
            edits.append(f"{prefix}手表戴在右手腕、翡翠手镯单独戴在左手腕，单腕绝不叠戴。")
        return "；".join(bindings) + "。" + "".join(edits)

    pendant_clause = (
        "完整保留 @图片1 人物颈间原有的满绿翡翠吊坠、耳饰与戒指，双腕保持干净不戴腕表（避免后续视频试戴翡翠手镯时手表与手镯同腕磕碰伤玉），"
        if keep_emerald_pendant
        else ""
    )
    desc_clean = outfit_desc.strip()
    extra_clean = extra_prompt.strip()

    if has_garment_image:
        garment_part = (
            "仅将 @图片1 中所有角度视图里人物身上的衣服，精准替换为 @图片2 展示的同款服装"
            "（严格还原 @图片2 的服装款式、领口、袖长、剪裁版型与颜色花纹，但面料必须像经过高温蒸汽精熨的高定成衣一样平整顺滑、挺括垂坠，"
            "自动抚平 @图片2 参考衣图上的任何胸腰拉扯折痕、压痕与杂乱褶皱，绝不照搬原图皱褶，干净贴合 @图片1 原人物的肩颈腰臀身形与站姿动作）"
        )
        if desc_clean:
            garment_part += f"，并按说明「{desc_clean}」微调细节"
    else:
        style_text = desc_clean or "温润优雅的浅香槟米白新中式真丝连衣裙"
        garment_part = (
            f"仅将 @图片1 中所有角度视图里人物身上的衣服，精准替换为：{style_text}"
            "（高定级立体剪裁合身、面料平整挺括无杂乱褶皱、柔滑垂坠自然贴合原人物身形与动作）"
        )

    extra_part = f"补充要求：{extra_clean}。" if extra_clean else ""
    framing_label = "横屏构图" if ratio in {"16:9", "21:9", "3:2", "4:3"} else "构图"
    return (
        f"基于 @图片1 进行严格保人脸的局部换装编辑（非重新生成新人物）："
        f"100% 像素级锁定 @图片1 中女性主角的真实五官与人脸特征"
        f"（眉形、眼型、鼻梁、唇形、颧骨与下颌脸型轮廓、妆容、神态表情、头部朝向、发型发流、"
        f"真实肤质与身材比例必须与 @图片1 完全一致，严禁美颜瘦脸、严禁换脸或改动任何面部细节）；"
        f"{pendant_clause}{garment_part}。"
        f"严格保持 @图片1 原有的 {ratio} {framing_label}、多视图排版布局（包括左侧半身特写与右侧全身正/侧/背面三视图）、"
        f"人物位置比例、站姿手势、柔和棚拍光线以及原图干净背景完全不变，严禁更换为其他场景背景，"
        f"除衣服区域外其余画面与原图保持高度一致，无文字无水印。{extra_part}"
    )


# Narrative library and freshness memory (Studio workspace)
SKELETON_LIBRARY_PATH = Path(__file__).resolve().parent.parent / "assets_library" / "skeletons.json"
ACT2_PROOF_LIBRARY_PATH = Path(__file__).resolve().parent.parent / "assets_library" / "act2_proofs.json"
SKELETON_COPY_FIELDS = ("guest_copy", "pivot_line", "spokesperson_copy")
_SKELETON_HISTORY_FIELDS = (
    "skeleton_id", "family", "pivot_device", "region", "persona", "scene",
    "trigger", "evidence", "opening_first16", "created_at",
)


def _validate_act2_proof_library(payload: dict[str, Any]) -> dict[str, Any]:
    def require(condition: bool, field: str) -> None:
        if not condition:
            raise ValueError(f"第二段实力背书库字段无效：{field}")

    def is_text(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    require(isinstance(payload, dict) and payload.get("version") == "1.0", "version")
    families_raw = payload.get("families")
    require(isinstance(families_raw, list) and bool(families_raw), "families")
    family_ids = {f.get("id") for f in families_raw if isinstance(f, dict) and is_text(f.get("id"))}
    require(bool(family_ids), "families.id")
    proofs_raw = payload.get("proofs")
    require(isinstance(proofs_raw, list) and bool(proofs_raw), "proofs")
    seen: set[str] = set()
    for item in proofs_raw:
        require(isinstance(item, dict), "proofs 项")
        pid = item.get("id")
        require(is_text(pid) and bool(re.fullmatch(r"P(?:0[1-9]|[1-9][0-9]+)", pid)), "id")
        require(pid not in seen, f"{pid}.id 重复")
        seen.add(pid)
        for key in ("name", "shortTag", "family", "proofAngle", "talkingHint"):
            require(is_text(item.get(key)), f"{pid}.{key}")
        require(item["family"] in family_ids, f"{pid}.family")
        for key in ("enabled", "requiresShowroom"):
            require(type(item.get(key)) is bool, f"{pid}.{key}")
        claims = item.get("keyClaims")
        require(isinstance(claims, list) and bool(claims) and all(is_text(c) for c in claims), f"{pid}.keyClaims")
    return payload


def load_act2_proof_library(workspace_dir: Path | None = None) -> dict[str, Any]:
    local = skeleton_workspace(workspace_dir) / "act2_proofs.json"
    builtin: dict[str, Any] | None = None
    if ACT2_PROOF_LIBRARY_PATH.is_file():
        try:
            builtin = _validate_act2_proof_library(json.loads(ACT2_PROOF_LIBRARY_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            builtin = None
    if local.is_file():
        try:
            local_lib = _validate_act2_proof_library(json.loads(local.read_text(encoding="utf-8")))
            if builtin is None or local.stat().st_mtime > ACT2_PROOF_LIBRARY_PATH.stat().st_mtime:
                return local_lib
        except (OSError, ValueError):
            pass
    if builtin is not None:
        return builtin
    return _validate_act2_proof_library(json.loads(ACT2_PROOF_LIBRARY_PATH.read_text(encoding="utf-8")))


def select_act2_proofs_for_batch(
    proofs: list[dict[str, Any]],
    region_ids: list[str],
    mode: str = "random",
    *,
    start_index: int = 0,
    last_used_family: str = "",
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    enabled = [dict(p) for p in proofs if isinstance(p, dict) and p.get("enabled", True)]
    if not enabled or not region_ids:
        return []
    rng = rng if rng is not None else random.Random()
    chosen: list[dict[str, Any]] = []
    uses: Counter[str] = Counter()
    prev_family = last_used_family

    # Both perspectives can show a local showroom in every market.
    eligible = enabled
    for slot_idx in range(len(region_ids)):
        if normalize_skeleton_mode(mode) == "sequential":
            pick = eligible[(start_index + slot_idx) % len(eligible)]
        else:
            min_uses = min(uses[p["id"]] for p in eligible)
            fam_remaining = Counter(p["family"] for p in eligible if uses[p["id"]] == min_uses)
            shuffled = rng.sample(eligible, len(eligible))
            shuffled.sort(
                key=lambda p: (uses[p["id"]], 1 if p["family"] == prev_family else 0, -fam_remaining[p["family"]]),
            )
            pick = shuffled[0]
        uses[pick["id"]] += 1
        prev_family = pick["family"]
        chosen.append(dict(pick))
    return chosen


def skeleton_workspace(workspace_dir: Path | None = None) -> Path:
    if workspace_dir is not None:
        return Path(workspace_dir)
    override = os.environ.get("FVIDEO_WORKSPACE", "").strip()
    return Path(override) if override else SKELETON_LIBRARY_PATH.parent.parent / "workspace" / "fvideo_app"


def normalize_skeleton_mode(mode: str | None) -> str:
    return "sequential" if str(mode).strip().lower() == "sequential" else "random"


def normalize_skeleton_items(
    raw_skeletons: list[Any] | None, *, only_enabled: bool = True
) -> list[dict[str, Any]]:
    items = []
    seen = set()
    for raw in raw_skeletons or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        item["id"] = str(item.get("id") or "").strip().upper()
        item["enabled"] = item.get("enabled", True)
        if not item["id"] or item["id"] in seen:
            continue
        seen.add(item["id"])
        if item["enabled"] or not only_enabled:
            items.append(item)
    return items


def _validate_skeleton_library(payload: dict[str, Any]) -> dict[str, Any]:
    def require(condition: bool, field: str) -> None:
        if not condition:
            raise ValueError(f"骨架库字段无效：{field}")

    def is_text(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def is_text_list(value: Any) -> bool:
        return isinstance(value, list) and all(is_text(part) for part in value)

    require(isinstance(payload, dict) and payload.get("version") == "2.0", "version")
    for key in ("structure", "thinkingProtocol", "variationAxes", "ctaIntents", "visualSplit"):
        require(isinstance(payload.get(key), dict) and bool(payload[key]), key)
    require(payload["structure"].get("id") == "guest_then_spokesperson", "structure.id")
    for key in ("families", "pivotDevices"):
        require(isinstance(payload.get(key), list) and bool(payload[key]), key)
        require(all(isinstance(v, dict) and all(is_text(v.get(k)) for k in ("id", "name", "logic"))
                    for v in payload[key]), key)
        require(len({v["id"] for v in payload[key]}) == len(payload[key]), key)
    for key in ("trustLevers", "guestSegmentForbiddenSignals"):
        require(is_text_list(payload.get(key)) and bool(payload[key]), key)
    require(is_text_list(payload.get("forbiddenClauses")), "forbiddenClauses")
    require(isinstance(payload.get("skeletons"), list) and bool(payload["skeletons"]), "skeletons")
    require(payload.get("mode", "random") in ("random", "sequential"), "mode")
    index = payload.get("nextSequentialIndex", 0)
    require(type(index) is int and index >= 0, "nextSequentialIndex")
    next_custom = payload.get("nextCustomSkeletonNumber", 16)
    require(type(next_custom) is int and next_custom >= 16, "nextCustomSkeletonNumber")

    families = {v["id"] for v in payload["families"]}
    pivot_ids = {v["id"] for v in payload["pivotDevices"]}
    seen = set()
    for item in payload["skeletons"]:
        require(isinstance(item, dict), "skeletons 项")
        ident = item.get("id")
        require(is_text(ident) and bool(re.fullmatch(r"S(?:0[1-9]|[1-9][0-9]+)", ident)), "id")
        require(ident not in seen, f"{ident}.id 重复")
        seen.add(ident)
        for key in ("name", "shortTag", "family", "mechanism"):
            require(is_text(item.get(key)), f"{ident}.{key}")
        require(item["family"] in families, f"{ident}.family")
        require(item.get("brandRevealPolicy") in ("early", "pivot", "either"), f"{ident}.brandRevealPolicy")
        for key in ("enabled", "allowSuperCodename"):
            require(type(item.get(key)) is bool, f"{ident}.{key}")
        require("openingExamples" not in item, f"{ident}.openingExamples")
        require(item.get("structure", "guest_then_spokesperson") == "guest_then_spokesperson", f"{ident}.structure")
        for key, fields in (
            ("guestLogic", ("motive", "tension", "evidence", "emotionArc")),
            ("pivotLogic", ("turningReason",)),
            ("spokespersonLogic", ("promise",)),
        ):
            section = item.get(key)
            require(isinstance(section, dict) and all(is_text(section.get(field)) for field in fields),
                    f"{ident}.{key}")
        for key, values, allowed in (
            ("preferredDevices", item["pivotLogic"].get("preferredDevices"), pivot_ids),
            ("ctaIntent", item["spokespersonLogic"].get("ctaIntent"), payload["ctaIntents"]),
            ("preferredTrustLevers", item["spokespersonLogic"].get("preferredTrustLevers"), None),
            ("generatorQuestions", item.get("generatorQuestions"), None),
        ):
            require(is_text_list(values) and bool(values), f"{ident}.{key}")
            require(allowed is None or all(v in allowed for v in values), f"{ident}.{key}")
        for key in ("antiPatterns", "referenceOriginals"):
            require(is_text_list(item.get(key, [])), f"{ident}.{key}")
        market_fit = item.get("marketFit", {})
        require(isinstance(market_fit, dict) and is_text_list(market_fit.get("avoid", [])), f"{ident}.marketFit")
        params = item.get("params", {})
        require(isinstance(params, dict) and is_text_list(params.get("focusCategory", [])), f"{ident}.params")
        visual_split = item.get("visualSplit", {})
        require(isinstance(visual_split, dict) and all(is_text(v) for v in visual_split.values()),
                f"{ident}.visualSplit")

    result = dict(payload, mode=normalize_skeleton_mode(payload.get("mode")))
    enabled_count = len(normalize_skeleton_items(result["skeletons"]))
    result["nextSequentialIndex"] = index % enabled_count if enabled_count else 0
    return result


def load_skeleton_library(workspace_dir: Path | None = None) -> dict[str, Any]:
    local = skeleton_workspace(workspace_dir) / "skeletons.json"
    builtin: dict[str, Any] | None = None
    if SKELETON_LIBRARY_PATH.is_file():
        try:
            builtin = _validate_skeleton_library(json.loads(SKELETON_LIBRARY_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            builtin = None
    if local.is_file():
        try:
            local_lib = _validate_skeleton_library(json.loads(local.read_text(encoding="utf-8")))
            builtin_rev = int(builtin.get("catalogRevision", 0)) if builtin is not None else 0
            local_rev = int(local_lib.get("catalogRevision", 0))
            if builtin is not None and builtin_rev > local_rev:
                # Official catalog upgraded (e.g. legacy 50 -> rev 5 26-template -> rev 6 32-template catalog):
                # replace stale built-in templates while preserving user's mode, custom themes/subThemes, & custom templates.
                if local_rev < 3:
                    custom_threshold = 51
                elif local_rev == 3:
                    custom_threshold = 21
                elif local_rev in (4, 5):
                    custom_threshold = 27
                elif local_rev == 6:
                    custom_threshold = 33
                else:
                    custom_threshold = int(builtin.get("nextCustomSkeletonNumber", 35))
                builtin_ids = {s["id"] for s in builtin["skeletons"]}
                next_free = int(builtin.get("nextCustomSkeletonNumber", 35))
                user_customs = []
                for s in local_lib["skeletons"]:
                    num = int(s["id"][1:]) if s["id"][1:].isdigit() else 0
                    if num >= custom_threshold:
                        item = dict(s)
                        if item["id"] in builtin_ids:
                            while f"S{next_free:02d}" in builtin_ids:
                                next_free += 1
                            item["id"] = f"S{next_free:02d}"
                            next_free += 1
                        builtin_ids.add(item["id"])
                        user_customs.append(item)
                upgraded = dict(builtin)
                upgraded["mode"] = normalize_skeleton_mode(local_lib.get("mode"))
                if local_rev == 7:
                    enabled_by_id = {s["id"]: s.get("enabled", True) for s in local_lib["skeletons"]}
                    upgraded["skeletons"] = [
                        dict(s, enabled=enabled_by_id.get(s["id"], s.get("enabled", True))) for s in builtin["skeletons"]
                    ]
                    upgraded["nextSequentialIndex"] = local_lib["nextSequentialIndex"]
                builtin_theme_ids = {t["id"] for t in (builtin.get("themes") or []) if isinstance(t, dict)}
                extra_themes = [t for t in (local_lib.get("themes") or []) if isinstance(t, dict) and t.get("id") not in builtin_theme_ids]
                if extra_themes:
                    upgraded["themes"] = list(builtin.get("themes") or []) + extra_themes
                builtin_sub_ids = {st["id"] for st in (builtin.get("subThemes") or []) if isinstance(st, dict)}
                extra_subs = [st for st in (local_lib.get("subThemes") or []) if isinstance(st, dict) and st.get("id") not in builtin_sub_ids]
                if extra_subs:
                    upgraded["subThemes"] = list(builtin.get("subThemes") or []) + extra_subs
                if user_customs:
                    upgraded["skeletons"] = list(upgraded["skeletons"]) + user_customs
                    max_num = max(int(s["id"][1:]) for s in upgraded["skeletons"] if s["id"][1:].isdigit())
                    upgraded["nextCustomSkeletonNumber"] = max(int(builtin.get("nextCustomSkeletonNumber", 33)), max_num + 1)
                return _validate_skeleton_library(upgraded)
            if builtin is None or local.stat().st_mtime > SKELETON_LIBRARY_PATH.stat().st_mtime:
                if builtin is not None:
                    # Auto-merge newly shipped official skeletons and adFormat metadata within same catalogRevision.
                    local_ids = {s["id"] for s in local_lib["skeletons"]}
                    builtin_by_id = {s["id"]: s for s in builtin["skeletons"]}
                    missing = [s for s in builtin["skeletons"] if s["id"] not in local_ids]
                    needs_fmt = (
                        bool(builtin.get("adFormats")) and not local_lib.get("adFormats")
                    ) or any(
                        (not s.get("adFormat") and s["id"] in builtin_by_id and builtin_by_id[s["id"]].get("adFormat"))
                        or (
                            s["id"] in builtin_by_id
                            and isinstance((builtin_by_id[s["id"]].get("marketFit") or {}).get("poolNotes"), dict)
                            and not (s.get("marketFit") or {}).get("poolNotes")
                        )
                        for s in local_lib["skeletons"]
                    )
                    if missing or needs_fmt:
                        merged = dict(local_lib)
                        if builtin.get("adFormats") and not merged.get("adFormats"):
                            merged["adFormats"] = builtin["adFormats"]
                        merged_skeletons: list[dict[str, Any]] = []
                        for s in local_lib["skeletons"]:
                            item = dict(s)
                            ref = builtin_by_id.get(s["id"])
                            if ref:
                                if not item.get("adFormat") and ref.get("adFormat"):
                                    item["adFormat"] = ref["adFormat"]
                                ref_notes = (ref.get("marketFit") or {}).get("poolNotes")
                                if isinstance(ref_notes, dict) and not (item.get("marketFit") or {}).get("poolNotes"):
                                    mf = dict(item.get("marketFit") or {})
                                    mf["poolNotes"] = dict(ref_notes)
                                    item["marketFit"] = mf
                            merged_skeletons.append(item)
                        merged["skeletons"] = merged_skeletons + missing
                        merged["nextCustomSkeletonNumber"] = max(
                            int(local_lib.get("nextCustomSkeletonNumber", 21)),
                            int(builtin.get("nextCustomSkeletonNumber", 21)),
                        )
                        return _validate_skeleton_library(merged)
                return local_lib
        except (OSError, ValueError):
            pass
    if builtin is not None:
        return builtin
    return _validate_skeleton_library(json.loads(SKELETON_LIBRARY_PATH.read_text(encoding="utf-8")))


@contextmanager
def _skeleton_file_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write_skeleton_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _sync_skeleton_defaults(workspace: Path, mode: str, next_index: int, *, mode_changed: bool = False) -> None:
    path = workspace / "left_panel_defaults.json"
    try:
        defaults = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(defaults, dict) and (mode_changed or defaults.get("skeleton_mode") == mode):
        defaults.update(skeleton_mode=mode, skeleton_start_index=next_index)
        _write_skeleton_json(path, defaults)


def save_skeleton_library(payload: dict[str, Any], workspace_dir: Path | None = None) -> dict[str, Any]:
    validated = _validate_skeleton_library(payload)
    workspace = skeleton_workspace(workspace_dir)
    with _skeleton_file_lock(workspace / ".skeleton_library.lock"):
        _write_skeleton_json(SKELETON_LIBRARY_PATH, validated)
        _write_skeleton_json(workspace / "skeletons.json", validated)
        _sync_skeleton_defaults(workspace, validated["mode"], validated["nextSequentialIndex"], mode_changed=True)
    return validated


def resolve_skeleton_pool(library: dict[str, Any], pool: list[Any] | None) -> list[dict[str, Any]] | None:
    if pool is None:
        return None
    by_id = {skeleton["id"]: skeleton for skeleton in library["skeletons"]}
    selected = []
    for entry in pool:
        if isinstance(entry, str):
            ident = entry.strip().upper()
            if ident not in by_id:
                raise ValueError(f"未知叙事骨架：{ident}")
            selected.append(by_id[ident])
        elif isinstance(entry, dict):
            ident = str(entry.get("id") or "").strip().upper()
            selected.append({**by_id.get(ident, {}), **entry, "id": ident})
        else:
            raise ValueError("skeleton_pool 须包含骨架编号或对象")
    return _validate_skeleton_library(dict(library, skeletons=selected))["skeletons"]


def reserve_skeletons_for_batch(
    library: dict[str, Any],
    skeletons: list[dict[str, Any]],
    region_ids: list[str],
    mode: str,
    start_index: int | None,
    workspace_dir: Path,
) -> tuple[list[dict[str, Any]], int]:
    if mode != "sequential":
        return _select_skeletons_for_regions(skeletons, region_ids, mode, start_index=start_index or 0)
    with _skeleton_file_lock(workspace_dir / ".skeleton_library.lock"):
        current = load_skeleton_library(workspace_dir)
        picked, next_index = _select_skeletons_for_regions(
            skeletons, region_ids, mode,
            start_index=current["nextSequentialIndex"] if start_index is None else start_index,
        )
        if current["skeletons"] == library["skeletons"] and skeletons == library["skeletons"]:
            current["nextSequentialIndex"] = next_index
            _write_skeleton_json(workspace_dir / "skeletons.json", current)
            _sync_skeleton_defaults(workspace_dir, mode, next_index)
        return picked, next_index


def select_skeletons_for_batch(
    skeletons: list[dict[str, Any]],
    count: int,
    mode: str = "random",
    *,
    start_index: int = 0,
    region_id: str = "",
    last_used_family: str = "",
    last_used_pivot: str = "",
    rng: random.Random | None = None,
) -> tuple[list[dict[str, Any]], int]:
    return _select_skeletons_for_regions(
        skeletons, [region_id] * count, mode, start_index=start_index,
        last_used_family=last_used_family, last_used_pivot=last_used_pivot, rng=rng,
    )


def _select_skeletons_for_regions(
    skeletons: list[dict[str, Any]],
    region_ids: list[str],
    mode: str,
    *,
    start_index: int = 0,
    last_used_family: str = "",
    last_used_pivot: str = "",
    rng: random.Random | None = None,
) -> tuple[list[dict[str, Any]], int]:
    enabled = normalize_skeleton_items(skeletons)
    if not enabled:
        return [], 0
    index = start_index % len(enabled)
    if not region_ids:
        return [], index
    rng = rng if rng is not None else random.Random()
    pools = [
        [sk for sk in enabled if region not in sk.get("marketFit", {}).get("avoid", [])] or enabled
        for region in region_ids
    ]

    def devices(sk: dict[str, Any]) -> list[str]:
        return sk["pivotLogic"]["preferredDevices"]

    chosen: list[tuple[dict[str, Any], str]] = []
    if normalize_skeleton_mode(mode) == "sequential":
        prior = last_used_pivot
        for offset, region in enumerate(region_ids):
            sk = dict(enabled[(index + offset) % len(enabled)])
            fit = sk.get("marketFit", {})
            if region in fit.get("avoid", []) and pools[offset] is not enabled:
                sk["market_fit_note"] = fit.get("note") or f"{sk['name']}与 {region} 的默认市场适配不同"
            prior = next((device for device in devices(sk) if device != prior), devices(sk)[0])
            chosen.append((sk, prior))
        index = (index + len(region_ids)) % len(enabled)
    else:
        n_slots = len(region_ids)
        cap = 1 if n_slots <= 3 else (n_slots * 3 // 10)
        shuffled = [rng.sample(pool, len(pool)) for pool in pools]
        uses: Counter[str] = Counter()
        fmt_uses: Counter[str] = Counter()
        unique_pool = {sk["id"]: sk for pool in pools for sk in pool}
        unique_prefix = len(unique_pool)
        fam_remaining: Counter[str] = Counter(sk["family"] for sk in unique_pool.values())
        diversify_formats = n_slots <= 18

        def search(position: int, family: str, pivot: str, special: int) -> bool:
            nonlocal remaining
            if position == len(region_ids):
                return True
            remaining -= 1
            if remaining < 0:
                return False
            candidates = sorted(
                shuffled[position],
                key=lambda sk: (
                    uses[sk["id"]],
                    fmt_uses[str(sk.get("adFormat") or "guest_story")] if diversify_formats else 0,
                    -fam_remaining[sk["family"]] if unique_only else 0,
                ),
            )
            for sk in candidates:
                if sk["family"] == family or (special >= cap and sk.get("allowSuperCodename")):
                    continue
                if uses[sk["id"]] and position < unique_prefix and unique_only:
                    continue
                for device in devices(sk):
                    if device == pivot:
                        continue
                    was_unused = uses[sk["id"]] == 0
                    fmt_key = str(sk.get("adFormat") or "guest_story")
                    uses[sk["id"]] += 1
                    fmt_uses[fmt_key] += 1
                    if was_unused:
                        fam_remaining[sk["family"]] -= 1
                    chosen.append((sk, device))
                    if search(position + 1, sk["family"], device, special + bool(sk.get("allowSuperCodename"))):
                        return True
                    chosen.pop()
                    uses[sk["id"]] -= 1
                    fmt_uses[fmt_key] -= 1
                    if was_unused:
                        fam_remaining[sk["family"]] += 1
                    if remaining < 0:
                        return False
            return False

        # Reuse items only when the enabled, market-compatible pool cannot fill the
        # batch uniquely under the adjacency rules and the codename quota.
        for unique_only in (True, False):
            remaining = max(3000, len(region_ids) * 30)
            if search(0, last_used_family, last_used_pivot, 0):
                break
        else:
            raise ValueError("随机抽签无法满足家族、转身手法交替或超级代号配额，请调整启用项或使用顺序轮换")

    focuses: Counter[str] = Counter()
    picked = []
    for sk, pivot in chosen:
        result = dict(sk, assigned_pivot_device=pivot)
        categories = sk.get("params", {}).get("focusCategory", [])
        if categories:
            focus_index = focuses[sk["id"]]
            if focus_index == 0 and mode == "random":
                focus_index = rng.randrange(len(categories))
            result["focus_category"] = categories[focus_index % len(categories)]
            focuses[sk["id"]] = focus_index + 1
        picked.append(result)
    try:
        act2_proofs = load_act2_proof_library()["proofs"]
    except (OSError, ValueError):
        act2_proofs = []
    if act2_proofs and picked:
        assigned_proofs = select_act2_proofs_for_batch(
            act2_proofs,
            region_ids,
            mode=mode,
            start_index=start_index,
            rng=rng,
        )
        for item, proof in zip(picked, assigned_proofs, strict=False):
            if not item.get("assigned_act2_proof"):
                item["assigned_act2_proof"] = proof
    return picked, index


def _read_skeleton_history(path: Path) -> Iterator[dict[str, Any]]:
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    yield item
    except FileNotFoundError:
        return


class SkeletonHistoryStore:
    def __init__(self, workspace_dir: Path | None = None) -> None:
        self.path = skeleton_workspace(workspace_dir) / "skeleton_history.jsonl"

    def append(self, record: dict[str, Any]) -> None:
        entry = {field: record.get(field, "") for field in _SKELETON_HISTORY_FIELDS}
        entry["created_at"] = entry["created_at"] or datetime.now(UTC).isoformat()
        record_id = record.get("record_id")
        if record_id:
            entry["record_id"] = record_id
        with _skeleton_file_lock(self.path.with_suffix(".lock")):
            if record_id and any(row.get("record_id") == record_id for row in _read_skeleton_history(self.path)):
                return
            with self.path.open("a+b") as stream:
                if stream.tell():
                    stream.seek(-1, os.SEEK_END)
                    if stream.read(1) != b"\n":
                        stream.write(b"\n")
                stream.write((json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))

    def recent(self, skeleton_id: str, *, limit: int = 8) -> list[dict[str, Any]]:
        result = deque(
            (row for row in _read_skeleton_history(self.path) if row.get("skeleton_id") == skeleton_id),
            maxlen=max(0, limit),
        )
        return list(reversed(result))


def append_skeleton_history(record: dict[str, Any], workspace_dir: Path | None = None) -> None:
    SkeletonHistoryStore(workspace_dir).append(record)


def load_recent_skeleton_history(
    skeleton_id: str, *, limit: int = 8, workspace_dir: Path | None = None
) -> list[dict[str, Any]]:
    return SkeletonHistoryStore(workspace_dir).recent(skeleton_id, limit=limit)


_STAGE1_BRIEF_TEXT_FIELDS = (
    "persona", "scene", "trigger", "tension", "evidence", "emotion_arc", "turning_reason", "promise",
)
_STAGE1_TEXT_FIELDS = (
    "title", "copywriting", "hook", *SKELETON_COPY_FIELDS, "cta_keyword", "english_copywriting", "social_copy",
)
STAGE1_COPY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [*_STAGE1_TEXT_FIELDS, "duration"],
    "properties": {
        **{key: {"type": "string", "minLength": 1} for key in _STAGE1_TEXT_FIELDS},
        "duration": {"type": "integer", "minimum": 4},
    },
}
NARRATIVE_TOPIC_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "creative_brief"],
    "properties": {
        "title": STAGE1_COPY_SCHEMA["properties"]["title"],
        "creative_brief": {
            "type": "object",
            "additionalProperties": False,
            "required": [*_STAGE1_BRIEF_TEXT_FIELDS, "trust_levers", "cta_intent", "local_cues"],
            "properties": {
                **{key: {"type": "string", "minLength": 1} for key in (*_STAGE1_BRIEF_TEXT_FIELDS, "cta_intent")},
                "trust_levers": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string"}},
                "local_cues": {"type": "array", "minItems": 1, "items": {"type": "string"}},
            },
        },
    },
}
NARRATIVE_COPY_SCHEMA = {
    **STAGE1_COPY_SCHEMA,
    "required": [key for key in STAGE1_COPY_SCHEMA["required"] if key not in NARRATIVE_TOPIC_SCHEMA["required"]],
    "properties": {
        key: schema for key, schema in STAGE1_COPY_SCHEMA["properties"].items()
        if key not in NARRATIVE_TOPIC_SCHEMA["properties"]
    },
}
STAGE2_STORYBOARD_SCHEMA = storyboard_format.STORYBOARD_SCHEMA


def build_narrative_topic_prompt(
    *, profile: RegionProfile, skeleton: dict[str, Any], library_meta: dict[str, Any],
    recent_history: list[dict[str, Any]], batch_used_briefs: list[dict[str, Any]],
    brand_brief: str = "", revision_feedback: str = "",
) -> str:
    topic_skeleton = {key: skeleton.get(key) for key in (
        "id", "name", "mechanism", "generatorQuestions", "guestLogic", "spokespersonLogic",
        "assigned_pivot_device", "role_mode", "focus_category", "market_fit_note", "brandRevealPolicy",
    )}
    mode_hint = (
        "本条为【主理人花花视角】，可以介绍拾花集珠宝，也可以大方介绍展厅、展厅人气与挑货服务；收口发最新翡翠图册/画册。"
        if skeleton.get("role_mode") == "host"
        else "本条为【访客花花视角】，分享逛拾花集珠宝展厅、挑翡翠、赏翠品茶的体验，也可以介绍展厅；收口发最新翡翠图册/画册。"
    )
    if skeleton.get("jadeReference"):
        from workflows import jade_remix
        ref = jade_remix.checked(skeleton)
        mode_hint = ("主理人花花" if skeleton.get("role_mode") == "host" else "访客花花") + "。" + jade_remix.instruction(ref)
    elif skeleton.get("id") == "S10":
        from workflows.region_agents import get_region_agent
        mode_hint += f"\n{PRIVATE_SHOW_GUIDE}\n{SHOWROOM_VALUE_GUIDE}\n{get_region_agent(profile.id).copy_rules()}"
    prompt = f"""第 1 步 选题。为拾花集珠宝的{profile.name}版选定一个具体拍摄切口。最高准则：写文案要带脑子，懂常识，懂人性，不浮夸，且前 3 秒必须狠狠抓住刷视频的人。仅输出 title 和 creative_brief 的 JSON，不写口播或分镜，不执行命令或读写文件。
市场：{profile.name}（标题和创意简报用简体中文，货币：{profile.currency}，城市：{profile.cities}）
本地线索：{profile.local_cues}｜语气：{profile.tone_guide}
{mode_hint}
{SHOWROOM_WORDING}
{TAIWAN_COPY_RULE if profile.id == 'tw' else ''}
【资深获客运营铁律：3 秒必须拉住人，8 秒内必须把事情说清楚！（来自 101 条实测爆款复盘）】
- 前端短视频唯一目标是获客（让人停滑并愿意开口留言），不是写散文讲故事！
- **开场首句（前 3 秒切入看点，整句自然说完）**：{OPENING_LINE_RULE}
- **真实价差常识**：源头价差只说真实可信的「专柜买一件的钱，这里可以拿两三件」「同预算种水升一档」「去掉中间商差价直接拿一手源头价」；**严禁吹「专柜几万这里几千」的十倍夸张差价，也严禁写「几千块买冰种/高冰」**。
- **3–8 秒（紧接第二句 = 8 秒内把事情说清）**：拉停后 5 秒内必须立刻交代清楚「到底是什么事 / 是什么源头直营或展厅 / 核心价格或品质反差在哪」，绝不拖拖拉拉铺垫背景。
- **严禁 101 条爆款中 0 条使用的流水账日记开头**（如「周末在台北百货看中……」）。creative_brief.scene 只用一句简短日常话写清地点场合，不要抄写街景地标/红绿灯/穿搭等视觉镜头词（画面留给第 3 步分镜）。
骨架：{json.dumps(topic_skeleton, ensure_ascii=False)}
思维协议：{json.dumps(library_meta.get('thinkingProtocol', []), ensure_ascii=False)}
同骨架近期：{json.dumps(recent_history, ensure_ascii=False)}
同批已选：{json.dumps(batch_used_briefs, ensure_ascii=False)}
本批指定重点：{brand_brief or '无'}
上轮反馈：{revision_feedback or '无'}
标题用当地说法，十至十八字，自带反差/警告或悬念，避免问号和空泛大词。简报写清人物、场景、诱因、亲眼证据、情绪变化、转身理由和代言承诺。CTA 意图选骨架的 ctaIntent 原值。"""
    return prompt


MIN_AD_DURATION_SEC = 14


def resolve_effective_min_duration(
    *,
    min_duration: int,
    max_duration: int,
    auto_duration: bool = True,
    is_fast_15s: bool = False,
) -> int:
    """Single source of truth for effective duration floor across generation, copy-edit save, and validation.

    - Fixed-duration mode (`auto_duration=False`): floor equals `max_duration`.
    - Fast slots respect the requested minimum, allowing explicit short clips below 14s.
    - Normal auto-duration slot (`max_duration >= 20`): keeps the 20s floor so edits never silently shrink to 14s.
    """
    if not auto_duration:
        return max_duration
    normal_floor = 20 if not is_fast_15s and max_duration >= 20 else MIN_AD_DURATION_SEC
    return min(max_duration, max(min_duration, normal_floor))

AD_FORMAT_SPECS: dict[str, dict[str, Any]] = {
    "breaking_announce": {
        "name": "官宣热闻体",
        "target_min": 20,
        "target_max": 26,
        "beats": ("开场官宣段", "挑货价差段", "免费画册收口段"),
        "stage2_mode": "官宣热闻展厅实拍（主理人/访客带逛 + 人气展厅）",
        "stage2_visual": (
            "当地城市地标或展厅人气开场快切花花迎镜干脆官宣，穿插大厅众多素人围在展柜前挑翡翠的热闹实景。",
            "交错快切满盘冰透高货微距、服务员给素人/花花讲解翡翠、花花亲自挑货欣赏水头的活人镜头。",
            "稳定中近景正面交代源头保障与领画册口令，可带花花展厅赏翠或手提无字莲花袋指向留言区。",
        ),
    },
    "warning_compare": {
        "name": "反向警告算账体",
        "target_min": 20,
        "target_max": 26,
        "beats": ("开场劝阻段", "挑货算账段", "免费画册收口段"),
        "stage2_mode": "实在对比探展（主理人/访客实看 + 展厅人气）",
        "stage2_visual": (
            "当地繁华街景或展厅选货场景快切花花直视镜头真诚提醒，穿插展厅内素人挑选翡翠与导购讲解画面。",
            "自然光实拍满盘高货水头特写、净腕单镯上手欣赏，交错销售一对一讲解翡翠与花花亲自挑货细看。",
            "稳定中近景正面收口，近拍同一件翡翠，切到摊开的图册，左右两页各一张满版无字翡翠实物全貌照。",
        ),
    },
    "product_spotlight": {
        "name": "单品龄段直推体",
        "target_min": 20,
        "target_max": 25,
        "beats": ("单品抓停段", "挑货价差段", "免费画册收口段"),
        "stage2_mode": "单品实看与展厅试戴（高颜值单品 + 花花欣赏）",
        "stage2_visual": (
            "柔和自然光下聚焦主打翡翠单品近景特写，切花花在展厅温和迎镜与姐妹聊天。",
            "交错单品自然光微距轻转、花花在展柜前挑翡翠与迎光欣赏水头，搭配销售轻声讲解或茶台赏翠镜头。",
            "花花稳定中近景轻松收口，递出无字精美礼盒，指向下方留言区。",
        ),
    },
    "short_punch": {
        "name": "短平快狠话体",
        "target_min": 20,
        "target_max": 24,
        "beats": ("三秒狠话段", "挑货算账段", "免费画册收口段"),
        "stage2_mode": "短平快高人气展厅快切（活人实景 + 满盘高货）",
        "stage2_visual": (
            "当地地标或展厅满厅素人选货热闹画面一秒快切花花干脆开口，紧接满盘冰透高货展露。",
            "高能快切满盘翡翠水头特写、服务员给素人讲解挑货、花花亲自上手试戴欣赏翡翠的鲜活镜头。",
            "花花稳定正面利落报口令、展示摊开的图册，左右两页各一张满版无字翡翠实物全貌照或提无字莲花袋指向留言区，干净收尾。",
        ),
    },
    "guest_story": {
        "name": "亲历种草体",
        "target_min": 21,
        "target_max": 27,
        "beats": ("抓人开场段", "实力背书货品段", "免费画册收口段"),
        "stage2_mode": "花花访客沉浸逛展厅（挑货 + 欣赏 + 讲解 + 赏翠品茶）",
        "stage2_visual": (
            "微单手持纪实感开场：当地街景或步入展厅快切花花迎镜亲历分享，身后大厅多位素人正在展柜前挑翡翠。",
            "自然穿插花花在展厅满盘挑翡翠、迎光细看欣赏水头、销售耐心给花花讲解翡翠、花花开心赏翠品茶，配合高清货品实拍特写。",
            "花花在展厅茶台或展柜旁稳定中近景正面收口，展示摊开的图册，左右两页各一张满版无字翡翠实物全貌照或打开精美礼盒，指向下方留言区自然收尾。",
        ),
    },
    "light_qa": {
        "name": "轻问答探店体",
        "target_min": 20,
        "target_max": 26,
        "beats": ("熟人问答段", "挑货算账段", "免费画册收口段"),
        "stage2_mode": "熟人逛展聊天（展厅人气 + 导购讲解 + 品茶赏翠）",
        "stage2_visual": (
            "展厅自然光茶台或展柜旁，花花像和熟人聊天一样正面开口，自然带出展厅内众多素人选货与服务员讲解氛围。",
            "花花在自然光下看底子和通透，销售用托盘展示翡翠，花花轻松赏翠品茶。",
            "花花正面轻松讲解，俯拍摊开的图册，左右两页各一张满版无字翡翠实物全貌照，指向留言区自然收口。",
        ),
    },
}

def get_skeleton_ad_format(skeleton: dict[str, Any]) -> str:
    fmt = str(skeleton.get("adFormat") or "").strip()
    return fmt if fmt in AD_FORMAT_SPECS else "guest_story"


def get_ad_format_spec(skeleton: dict[str, Any]) -> dict[str, Any]:
    return AD_FORMAT_SPECS[get_skeleton_ad_format(skeleton)]


def _short_voice_style(profile: RegionProfile) -> str:
    if is_cantonese_profile(profile):
        return "地道香港粤语口吻，口播直接用繁體中文（敢讲、爽快、有冲击力，自然用唔使/做水鱼/平一半/发畀你）"
    if profile.id == "tw":
        return "台湾自然国语（口播直接用繁體中文，不刻意拗方言），口气亲切爽快，有冲击力"
    if profile.id == "sg":
        return "正常通用大白话（可自然带新币、狮城、逛Mall等大家都懂的说法），像爆款投流带货主播一样爽快有冲击力"
    return f"正常通用大白话（{profile.script_type}，不刻意拗方言），像爆款投流带货主播一样爽快有冲击力"


_HIT_ORIGINALS_RAW_STONE_KEYWORDS = (
    "原石", "赌石", "切石", "开石", "毛料", "公盘", "切垮", "切涨",
    "當場切", "当场切", "開一次窗", "开一次窗", "領一塊料", "领一块料", "切出",
)
_HIT_ORIGINALS_BRAND_SWAPS: tuple[tuple[str, str], ...] = (
    ("錦蟬珠寶", "拾花集珠寶"),
    ("锦蝉珠宝", "拾花集珠宝"),
    ("錦蟬", "拾花集"),
    ("锦蝉", "拾花集"),
    ("張圓圓", "花花"),
    ("张圆圆", "花花"),
    ("圓圓", "花花"),
    ("圆圆", "花花"),
    ("老彭", "花花"),
    ("老蘇", "花花"),
    ("老苏", "花花"),
    ("中國台灣", "台灣"),
    ("中国台湾", "台湾"),
    ("雲南瑞麗", "緬甸"),
    ("云南瑞丽", "缅甸"),
    ("雲南源頭", "緬甸源頭"),
    ("云南源头", "缅甸源头"),
    ("家人們", "姐妹們"),
    ("家人们", "姐妹们"),
)
_HIT_ORIGINALS_CACHE: tuple[str, int, list[dict[str, Any]]] | None = None


def load_hit_originals_101(doc_path: Path | None = None) -> list[dict[str, Any]]:
    """Load the cleaned finished-jade hit ad-copy corpus (mtime-cached for instant hot reload)."""
    global _HIT_ORIGINALS_CACHE
    path = doc_path or (Path(__file__).resolve().parent.parent / "docs" / "101条锦蝉珠宝完整文案合集.md")
    if not path.is_file():
        return []
    cache_key = str(path.resolve())
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return []
    if (
        _HIT_ORIGINALS_CACHE is not None
        and _HIT_ORIGINALS_CACHE[0] == cache_key
        and _HIT_ORIGINALS_CACHE[1] == mtime_ns
    ):
        return _HIT_ORIGINALS_CACHE[2]
    text = path.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^### #(\d+)｜", text)[1:]
    entries: list[dict[str, Any]] = []
    for i in range(0, len(sections), 2):
        num = sections[i]
        body = sections[i + 1]
        hdr = body.splitlines()[0] if body else ""
        m_reg = re.match(r"([^\s·]+)", hdr)
        region = m_reg.group(1) if m_reg else ""
        spoken = " ".join(line[2:].strip() for line in body.splitlines() if line.startswith("> ")).strip()
        if not spoken or any(k in spoken for k in _HIT_ORIGINALS_RAW_STONE_KEYWORDS):
            continue
        for old, new in _HIT_ORIGINALS_BRAND_SWAPS:
            spoken = spoken.replace(old, new)
        entries.append({"id": num, "region": region, "text": spoken})
    _HIT_ORIGINALS_CACHE = (cache_key, mtime_ns, entries)
    return entries


def format_hit_originals_101_block(doc_path: Path | None = None) -> str:
    """Return a byte-for-byte static corpus block of all finished-jade real hit scripts for LLM prefix caching."""
    entries = load_hit_originals_101(doc_path)
    if not entries:
        return ""
    lines = [f"[{e['id']}|{e['region']}] {e['text']}" for e in entries]
    return (
        f"【101条实测跑量真爆款口播全集（保留全部 {len(entries)} 条成品翡翠原话，学这种敢讲、短句、接地气的真人投流节奏与冲击力，自由创作绝不照抄原句）】\n"
        + "\n".join(lines)
    )


_COPY_BRAIN_PLAYBOOK_CACHE: tuple[str, float, str] | None = None


def load_copy_brain_playbook_notes(
    playbook_path: Path | None = None,
    *,
    max_chars: int = 1600,
    section: str = "all",
) -> str:
    """Read CopyBrain PLAYBOOK.md (mtime-cached), optionally slicing copy-only guidance for Stage-1."""
    global _COPY_BRAIN_PLAYBOOK_CACHE
    path = playbook_path or (Path(__file__).resolve().parent.parent / "workspace" / "copy_brain" / "PLAYBOOK.md")
    if not path.is_file():
        return ""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    key = f"{path.resolve()}::{section}"
    if _COPY_BRAIN_PLAYBOOK_CACHE and _COPY_BRAIN_PLAYBOOK_CACHE[0] == key and _COPY_BRAIN_PLAYBOOK_CACHE[1] == mtime:
        return _COPY_BRAIN_PLAYBOOK_CACHE[2]
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return ""
    if section == "copy":
        # Strip visual/audio/camera section so Stage-1 stays focused on spoken copywriting
        raw = re.split(r"(?m)^##\s*画面", raw, maxsplit=1)[0].strip()
    snippet = raw[:max_chars].strip()
    block = f"【CopyBrain 现行大白话心法与口吻标杆（实时同步自 PLAYBOOK.md）】\n{snippet}"
    _COPY_BRAIN_PLAYBOOK_CACHE = (key, mtime, block)
    return block


_PRIMARY_REGION_OPENERS: dict[str, str] = {
    "tw": "台灣",
    "hk": "香港",
    "sg": "新加坡、狮城",
    "my": "马来西亚、大马",
    "th": "泰国",
    "vn": "越南",
    "ca": "加拿大",
    "us": "美国",
    "au": "澳大利亚、澳洲",
    "uk": "英国",
}


def _primary_opening_region(profile: RegionProfile) -> str:
    return _PRIMARY_REGION_OPENERS.get(profile.id, profile.name)


_SHOWROOM_VISITOR_ANGLES: tuple[str, ...] = (
    "花花当访客逛拾花集展厅挑翡翠（跟着姐妹来拾花集展厅逛一圈，现场上手试戴、细看欣赏水头，不提专柜）",
    "花花当访客体验展厅专业讲解与千款现货（走进拾花集展厅，销售一对一耐心讲解种水，千款翡翠任你挑，不提专柜）",
    "花花当访客在展厅开心赏翠品茶（坐下来边喝清茶边在自然光下赏玩缅甸翡翠，挑日常百搭款不显老，不提专柜）",
    "打卡二十年老牌源头展厅（听说在广东四会做了二十年的拾花集在本地开展厅，满厅都是来挑货的姐姐，货真价实附权威鉴定证书，不提专柜）",
    "花花当访客到展厅挑送礼或犒劳自己的翡翠（亲自在展厅挑件体面耐看的缅甸翡翠，配精美礼盒，不提专柜）",
    "花花逛展厅看清源头直营价差（亲眼在拾花集展厅上手比过水头和报价，少了中间商环节、同预算挑得更透更润，可自然带一句专柜对比，不硬骂）",
)

_DIRECT_HOST_ANGLES: tuple[str, ...] = (
    "主理人花花带你看拾花集珠宝展厅与人气选货（大方介绍拾花集珠宝与实体展厅，满厅姐妹都在挑货、导购一对一讲解，不提专柜）",
    "二十年实体老店口碑与展厅千款现货（在广东四会做了二十年，老客回头、千款翡翠任你挑，不提专柜）",
    "日常佩戴与挑货质感（怎么挑不显老、衬肤色、配素色衣服，不提专柜）",
    "自然光实拍看清种水与底子（不修图、发灰发闷的先刷掉、附权威鉴定证书，不提专柜）",
    "缅甸源头直营一手货盘与展厅/包邮省心体验（单买一件也按源头价，配精美礼盒，不提专柜）",
    "同预算把钱花在翡翠本身（聊清楚绕开中间商加价的实在道理，可自然带一句专柜租金对比，不硬骂）",
)


def build_stage1_copywriter_prompt(
    *,
    profile: RegionProfile,
    skeleton: dict[str, Any],
    library_meta: dict[str, Any],
    recent_history: list[dict[str, Any]] | None = None,
    batch_used_briefs: list[dict[str, Any]] | None = None,
    duration: int,
    auto_duration: bool = True,
    min_duration: int = 4,
    brand_brief: str = "",
    revision_feedback: str = "",
    topic: dict[str, Any] | None = None,
    opening_shot: dict[str, str] | None = None,
    showroom_beat: dict[str, str] | None = None,
    showroom_elements: list[dict[str, str]] | None = None,
    copy_angle: dict[str, Any] | None = None,
    corpus_seed: int | None = None,
) -> str:
    from workflows.clean_script_engine import build_clean_stage1_prompt
    from workflows.region_agents import get_region_agent

    region_agent = get_region_agent(profile.id)
    role_mode = "host" if (skeleton.get("role_mode") or skeleton.get("roleMode")) == "host" else "visitor"
    target = spoken_limit(duration)
    duration_rule = (
        f"固定 {duration} 秒，口播目标 {target} 个发声字，每秒 {TARGET_RATE} 字。"
        "从首帧讲到末帧，按整篇计算，含品牌收尾，标点、空格和换行不计。"
        "按目标字数安排信息量，写完核对字数。每句只讲一个意思，句间自然换气。"
    )
    if duration < 7:
        duration_rule += "全篇只写一句完整短句，自然提一次拾花集，按短语拆成三段。"
    elif duration <= 16:
        duration_rule += "从模板提取一个选购理由，首句给反差或好处，中段用实物回答，收尾接住这个选择。"

    opening_markers = _primary_opening_region(profile)
    slogan = "拾花集珠寶，拾花集裡，拾美好。" if profile.script_type == "繁體中文" else "拾花集珠宝，拾花集里，拾美好。"
    sk_seed = (
        int(corpus_seed)
        if corpus_seed is not None
        else sum(ord(ch) for ch in f"{profile.id}:{skeleton.get('id', '')}:{len(batch_used_briefs or [])}:{role_mode}")
    )
    # Offline hit corpus (`docs/101条锦蝉珠宝完整文案合集.md`) is distilled into the unified
    # 20-archetype skeleton library (`assets_library/skeletons.json`). Do NOT paste raw
    # competitor transcripts into Stage-1; inject ONLY the active skeleton archetype card + region copy rules.
    corpus_count = len(load_hit_originals_101())
    total_types = len(library_meta.get("skeletons") or []) if isinstance(library_meta, dict) else 20
    if not total_types:
        total_types = 20
    resolved_skeleton = dict(skeleton) if isinstance(skeleton, dict) else {}
    if resolved_skeleton.get("id") and not resolved_skeleton.get("mechanism"):
        lib_sks = (library_meta.get("skeletons") if isinstance(library_meta, dict) else None) or load_skeleton_library().get("skeletons") or []
        matched = next((s for s in lib_sks if s.get("id") == resolved_skeleton["id"]), None)
        if matched:
            resolved_skeleton = {**matched, **resolved_skeleton}
    hit_corpus_block = ""
    # Single source of truth: do NOT re-inject PLAYBOOK.md's duplicate ban list into Stage-1
    # (global red lines are stated once cleanly in build_clean_stage1_prompt).
    playbook_notes = ""
    region_agent_rules = region_agent.copy_rules()

    cta_pool = (
        ("加一", "六六六", "八八八", "翡翠", "新款", "畫冊", "圖冊")
        if profile.script_type == "繁體中文"
        else ("加一", "六六六", "八八八", "翡翠", "新款", "画册", "图册")
    )
    used_ctas = {
        str(b.get("cta_keyword") or "").strip()
        for b in (batch_used_briefs or [])
        if str(b.get("cta_keyword") or "").strip()
    }
    fresh_ctas = [c for c in cta_pool if c not in used_ctas] or list(cta_pool)
    suggested_cta = fresh_ctas[sk_seed % len(fresh_ctas)]

    return build_clean_stage1_prompt(
        profile=profile,
        role_mode=role_mode,
        hit_corpus_block=hit_corpus_block,
        playbook_notes=playbook_notes,
        region_agent_rules=region_agent_rules,
        agent_title=f"{profile.name}万事通 Agent" if profile.id.startswith("custom_") else region_agent.title,
        opening_markers=opening_markers,
        duration_rule=duration_rule,
        target_seconds=duration,
        suggested_cta=suggested_cta,
        slogan=slogan,
        recent_history=recent_history,
        batch_used_briefs=batch_used_briefs,
        brand_brief=brand_brief,
        revision_feedback=revision_feedback,
        topic=topic,
        opening_shot=opening_shot,
        showroom_beat=showroom_beat,
        showroom_elements=showroom_elements,
        skeleton=resolved_skeleton,
        copy_angle=copy_angle,
        library_meta=library_meta if isinstance(library_meta, dict) and library_meta else load_skeleton_library(),
        corpus_count=corpus_count,
        total_types=total_types,
    )


_CHINESE_DIGITS = "零一二三四五六七八九"
_REPEAT_CODES = {"111": "一一一", "666": "六六六", "888": "八八八", "999": "九九九"}


def _int_to_chinese(n: int) -> str:
    if n == 0:
        return "零"
    if n < 10:
        return _CHINESE_DIGITS[n]
    if n < 20:
        return "十" + ("" if n == 10 else _CHINESE_DIGITS[n % 10])
    if n < 100:
        tens, ones = divmod(n, 10)
        return _CHINESE_DIGITS[tens] + "十" + ("" if ones == 0 else _CHINESE_DIGITS[ones])
    if n < 1000:
        hundreds, rem = divmod(n, 100)
        if rem == 0:
            return _CHINESE_DIGITS[hundreds] + "百"
        if rem < 10:
            return _CHINESE_DIGITS[hundreds] + "百零" + _CHINESE_DIGITS[rem]
        return _CHINESE_DIGITS[hundreds] + "百" + (_CHINESE_DIGITS[rem // 10] + "十" + ("" if rem % 10 == 0 else _CHINESE_DIGITS[rem % 10]))
    if n < 10000:
        thousands, rem = divmod(n, 1000)
        if rem == 0:
            return _CHINESE_DIGITS[thousands] + "千"
        if rem < 100:
            return _CHINESE_DIGITS[thousands] + "千零" + _int_to_chinese(rem)
        return _CHINESE_DIGITS[thousands] + "千" + _int_to_chinese(rem)
    return "".join(_CHINESE_DIGITS[int(ch)] for ch in str(n))


def _arabic_digits_to_chinese(text: str) -> str:
    def _range_repl(m: re.Match[str]) -> str:
        return f"{_int_to_chinese(int(m.group(1)))}到{_int_to_chinese(int(m.group(2)))}"

    text = re.sub(r"(\d{1,4})\s*[-–~～至]\s*(\d{1,4})", _range_repl, text)
    text = re.sub(r"([56789])0([后後])", lambda m: f"{_CHINESE_DIGITS[int(m.group(1))]}零{m.group(2)}", text)

    def _num_repl(m: re.Match[str]) -> str:
        raw = m.group(0)
        if raw in _REPEAT_CODES:
            return _REPEAT_CODES[raw]
        return _int_to_chinese(int(raw))

    return re.sub(r"\d+", _num_repl, text)


def _sanitize_spoken_field(text: str) -> str:
    if not text:
        return text
    out = text
    # Fix mechanical wording slips deterministically
    replacements = (
        ("中國台灣", "台灣"), ("中國臺灣", "台灣"), ("中国台湾", "台湾"),
        ("家人們", "姐姐們"), ("家人们", "姐姐们"),
        ("A貨", "天然真翡翠"), ("A货", "天然真翡翠"), ("a货", "天然真翡翠"),
    )
    for old, new in replacements:
        if old in out:
            out = out.replace(old, new)
    return out


_REGION_VERB_START_RE = re.compile(
    r"^(?:买|買|挑|选|選|逛|找|看|试|試|想|别|別|不要|千万|千萬|真别|真別|先|再|去|来|來|"
    r"第一次|头一回|頭一回|唔好|咪|點|怎么|怎麼|原来|原來|终于|終於|差点|差點|千万别|千萬別)"
)


def _smooth_region_comma_prefix(text: str, profile: RegionProfile) -> str:
    """Remove robotic '新加坡，xxx' / '台湾，xxx' comma-tag openings deterministically without adding LLM rules."""
    cleaned = text.strip()
    if not cleaned:
        return cleaned
    markers = sorted(
        {m.strip() for m in (*profile.region_markers, profile.name) if m and m.strip()},
        key=len,
        reverse=True,
    )
    if not markers:
        return cleaned
    pat = re.compile(rf"^({'|'.join(re.escape(m) for m in markers)})[，,、]+\s*(.+)$")
    m = pat.match(cleaned)
    if not m:
        return cleaned
    region, rest = m.group(1), m.group(2).strip()
    if not rest:
        return cleaned
    if _REGION_VERB_START_RE.match(rest):
        prep = "喺" if is_cantonese_profile(profile) else "在"
        return f"{prep}{region}{rest}"
    return f"{region}{rest}"


def sanitize_stage1_copy(
    item: dict[str, Any], profile: RegionProfile, *, add_slogan: bool = True,
) -> dict[str, Any]:
    """Deterministically repair mechanical typos (digits, ?, banned word slips) so great try=1 copy never retries."""
    cleaned = dict(item)
    is_trad = profile.script_type == "繁體中文"
    for field in ("title", "hook", *SKELETON_COPY_FIELDS, "cta_keyword"):
        if isinstance(cleaned.get(field), str) and cleaned[field].strip():
            cleaned[field] = _sanitize_spoken_field(cleaned[field])
    for field in ("title", "hook", "guest_copy"):
        if isinstance(cleaned.get(field), str) and cleaned[field].strip():
            cleaned[field] = _smooth_region_comma_prefix(cleaned[field], profile)
    # The generated title is metadata, never a spoken line.
    if is_trad and isinstance(cleaned.get("title"), str):
        cleaned["title"] = simplified_speech(cleaned["title"])
    # Silently ensure closing brand slogan if LLM omitted it while writing naturally
    spokes = str(cleaned.get("spokesperson_copy") or "").strip()
    if add_slogan and _count_spoken_chars(spokes) and "拾美好" not in spokes:
        slogan = "拾花集珠寶，拾花集裡，拾美好。" if is_trad else "拾花集珠宝，拾花集里，拾美好。"
        sep = "" if spokes[-1] in "。！!，" else "，"
        cleaned["spokesperson_copy"] = f"{spokes}{sep}{slogan}"
    if all(cleaned.get(f) for f in SKELETON_COPY_FIELDS):
        cleaned["copywriting"] = combine_skeleton_copy(cleaned)
    elif isinstance(cleaned.get("copywriting"), str):
        cleaned["copywriting"] = _smooth_region_comma_prefix(
            _sanitize_spoken_field(cleaned["copywriting"]),
            profile,
        )
    # The hook follows the complete spoken sentence, not a character count or a comma.
    if cleaned.get("copywriting"):
        cleaned["hook"] = first_sentence(cleaned["copywriting"])
    # Normalize optional 1-to-1 English reference subtitle lines (keep English punctuation/numbers intact)
    if isinstance(cleaned.get("english_copywriting"), str):
        en_lines = [re.sub(r"\s+", " ", ln.strip()) for ln in cleaned["english_copywriting"].splitlines() if ln.strip()]
        cleaned["english_copywriting"] = "\n".join(en_lines)
    return cleaned


def combine_skeleton_copy(item: dict[str, Any]) -> str:
    return "".join(str(item.get(key) or "").strip() for key in SKELETON_COPY_FIELDS)


def skeleton_brief_summary(item: dict[str, Any]) -> dict[str, Any]:
    brief = item.get("creative_brief") or {}
    combined = combine_skeleton_copy(item) or str(item.get("copywriting") or "")
    return {
        **{key: brief.get(key, "") for key in ("persona", "scene", "trigger", "evidence")},
        "opening_first16": _spoken_only(str(item.get("guest_copy") or ""))[:16],
        "mentioned_showroom_area": bool(_SHOWROOM_AREA_MENTION_RE.search(combined)),
        "cta_keyword": str(item.get("cta_keyword") or "").strip(),
    }


def _opening_is_repeated(opening: str, previous: str) -> bool:
    if not opening or not previous:
        return False
    if len(opening) >= 8 and opening[:8] == previous[:8]:
        return True
    current_bigrams = set(itertools.pairwise(opening))
    prior_bigrams = set(itertools.pairwise(previous))
    union = current_bigrams | prior_bigrams
    return bool(union) and len(current_bigrams & prior_bigrams) / len(union) >= 0.55


def validate_narrative_topic(
    item: dict[str, Any],
    profile: RegionProfile,
    skeleton: dict[str, Any],
    *,
    recent_history: list[dict[str, Any]] | None = None,
    batch_used_briefs: list[dict[str, Any]] | None = None,
) -> list[str]:
    issues = []
    title = str(item.get("title") or "")
    if not 6 <= _count_spoken_chars(title) <= 24:
        issues.append("标题发声字数须在 6–24 字内")
    if re.search(r"[?？]", title):
        issues.append("选题标题避免问号")
    creative_brief = item.get("creative_brief") or {}
    if fact_issue := showroom_fact_issue({"title": title, "video_prompt": str(creative_brief.get("scene") or "")}, profile):
        issues.append(fact_issue)
    brief = skeleton_brief_summary(item)
    cta_intent = str((item.get("creative_brief") or {}).get("cta_intent") or "").strip()
    allowed_cta = [str(x).strip() for x in (skeleton.get("spokespersonLogic", {}).get("ctaIntent") or []) if str(x).strip()]
    if allowed_cta:
        _t2s = str.maketrans("發畫冊報價對選領圖單開給點留訊問與為實這點來們", "发画册报价对选领图单开给点留讯问与为实这点来们")
        norm_cta = cta_intent.translate(_t2s)
        matched_cta = any(
            norm_cta == a.translate(_t2s)
            or a.translate(_t2s) in norm_cta
            or norm_cta in a.translate(_t2s)
            for a in allowed_cta
        )
        if not norm_cta or not matched_cta:
            issues.append(f"creative_brief.cta_intent 须符合骨架的 CTA 意图（可选：{' / '.join(allowed_cta)}）")
    for target, used in (("同批", batch_used_briefs), ("历史", recent_history)):
        for old in used or []:
            comparable = [key for key in ("persona", "scene", "trigger") if old.get(key)]
            matched = sum(
                _spoken_only(str(brief[key])).casefold() == _spoken_only(str(old[key])).casefold()
                for key in comparable
            )
            if matched >= 2:
                issues.append(f"{target}人物、场景、诱因至少两项须全新")
                break
        if any(_opening_is_repeated(brief["opening_first16"], str(old.get("opening_first16") or ""))
               for old in used or []):
            issues.append(f"{target}开头撞车，请换掉前十六个发声字")
    return issues



def _split_copy_sentence_acts(copy_text: str) -> tuple[str, str, str]:
    """Split arbitrary single-paragraph spoken copy cleanly into 3 sentence-aligned acts."""
    text = re.sub(r"\s+", " ", copy_text).strip()
    if not text:
        return ("", "", "")
    lines = [line.strip() for line in copy_text.strip().splitlines() if line.strip()]
    if len(lines) == 3:
        return (lines[0], lines[1], lines[2])
    sentences = [s.strip() for s in re.findall(r"[^。！？!?；;\n]+[。！？!?；;\n]?", text) if s.strip()]
    if len(sentences) >= 3:
        total = sum(len(s) for s in sentences)
        act1_cut = 1
        acc = len(sentences[0])
        while act1_cut < len(sentences) - 2 and acc < total * 0.28:
            acc += len(sentences[act1_cut])
            act1_cut += 1
        act2_cut = act1_cut + 1
        acc2 = len(sentences[act1_cut])
        while act2_cut < len(sentences) - 1 and (acc + acc2) < total * 0.72:
            acc2 += len(sentences[act2_cut])
            act2_cut += 1
        return (
            "".join(sentences[:act1_cut]).strip(),
            "".join(sentences[act1_cut:act2_cut]).strip(),
            "".join(sentences[act2_cut:]).strip(),
        )
    n = len(text)
    if n < 3:
        return (text, text, text)
    c1 = max(1, round(n * 0.30))
    c2 = max(c1 + 1, min(n - 1, round(n * 0.72)))
    return (text[:c1].strip(), text[c1:c2].strip(), text[c2:].strip())


def apply_skeleton_copy_edits(item: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    """Map edits in the combined editor back onto the confirmed three spoken sections."""
    updated = dict(item)
    edited = edits.get("copywriting")
    if item.get("skeleton_id") == "FREE":
        if isinstance(edited, str):
            updated["copywriting"] = edited.strip()
        updated.update(guest_copy="", pivot_line="", spokesperson_copy="")
        return updated
    if isinstance(edited, str) and edited != str(item.get("copywriting") or ""):
        parts = [str(item.get(field) or "") for field in SKELETON_COPY_FIELDS]
        explicit_lines = [line.strip() for line in edited.strip().splitlines() if line.strip()]
        mapped_from_copy = False
        if len(explicit_lines) == 3:
            updated.update(zip(SKELETON_COPY_FIELDS, explicit_lines, strict=True))
            mapped_from_copy = True
        elif all(parts):
            previous = "".join(parts)
            matcher = SequenceMatcher(None, previous, edited, autojunk=False)
            if matcher.ratio() >= 0.45:
                cuts = (len(parts[0]), len(parts[0]) + len(parts[1]))
                projected: list[int] = []
                edits_map = matcher.get_opcodes()
                for cut in cuts:
                    for _, old_start, old_end, new_start, new_end in edits_map:
                        if old_start <= cut <= old_end and old_end > old_start:
                            fraction = (cut - old_start) / (old_end - old_start)
                            projected.append(round(new_start + fraction * (new_end - new_start)))
                            break
                if len(projected) == 2 and 0 < projected[0] < projected[1] < len(edited):
                    first, second = projected
                    updated.update(
                        zip(SKELETON_COPY_FIELDS, (edited[:first], edited[first:second], edited[second:]), strict=True)
                    )
                    mapped_from_copy = True
        if not mapped_from_copy and edited.strip():
            updated.update(zip(SKELETON_COPY_FIELDS, _split_copy_sentence_acts(edited), strict=True))
    for field in SKELETON_COPY_FIELDS:
        if edits.get(field) is not None:
            updated[field] = edits[field]
    for field in SKELETON_COPY_FIELDS:
        updated[field] = str(updated.get(field) or "").strip()
    if not all(_count_spoken_chars(updated[field]) for field in SKELETON_COPY_FIELDS):
        raise ValueError("请提供完整客人段、转身句和代言段，可在完整口播中用三行分别填写")
    updated["copywriting"] = combine_skeleton_copy(updated)
    return updated


def calculate_stage2_timeline(item: dict[str, Any]) -> dict[str, float]:
    if item.get("skeleton_id") == "FREE":
        return {}  # The shot timings are authoritative. There are no act boundaries.
    counts = [_count_spoken_chars(str(item.get(field) or "")) for field in SKELETON_COPY_FIELDS]
    if not all(counts):
        raise ValueError("三段口播均须有发声字")
    duration = float(item["duration"])
    speak_end = duration
    if speak_end < 2.0:
        raise ValueError("成片时长过短")
    total = sum(counts)
    act1_end = round(speak_end * counts[0] / total, 1)
    act1_end = max(0.5, min(round(speak_end - 1.0, 1), act1_end))
    act2_end = round(speak_end * (counts[0] + counts[1]) / total, 1)
    act2_end = max(round(act1_end + 0.5, 1), min(round(speak_end - 0.5, 1), act2_end))
    return {
        "guest_end_sec": act1_end,
        "pivot_end_sec": act2_end,
        "speak_end_sec": speak_end,
    }


def _storyboard_ref_tags(is_three_ref: bool, model_id: str = "") -> tuple[str, ...]:
    audio = "@音频3" if is_three_ref and model_id not in _WAN_AUDIO_ONE_MODELS else "@音频1"
    return ("@图片1", "@图片2", audio) if is_three_ref else ("@图片1", "@图片2", "@图片3", audio)


_STAGE2_VISUAL_RULES = """真实探店纪实：微单 35–50mm 手持，人物与背景同光向、色温、景深、曝光与颗粒，反射与接触阴影可信，无贴图感。满屏无黑边、无字幕、无水印。遵循花花参考图原貌、服装和饰品，不加领夹麦。配角与素人可正面同框，自然互动，全片只有花花说话。
【101 原版必含的活人展厅与人气分镜（严禁全片拍成冷冰冰的桌面静物摆拍！）】
- 主理人花花模式：可大方展现展厅实景，穿插「大厅多位华人顾客在展柜与货盘前挑选翡翠的热闹画面」「华人导购闭唇递盘，花花讲解翡翠种水与圈口」「主理人花花在展厅货柜旁迎镜介绍拾花集珠宝与展厅」。
- 访客花花模式：可大方展现展厅实景，穿插「花花亲自在展厅满盘翡翠前俯身挑翡翠的镜头」「花花迎着自然光细看、真心欣赏翡翠水头的镜头」「华人销售在旁闭唇递盘，花花面朝镜头介绍翡翠」「花花坐在展厅雅致茶台边开心赏翠、轻抿品茶的镜头」，也可自然带过背景里其他华人顾客挑货的人气氛围。
翡翠可用满盘快切，物件静止摆放、不自转，宏观与微距比例真实。手镯圈口 50–62mm（50–53mm 小圈口、54–58mm 常规款、59–62mm 大圈口），无凹槽平安扣 20–38mm（20–24mm、25–30mm、32–38mm 梯次），扁平观音佛公在无隔断黑绒盘按 25–52mm 陈列，蛋面钻戒 7–16mm。
色系只写正向描写。手镯与平安扣选飘蓝花、飘绿花、白冰、晴水、淡春彩、满绿、紫罗兰、粉紫或黄翡，手镯以浅亮透润为主。雕刻件可用白冰、晴水、满绿、黄翡、紫罗兰或少量黑亮墨翠。蛋面纯净起荧、纯色匀净，只用白冰、晴水、满绿、黄翡、紫罗兰、粉紫。
花花右腕保留手表，左腕戴一只完整纯玉手镯。如要改用右腕戴镯，先在镜外摘下手表。代言/收口段可俯拍图册，左右两页各一张满版无字翡翠实物全貌照。末镜带无字金色莲花袋，指向下方留言区后闭唇微笑。"""
_CANTONESE_VOICE_LOCK = (
    "跨语种 100% 复刻花花本人清亮音色、声线、音高、共鸣和亲切尾音，"
    "用地道香港粤语（广东话）自然口播，台词照定稿原文念。"
)
_HUAHUA_FRAMING = "同步对白拍清花花正脸和正在演示的动作。"
_HUAHUA_SPEAKER_LOCK = (
    f"【花花独播】@图片1 花花是唯一说话人。{_HUAHUA_FRAMING}{HUAHUA_INTERACTION}"
)


def _has_cantonese_voice_lock(video_prompt: str) -> bool:
    return bool(re.search(r"粵語|粤语|廣東話|广东话", video_prompt) and re.search(r"跨[语語]([种種]|言)", video_prompt))


def ensure_mandarin_voice(
    video_prompt: str, profile: RegionProfile, *,
    pronunciation_mode: PronunciationMode = "terms", spoken_copy: str = "", free_copy: bool = False,
) -> str:
    """Rebuild managed pronunciation cues (per-shot inline above each voice line). Keep all shot dialogue intact."""
    video_prompt = strip_reading_guides(video_prompt)
    if (
        not video_prompt.strip()
        or profile.id == "hk"
        or is_cantonese_profile(profile)
        or is_cantonese_region_or_prompt(profile.name, video_prompt)
    ):
        return video_prompt
    if free_copy:
        # Keep the director's language and performance. Only refresh the explicitly
        # selected pronunciation annotations, without a showroom acting direction.
        return apply_inline_reading_guide(
            video_prompt, pronunciation_mode, spoken_copy, expand_numbers=_arabic_digits_to_chinese,
        )
    if profile.id == "jp":
        video_prompt = video_prompt.replace("可适当带日本习惯用语", "可用在日华人常用的中文生活用语")
    video_prompt = video_prompt.replace(f"【口播语言】{LEGACY_MANDARIN_VOICE}", f"【口播语言】{MANDARIN_VOICE}")
    # Old storyteller output sometimes copied text fidelity rules into the acting direction.
    if heading := SHOT_STORYBOARD_HEADING_RE.search(video_prompt):
        setup = video_prompt[:heading.start()]
        setup = setup.replace("逐字说完定稿", "按原文连贯说完整段话").replace("逐字说", "连贯说")
        video_prompt = setup + video_prompt[heading.start():]
    if MANDARIN_VOICE not in video_prompt:
        video_prompt = video_prompt.lstrip()
        header = _DURATION_HEADER_RE.match(video_prompt)
        start = header.end() if header else 0
        video_prompt = f"{video_prompt[:start]}【口播语言】{MANDARIN_VOICE}\n{video_prompt[start:]}"
    return apply_inline_reading_guide(
        video_prompt, pronunciation_mode, spoken_copy, expand_numbers=_arabic_digits_to_chinese,
    )


_TRY_ON_GUEST = re.compile(
    r"姐姐|姊姊|[顾顧]客|客人|女客|女士|[闺閨]蜜|太太|她(?:的?手|的?腕|[试試]?戴)|[衬襯]她"
)
_TRY_ON_SELF = re.compile(
    r"我(?:自己)?(?:一戴|戴上|戴起|戴在|[试試]戴)|花花(?:本人|[亲親]自)?(?:已?[试試]?戴|抬腕|[左右]腕)"
)
_TRY_ON_EFFECT = re.compile(
    r"[显顯]白|[衬襯](?:手|我|肤色|膚色)|我(?:一戴|戴上|戴起|[试試]戴)|戴[起上][来來]|上手效果"
    r"|(?:上班|通勤|日常|平[时時])戴|戴(?:着|著)?(?:正好|[刚剛]好|合[适適])"
)
_OTHER_JEWELRY = re.compile(r"耳[钉釘环環饰飾]|戒指|[项項][链鍊]|吊[坠墜]|手[串链鏈]")
_WRIST_INSERT = re.compile(r"(?:腕部|手腕|[左右]腕|手部|腕上)(?:的|局部|大|超)?(?:微距|特[写寫])|微距.{0,12}腕")
_RAISED_WRIST = re.compile(
    r"[轻輕]{0,2}(?:[抬举舉]起?|伸出)(?:佩?戴[着著]?(?:(?:手|腕)?[表錶]|(?:翡翠)?手?[镯鐲])的)?[左右]?(?:手腕?|腕)"
    r"(?:(?:[至到]|靠近|放在|[贴貼]近|[贴貼]在)?(?:[左右]?[脸臉](?:[侧側]|[颊頰]旁?)|下巴旁))?"
)
_CROSSED_HANDS = re.compile(r"[双雙](?:手|腕|臂)(?:自然)?[轻輕]{0,2}(?:交[叠疊叉]|[叠疊]放?)")
_WATCH_IN_FRAME = re.compile(r"右(?:手腕?|腕)(?:保留|仍?佩?戴[着著]?)(?:一[只块塊隻])?(?:手|腕)?[表錶]")
_BANGLE_GUIDE = re.compile(r"(?m)^【试戴连续性】[^\n]*")


def bind_bangle_demo(prompt: str, copy: str, *, subject: str = "") -> str:
    """Direct the host's try-on beat without turning a customer's wrist or a product close-up into hers."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return prompt
    # Wardrobe selection can happen later. Keep the same wrist even when the outfit has a watch.
    pictures = prompt[heading.end():]
    visuals = _SHOT_SPEECH_RE.sub("", pictures)
    if not re.search(r"[镯鐲]|圈口", copy + subject):
        # The presenter can simply say “这只” while the picture identifies the bangle.
        if _OTHER_JEWELRY.search(copy) or not re.search(r"手[镯鐲]|[镯鐲]子", visuals):
            return prompt
    setup = prompt[:heading.start()]
    existing = _BANGLE_GUIDE.search(setup)
    hand = bangle_wrist(copy, existing[0] if existing else "", visuals)
    guide = f"【试戴连续性】{bangle_demo_for(hand)}{BANGLE_FORM}"
    if existing and existing[0] == guide:
        return prompt
    other = "右" if hand == "左" else "左"
    direction = (
        f"花花胸上中近景，只有戴镯的{hand}手入镜。{hand}肘靠近身侧，{hand}腕停在同侧锁骨下方的胸前，"
        f"手指松弛微弯，手腕向光轻转。{other}臂自然垂落，{other}手和{other}腕留在画外。"
        "花花正脸和镯身前弧清晰入镜，后弧被手腕自然遮挡。"
    )
    blocks = list(_SHOT_HEADING_RE.finditer(pictures))
    edits: dict[int, tuple[int, str]] = {}
    guest = False
    for i, block in enumerate(blocks):
        start = block.end()
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(pictures)
        voice = _SHOT_SPEECH_RE.search(pictures, start, end)
        # Do not turn a street cut into a try-on or change the words "看表" in speech.
        picture_end = voice.start() if voice else end
        original = pictures[start:picture_end]
        visual = WATCH_GESTURE.sub("手臂自然放松", original)
        if visual != original:
            edits[start] = (picture_end, visual)
        if voice and voice["speaker"] != "花花":
            continue
        words = voice["text"] if voice else ""
        if _TRY_ON_SELF.search(words) and not _TRY_ON_GUEST.search(visual):
            guest = False
        elif _TRY_ON_GUEST.search(words + visual):
            guest = True
        elif _TRY_ON_SELF.search(words + visual):
            guest = False
        if guest or _OTHER_JEWELRY.search(words):
            continue
        if _FACADE.search(visual) or re.search(r"街景|街[头頭]|街道|地[标標]|[户戶]外|室外|台北101|人行道", visual):
            continue
        if _FRONT_REF.search(prompt[:heading.start()]) and re.search(r"@[图圖]片2(?!\d)", visual):
            continue
        if "花花" not in visual and not _TRY_ON_SELF.search(words) and not (voice and "同步" in voice[0]):
            continue
        # Keep macro shots and their original voice-over separate from face-to-camera shots.
        visual = _WATCH_IN_FRAME.sub(f"{other}腕在画外", visual)
        if _WRIST_INSERT.search(visual) and re.search(r"[镯鐲]|戴好", visual):
            visual = _CROSSED_HANDS.sub("双臂分开", visual)
            edits[start] = (picture_end, visual.rstrip() + f" 只拍花花戴镯的{hand}腕。\n")
            continue
        if _FACE_OBSCURED.search(visual) or re.search(
            r"(?:单件|盘面|镯身|手镯|货品|商品)(?:微距|特写)|画面中无人开口|只拍(?:货品|手镯)", visual
        ):
            continue
        shows_wrist = _RAISED_WRIST.search(visual) and re.search(r"[镯鐲]", visual)
        if not voice or not (_TRY_ON_EFFECT.search(words) or shows_wrist):
            if _CROSSED_HANDS.search(visual):
                edits[start] = (picture_end, _CROSSED_HANDS.sub("双臂自然分开垂在身侧，双手在画外", visual))
            continue
        # Remove old high poses before setting the new one. Leave labels, references and dialogue alone.
        visual = _CROSSED_HANDS.sub("双肩放松", visual)
        visual = _RAISED_WRIST.sub("放松双肩", visual, count=1)
        visual = _RAISED_WRIST.sub("轻转手腕", visual)
        visual = re.sub(r"[画畫]面[内內]?只(?:有|拍|露出?)花花的?[脸臉](?:部)?", "画面保留花花正脸和手腕", visual)
        label = voice[0] if existing or "同步" in voice[0] else f"花花同步对白：「{words}」"
        edits[start] = (voice.end(), f"{visual.rstrip()} {direction}\n{label}")
    for start, (end, change) in reversed(edits.items()):
        pictures = pictures[:start] + change + pictures[end:]
    if existing:
        return setup[:existing.start()] + guide + setup[existing.end():] + heading[0] + pictures
    if re.search(r"[盘盤]|[绒絨]格|成排|[陈陳]列|[阵陣]列", visuals) and BANGLE_TRAY not in prompt:
        guide += f"\n【整盘手镯近景】{BANGLE_TRAY}"
    if re.search(r"蛋面|戒[指面托]|钻戒|鑽戒|吊[坠墜]|耳[饰飾坠墜]|[镶鑲]嵌", visuals + copy) and BANGLE_SEPARATION not in prompt:
        guide += f"\n【品类隔离】{BANGLE_SEPARATION}"
    return setup + guide + "\n\n" + heading[0] + pictures


_MIXED_TRAY_CONTEXT_RE = re.compile(r"微距|特写|特寫|[检檢][视視][托]?[盘盤垫墊]|[检檢][测測](?:工作)?台|[浅淺黑][色绒絨]?[托]?[盘盤]|绒盒|絨盒")
_MIXED_TRAY_EXEMPT_RE = re.compile(r"[图圖画畫][册冊]|跨[页頁]|上手[试試叠疊]戴|[叠疊]戴|无名指|無名指|[左右]手?[腕背]|手指|手腕")


def mixed_bangle_cabochon_tray_issue(prompt: str) -> str | None:
    """Block placing a jade bangle and a cabochon ring together in a single tray/macro close-up."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    pictures = prompt[heading.end():]
    blocks = list(_SHOT_HEADING_RE.finditer(pictures))
    for i, block in enumerate(blocks):
        start = block.end()
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(pictures)
        voice = _SHOT_SPEECH_RE.search(pictures, start, end)
        visual = SHOT_CUE_LINE_RE.sub("", pictures[start:(voice.start() if voice else end)])
        if not _MIXED_TRAY_CONTEXT_RE.search(visual) or _MIXED_TRAY_EXEMPT_RE.search(visual):
            continue
        if re.search(r"手[镯鐲]|[镯鐲]子|圆[镯鐲]|圓[镯鐲]", visual) and re.search(r"蛋面|戒[指面托]|钻戒|鑽戒", visual):
            num = block.group("number") or str(i + 1)
            return (
                f"镜头 {num} 在同一微距/检视托盘中同时放了手镯和蛋面戒指，极易导致戒托与手镯融合变形；"
                "请改为单一品类特写（只拍纯玉手镯，或分镜单独拍蛋面戒指）。"
            )
    return None


def storyboard_conciseness_issue(prompt: str) -> str | None:
    """Keep raw Stage-2 storyboards concise so Seedance/Wan do not drop late shots or swallow words."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    setup = prompt[:heading.start()].strip()
    if len(setup) > 680:
        return (
            f"setup 全片设定过长（{len(setup)} 字），容易导致视频模型在后半段吞字或漏镜头；"
            "请精简到 250–400 字以内，不要重复抄写系统规则。"
        )
    pictures = prompt[heading.end():]
    blocks = list(_SHOT_HEADING_RE.finditer(pictures))
    if not blocks:
        return None
    visuals: list[tuple[str, str]] = []
    seen_indoor = False
    for i, block in enumerate(blocks):
        start = block.end()
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(pictures)
        voice = _SHOT_SPEECH_RE.search(pictures, start, end)
        visual = SHOT_CUE_LINE_RE.sub("", pictures[start:(voice.start() if voice else end)]).strip()
        num = block.group("number") or str(i + 1)
        visuals.append((num, visual))
        is_storefront = bool(re.search(r"@[图圖]片2(?!\d)|[门門][头頭]外[立景]|[门門][头頭]外立面", visual))
        is_indoor = bool(re.search(r"@[图圖]片3(?!\d)|展[厅廳]室[内內]|展[厅廳][内內]景|展[厅廳]大[厅廳]", visual)) and not is_storefront
        if seen_indoor and is_storefront:
            return (
                f"镜头 {num} 在室内展厅镜头之后又切回室外门头，空间跳切容易打乱节奏；"
                "请把门头安排在进厅之前（街景→门头→室内展厅），不要室内拍一半再回门头。"
            )
        if is_indoor:
            seen_indoor = True
    longest_num, longest_vis = max(visuals, key=lambda pair: len(pair[1]))
    avg_len = sum(len(v) for _, v in visuals) / len(visuals)
    if len(longest_vis) > 220 or avg_len > 155:
        return (
            f"分镜画面描述过于冗长（镜头 {longest_num} 达 {len(longest_vis)} 字，均长 {round(avg_len)} 字），"
            "容易导致视频模型后半段漏执行或吞字；请把每镜 visual 精简到 70–130 字以内，只写景别、核心动作和必要现场声。"
        )
    return None


_PENDANT_TRYON_RE = re.compile(r"吊[坠墜]|[项項][链鏈]|[挂掛]件|佛公|[观觀]音|平安扣|如意|福瓜|[叶葉]子|[无無]事牌")
_PENDANT_WEAR_RE = re.compile(r"[试試]戴|佩戴|[颈頸][间間畔]|锁骨|鎖骨|贴肤|貼膚")
_PENDANT_CONTINUITY_LOCK = (
    "【主角翡翠连续性】本片从托盘拿起、颈间/锁骨试戴、手持特写到尾镜展示的始终是同一件唯一主角翡翠"
    "（器型、底色/绿色占比与色带分布、扣头镶嵌全片前后完全一致，绝不中途变器型或变色系）。"
    "试戴或展示该吊坠时，花花颈间仅佩戴这一件主角吊坠，绝不退回或叠加 @图片1 参考图原有的绿蛋面项链。"
)


def ensure_pendant_continuity(prompt: str) -> str:
    """Guard pendant try-on prompts against reverting to @图片1's default green cabochon necklace or morphing across shots."""
    # Older completed prompts have the same heading but different final-shot wording.
    if not prompt or "【主角翡翠连续性】本片从托盘拿起" in prompt:
        return prompt
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    setup = prompt[:heading.start()] if heading else prompt
    body = prompt[heading.start():] if heading else ""
    check_text = body or prompt
    if not (_PENDANT_TRYON_RE.search(check_text) and _PENDANT_WEAR_RE.search(check_text)):
        return prompt
    # Also strip conflicting "与原有佩饰不变" phrasing in setup when trying on a pendant.
    setup = re.sub(
        r"([，、与與和])原有佩[饰飾](?:不变|不變)?",
        r"\1非颈部原有配饰不变（颈间仅戴本片正在试戴的主角吊坠，不叠加原有绿蛋面项链）",
        setup,
    )
    if heading:
        return f"{setup.rstrip()}\n\n{_PENDANT_CONTINUITY_LOCK}\n\n{body.lstrip()}"
    return f"{setup.rstrip()}\n\n{_PENDANT_CONTINUITY_LOCK}"


def _shows_paper_catalogue(prompt: str) -> bool:
    """Read shot directions only. Offering a catalogue in speech need not put one on screen."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return False
    body = SHOT_CUE_LINE_RE.sub("", _SHOT_SPEECH_RE.sub("", prompt[heading.end():]))
    for line in body.splitlines():
        if re.search(r"[电電]子|手机|手機|平板|屏幕|螢幕", line):
            continue
        picture = re.sub(r"(?:不拍|不出[现現]|不展示|不[带帶]入)[^，。；]*", "", line)
        if re.search(r"[图圖画畫][册冊]", picture):
            return True
    return False


_ADVISOR = re.compile(r"[顾顧][问問]|[销銷]售[员員]?|[导導][购購]|店[员員]")
_SHARED_SHOT = re.compile(r"同框|同[时時]出[镜鏡]|一起出[镜鏡]|双人|雙人|并肩|並肩")
_FACE_OBSCURED = re.compile(r"背[对對]镜头|背影|只[拍露见見].{0,5}手|不露[脸臉]|[脸臉]部不入[镜鏡]|不在[画畫]面")
_HOST_DIRECTION = "焦点落在花花正脸，花花看向镜头同步开口讲解，顾问在侧边闭唇示意。"
_PRODUCT_DIRECTION = "花花本人在画外继续讲解，顾问闭唇，只展示实物。"


_SENTENCE_PAUSE_RE = re.compile(r"[。！？!?]")
_CLAUSE_PAUSE_RE = re.compile(r"[，、；：,;:]")


def _shot_pacing_weight(speech_text: str, spoken_chars: int) -> float:
    """Weight a spoken shot by characters plus natural breath pauses at punctuation."""
    if spoken_chars <= 0:
        return 0.0
    sentence_breaks = len(_SENTENCE_PAUSE_RE.findall(speech_text))
    clause_breaks = len(_CLAUSE_PAUSE_RE.findall(speech_text))
    return float(spoken_chars) + sentence_breaks * 1.4 + clause_breaks * 0.6


def pace_spoken_shots(prompt: str, duration: int) -> str:
    """Use the full clip for dialogue and allocate time by spoken chars + punctuation pause weights."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return prompt
    shots = list(_SHOT_HEADING_RE.finditer(prompt, heading.end()))
    if len(shots) < 2 or any(s["start"] is None for s in shots):
        return prompt
    counts = []
    weights = []
    for i, shot in enumerate(shots):
        stop = shots[i + 1].start() if i + 1 < len(shots) else len(prompt)
        voice = _SHOT_SPEECH_RE.search(prompt, shot.end(), stop)
        text = voice["text"] if voice else ""
        n_chars = _count_spoken_chars(text) if voice else 0
        counts.append(n_chars)
        weights.append(_shot_pacing_weight(text, n_chars))
    if not sum(counts):
        return prompt
    # Older writers may still append a dedicated silent hold.
    if not counts[-1] and re.search(r"定格|闭唇微笑|閉唇微笑", prompt[shots[-1].start():]):
        prompt = prompt[:shots.pop().start()].rstrip()
        counts.pop()
        weights.pop()
    total_chars = sum(counts)
    if total_chars > spoken_limit(duration):
        raise ValueError(f"{total_chars} 字至少需要 {minimum_seconds(total_chars)} 秒，请延长时长或精简文案")
    lengths = [round((float(s["end"]) - float(s["start"])) * 1000) for s in shots]
    silent = sum(length for length, count in zip(lengths, counts) if not count)
    speech = duration * 1000 - silent
    if total_chars * 1000 > speech * TARGET_RATE:
        raise ValueError("空镜占用口播时间，请让花花在商品镜头继续画外音")
    total_weight = sum(weights) or float(total_chars)
    cuts = [0]
    acc_weight = 0.0
    pause = 0
    total_ms = duration * 1000
    for idx, (n, w, length) in enumerate(zip(counts[:-1], weights[:-1], lengths[:-1]), start=1):
        acc_weight += w
        if not n:
            pause += length
        raw_ms = pause + round(speech * acc_weight / total_weight)
        remaining = len(counts) - idx
        cut_ms = round(raw_ms / 100) * 100
        cut_ms = max(cuts[-1] + 100, min(total_ms - remaining * 100, cut_ms))
        cuts.append(cut_ms)
    cuts.append(total_ms)
    for i in reversed(range(len(shots))):
        shot = shots[i]
        times = f"{cuts[i] / 1000:.1f}–{cuts[i + 1] / 1000:.1f}"
        prompt = prompt[:shot.start("start")] + times + prompt[shot.end("end"):]
    return prompt


_SYNC_CONTRADICT_VISUAL_RE = re.compile(
    r"(?:[画畫]面[中内內])?(?:无人|無人|所有人都不)[开開]口"
    r"|(?:无|無)人物出[镜鏡]|(?:无|無)人出[镜鏡]|纯空[镜鏡]|純空[镜鏡]"
    r"|花花(?:本人)?[画畫]外音"
)
_NONFACE_ONLY_VISUAL_RE = re.compile(
    r"室外[门門][头頭]外景|[门門][头頭]外立面|桌面俯拍|正上方垂直俯拍|俯拍定[镜鏡]"
    r"|手部特[写寫]|腕部微距|单件(?:微距|特[写寫])|[盘盤]面(?:微距|特[写寫])"
)
_HUAHUA_FACE_CUE_RE = re.compile(
    r"正[脸臉]|迎[镜鏡]|面朝[镜鏡][头頭]|面向[镜鏡][头頭]|看向[镜鏡][头頭]|直[视視][镜鏡][头頭]"
    r"|花花[开開]口|花花同步|半身近景|中近景|正面近景"
)
_VO_CONTRADICT_VISUAL_RE = re.compile(
    r"花花[开開]口[讲講]解|花花同步[说說][话話]|花花迎[镜鏡][开開]口|花花看向[镜鏡][头頭]同步"
    r"|花花面[朝向][镜鏡][头頭].{0,10}(?:[开開]口|[讲講]解|同步)"
)


def storyboard_voice_and_pacing_issue(prompt: str, duration: int) -> str | None:
    """Catch voice/visual contradictions and overly fragmented micro-shots that cause drift/swallowing."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    pictures = prompt[heading.end():]
    blocks = list(_SHOT_HEADING_RE.finditer(pictures))
    if not blocks:
        return None
    for idx, block in enumerate(blocks):
        start = block.end()
        end = blocks[idx + 1].start() if idx + 1 < len(blocks) else len(pictures)
        voice = _SHOT_SPEECH_RE.search(pictures, start, end)
        if not voice or voice["speaker"] != "花花":
            continue
        visual = SHOT_CUE_LINE_RE.sub("", pictures[start:voice.start()]).strip()
        num = block.group("number") or str(idx + 1)
        is_sync = "同步" in voice[0]
        if is_sync:
            if _SYNC_CONTRADICT_VISUAL_RE.search(visual):
                return (
                    f"镜头 {num} 标为「花花同步对白」，但画面描述里写了无人开口或花花画外音，声音与画面自相矛盾；"
                    "请改为花花正脸迎镜开口，或把该镜语音标签改为「花花画外音」。"
                )
            if _NONFACE_ONLY_VISUAL_RE.search(visual) and not _HUAHUA_FACE_CUE_RE.search(visual):
                return (
                    f"镜头 {num} 画面为纯外景/俯拍/手部或商品特写（未拍到花花正脸），不能标「花花同步对白」；"
                    "请把该镜改为「花花画外音」，或改为拍清花花正脸开口。"
                )
        else:
            if _VO_CONTRADICT_VISUAL_RE.search(visual):
                return (
                    f"镜头 {num} 标为「花花画外音」，但画面描述里写了花花正脸开口讲解，容易导致对白与旁白错位；"
                    "请把该镜改为「花花同步对白」，或改写画面为花花不开口/商品动作特写。"
                )

    if duration >= 15 and len(blocks) >= 4:
        try:
            paced = pace_spoken_shots(prompt, duration)
        except ValueError:
            return None
        p_heading = SHOT_STORYBOARD_HEADING_RE.search(paced)
        if p_heading:
            p_blocks = list(_SHOT_HEADING_RE.finditer(paced, p_heading.end()))
            short_shots: list[tuple[str, float, int]] = []
            for idx, block in enumerate(p_blocks):
                if block["start"] is None or block["end"] is None:
                    continue
                stop = p_blocks[idx + 1].start() if idx + 1 < len(p_blocks) else len(paced)
                voice = _SHOT_SPEECH_RE.search(paced, block.end(), stop)
                if not voice:
                    continue
                seg_dur = round(float(block["end"]) - float(block["start"]), 2)
                n_chars = _count_spoken_chars(voice["text"])
                num = block.group("number") or str(idx + 1)
                if seg_dur < 1.2:
                    return (
                        f"镜头 {num} 仅有 {n_chars} 个发声字（折合 {seg_dur:.1f} 秒），镜头过碎极易引发音画错位与后半段吞字；"
                        "请将相邻短句合并到同一镜头，保证每个有台词镜头至少约 1.6–2.0 秒以上。"
                    )
                if seg_dur < 1.6:
                    short_shots.append((num, seg_dur, n_chars))
            if len(short_shots) >= 2:
                summary = "、".join(f"镜头 {n}({d:.1f}s)" for n, d, _ in short_shots[:3])
                return (
                    f"分镜存在多个过短碎镜头（{summary}），视频模型频繁快切容易导致对白滞后与吞字；"
                    "请合并相邻 6–8 字短句，减少碎片切镜，让每个口播镜头至少保持 1.6 秒以上。"
                )
    return None


_COMPANION_ROLE = re.compile(r"[闺閨]蜜|同行朋友|好友|懂行朋友")
_COMPANION_TONE_SPLIT = re.compile(
    r"花花[画畫]外音|[语語][气氣]|口吻|像[跟和同]|仿佛[跟和同]|带着.{0,12}(?:[语語][气氣]|口吻)"
)
_SOLO_CLOSEUP_OR_BLUR = re.compile(r"腕部微距|手部特[写寫]|近景特[写寫]|只拍.{0,12}[手腕]|背影|[虚虛]化前景|画外|畫外")


def companion_clone_risk_issue(prompt: str) -> str | None:
    """Reject frontal two-shots pairing Huahua with an unreferenced friend/companion."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    shots = list(_SHOT_HEADING_RE.finditer(prompt, heading.end()))
    for idx, shot in enumerate(shots):
        start = shot.end()
        stop = shots[idx + 1].start() if idx + 1 < len(shots) else len(prompt)
        voice = _SHOT_SPEECH_RE.search(prompt, start, stop)
        picture = SHOT_CUE_LINE_RE.sub("", prompt[start:(voice.start() if voice else stop)]).rstrip()
        if not picture or _SOLO_CLOSEUP_OR_BLUR.search(picture):
            continue
        cast = _COMPANION_TONE_SPLIT.split(picture, maxsplit=1)[0]
        if not _COMPANION_ROLE.search(cast):
            continue
        if re.search(r"花花|@[图圖]片1|@1\b|双人|雙人|并肩|並肩|同行|同框|一起", cast):
            return (
                f"镜头 {idx + 1} 安排了闺蜜/同行朋友与花花同框，极易触发视频模型将同行人复刻成主角双胞胎；"
                "请改为 @图片1 花花单人出镜边走边聊（或街景空镜配花花画外音），展厅内由花花单人看货试戴，仅在递盘时保留侧边顾问。"
            )
    return None


def bind_friend_walk(prompt: str) -> str:
    """Deprecated: frontal friend two-shots trigger Seedance identity cloning; leave prompt unchanged."""
    return prompt


def bind_advisor_shots(prompt: str) -> str:
    """Keep the speaker on Huahua when a tray handoff draws attention to the adviser."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return prompt
    shots = list(_SHOT_HEADING_RE.finditer(prompt, heading.end()))
    end = len(prompt)
    for shot in reversed(shots):
        start, stop = shot.end(), end
        end = shot.start()
        voice = _SHOT_SPEECH_RE.search(prompt, start, stop)
        if not voice or voice["speaker"] != "花花":
            continue
        visual = prompt[start:voice.start()].rstrip()
        if not _ADVISOR.search(visual) or _HOST_DIRECTION in visual or _PRODUCT_DIRECTION in visual:
            continue
        picture = re.sub(r"花花(?:本人)?(?:[画畫]外音|旁白)[，,。]?", "", visual)
        together = "花花" in picture and _SHARED_SHOT.search(picture) and not _FACE_OBSCURED.search(picture)
        if not together and "同步" in voice[0] and "花花" in picture and not _FACE_OBSCURED.search(picture):
            continue  # An existing solo line should not gain a second person from the background.
        if together:
            picture = re.sub(r"(?:[画畫]面[中内內])?(?:无人|無人|所有人都不)[开開]口[。！]?", "", picture)
            direction, label = _HOST_DIRECTION, "花花同步对白"
        else:
            if (
                "画外音" in voice[0]
                and re.search(r"[后後]方|背景|[远遠][景处處]|静候|靜候", visual)
                and re.search(r"(?:[画畫]面[中内內])?(?:无人|無人|所有人都不)[开開]口", visual)
            ):
                continue  # Background silent staff in an explicit voiceover wide shot needs no redundant suffix.
            direction, label = _PRODUCT_DIRECTION, "花花画外音"
        prompt = (prompt[:start] + picture.rstrip() + " " + direction + "\n"
                  + label + "：「" + voice["text"] + "」" + prompt[voice.end():])
    return prompt


def complete_stage2_storyboard_voice(
    video_prompt: str, profile: RegionProfile, *, is_three_ref: bool, model_id: str = "",
    pronunciation_mode: PronunciationMode = "terms",
) -> str:
    if not video_prompt.strip():
        return video_prompt
    video_prompt = bind_advisor_shots(video_prompt)
    video_prompt = ensure_pendant_continuity(
        ensure_storefront_space(ensure_mandarin_voice(video_prompt, profile, pronunciation_mode=pronunciation_mode))
    )
    video_prompt = video_prompt.replace("同步对白只对花花的口型，画面只露出花花的嘴部。", _HUAHUA_FRAMING)
    voice_notes = []
    if _HUAHUA_SPEAKER_LOCK not in video_prompt:
        voice_notes.append(_HUAHUA_SPEAKER_LOCK)
    if CATALOG_SPREAD not in video_prompt and _shows_paper_catalogue(video_prompt):
        voice_notes.append(f"【画册内页】{CATALOG_SPREAD}")
    if is_cantonese_profile(profile) and not _has_cantonese_voice_lock(video_prompt):
        audio = _storyboard_ref_tags(is_three_ref, model_id)[-1]
        voice_notes.append(f"声音总控与各段画外音只锁定 {audio}。{_CANTONESE_VOICE_LOCK}")
    if voice_notes:
        video_prompt = video_prompt.lstrip()
        header = _DURATION_HEADER_RE.match(video_prompt)
        start = header.end() if header else 0
        return f"{video_prompt[:start]}{' '.join(voice_notes)}\n\n{video_prompt[start:]}"
    return video_prompt


def build_stage2_storyboard_prompt(
    *,
    profile: RegionProfile,
    item: dict[str, Any],
    skeleton: dict[str, Any],
    model_name: str,
    ratio: str,
    is_three_ref: bool,
    revision_feedback: str = "",
    model_id: str = "",
    showcase_refs: list[dict[str, str]] | None = None,
    opening_shot: dict[str, str] | None = None,
    showroom_beat: dict[str, str] | None = None,
    showroom_elements: list[dict[str, str]] | None = None,
) -> str:
    from workflows.clean_script_engine import build_clean_stage2_prompt, select_showcase_ref_images_200

    duration = int(item["duration"])
    timeline = calculate_stage2_timeline(item)
    role_mode = "host" if (skeleton.get("role_mode") or skeleton.get("roleMode")) == "host" else "visitor"
    seed = sum(ord(c) for c in str(item.get("title") or skeleton.get("id") or "1"))
    refs_200 = (
        list(showcase_refs)
        if showcase_refs is not None
        else select_showcase_ref_images_200(
            count=2 if seed % 2 == 0 else 3,
            copywriting=str(item.get("copywriting") or combine_skeleton_copy(item)),
            title=str(item.get("title") or ""),
            focus_category=str(item.get("focus_category") or ""),
            seed=seed,
        )
    )
    # With 2–3 showcase refs attached, total images >= 4, so audio is universally @音频1
    audio_tag = "@音频1" if refs_200 or not is_three_ref or model_id in _WAN_AUDIO_ONE_MODELS else "@音频3"
    duration_header = _duration_header(duration)
    return build_clean_stage2_prompt(
        profile=profile,
        item=item,
        role_mode=role_mode,
        model_name=model_name,
        ratio=ratio,
        is_three_ref=is_three_ref,
        model_id=model_id,
        showcase_refs=refs_200,
        timeline=timeline,
        audio_tag=audio_tag,
        duration_header=duration_header,
        opening_shot=opening_shot,
        showroom_beat=showroom_beat,
        showroom_elements=showroom_elements,
        skeleton=skeleton,
        revision_feedback=revision_feedback,
    )


_STORYBOARD_SEGMENT = (
    r"(?:第一段[·•\-\s]*)?抓人[开開][场場]段?|"
    r"(?:第二段[·•\-\s]*)?[实實]力背[书書](?:[与與][货貨]品快切)?段?|"
    r"(?:第三段[·•\-\s]*)?埋[钩鉤]子收口段?|"
    r"第一段|第二段|第三段|[结結]尾定格|"
    r"客人(?:段|[视視]角)|[转轉]身(?:[镜鏡][头頭]|段)?|代言(?:段|[视視]角)|"
    r"[开開][场場]直推段?|自然[衔銜]接段?|保障[与與]收口段?|(?:尾[镜鏡])?定格"
)
_STORYBOARD_RANGE = storyboard_format.TIME_RANGE
_STORYBOARD_TIME_HEADING = re.compile(
    r"^(?:第?[一二三四五六七八九十\d]+(?:段)?[\s、.．：:｜|]+)?[*>_【\[]*\s*"
    rf"(?:(?P<shot>[镜鏡][头頭]\s*(?:\d+(?:[.-]\d+)*|[一二三四五六七八九十]+))|{_STORYBOARD_SEGMENT})"
    rf"[\s*_'`【（(\[｜|：:]*{_STORYBOARD_RANGE}"
)
_STORYBOARD_TIME_FIRST = re.compile(rf"^{_STORYBOARD_RANGE}")
_STORYBOARD_SEGMENT_SUFFIX = re.compile(
    rf"[\s*｜|：:]*({_STORYBOARD_SEGMENT})(?=$|[\s*】\]）)：:。；;｜|])"
)
_STORYBOARD_INLINE_SHOT = re.compile(rf"[。；;]\s*{_STORYBOARD_RANGE}(?=\s*[,，：:｜|、])")
SHOT_STORYBOARD_HEADING = storyboard_format.HEADING
SHOT_STORYBOARD_HEADING_RE = storyboard_format.HEADING_RE
_SHOT_HEADING_RE = storyboard_format.SHOT_RE
_SHOT_SPEECH_RE = storyboard_format.VOICE_RE
_SHOT_NO_SPEECH_RE = storyboard_format.SILENT_RE
_SPEECH_TIMELINE_RE = re.compile(
    r"(?im)^[ \t]*(?:[#*【\[]+[ \t]*)?(?:(?:口播|[台臺][词詞]|旁白)[时時][间間][轴軸]|(?:dialogue|voice-over|voiceover) timeline)\b"
)
_SUPPORTING_ROLE = storyboard_format.SUPPORTING_ROLE
_SUPPORTING_SPEECH_LABEL_RE = re.compile(
    r"(?:^|[，,。！？!?；;：:\n])\s*" + _SUPPORTING_ROLE
    + r"\s*(?P<voice>同步[对對]白|[对對]白|[画畫]外音|旁白|口播|[台臺][词詞])?"
    r"[ \t]*[：:][ \t]*(?P<quote>[「“\"])?"
)
_SUPPORTING_SPEAKS = re.compile(
    r"(?:^|[，,。；;：:\n])\s*" + _SUPPORTING_ROLE
    + r"(?:微笑[着著]?|接着|接著|面向[镜鏡][头頭]|[对對]着花花)?(?:[开開]口|[讲講]解|[发發]言|[接答]话|[说說][话話]|[说說](?=[：:「“])|[对對]口型|跟[读讀])"
)


_FACADE = re.compile(r"[门門](?:[头頭]|外|前|廊|口|楣)|店外|外立面")
_FRONT_REF = re.compile(r"@[图圖]片2(?!\d)[^@，。\n]{0,16}[门門][头頭]")
_INDOOR_DISPLAY = re.compile(
    r"展[厅廳](?:[图圖]|全景|[内內]景|[纵縱]深)|(?:展|玻璃|珠[宝寶]|[长長]|[满滿])[柜櫃]|[柜櫃][台臺檯]"
    r"|(?:工作|迎[宾賓]|展示?|前)[台臺檯]|[陈陳]列[区區]|[试試]戴[区區]"
    r"|(?:托|[货貨满滿])[盘盤]|[绒絨]托|[挑选選揀看][货貨]|[试試]戴"
    r"|(?:手持|手托|托起|[递遞]出|拿起|[举舉]起|托[着著])[^，。]{0,12}(?:翡翠|[镯鐲]|吊[坠墜]|耳[饰飾钉釘])"
    r"|(?:翡翠|[镯鐲]|吊[坠墜])[稳穩轻輕双雙手掌心]{0,3}[托举舉]"
)
_SCENE_CUT = re.compile(
    r"(?:硬|快|跳|短|[转轉])切|切(?:到|至|入|[进進过過]|回|[换換]|[镜鏡]|(?=\s*[@展室柜櫃门門]))"
    r"|[转轉][场場]至|回到|再接|接[回到入]|回展[柜櫃]|→"
)
_NOT_VISIBLE = re.compile(
    r"(?:[严嚴]禁|禁止|避免|[没沒]有|不(?:出现|出現|露|拍|[带帶]入|使用|[见見]|透拍)|[无無](?=展[柜櫃]))[^，。；\n]*"
)


def _storefront_shots(prompt: str) -> Iterator[tuple[int, str]]:
    """Only inspect pictures. Reference lists and spoken mentions are not shot directions."""
    if not _FACADE.search(prompt):
        return
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    body = prompt[heading.end():] if heading else prompt
    # The layout with no storefront binds image 2 to the showroom. Never infer a facade from its number alone.
    if _FRONT_REF.search(prompt[:heading.start()] if heading else prompt):
        body = re.sub(r"@[图圖]片2(?!\d)", "门头图", body)
        body = re.sub(r"@[图圖]片3(?!\d)", "展厅图", body)
    body = _NOT_VISIBLE.sub("", SHOT_CUE_LINE_RE.sub("", _SHOT_SPEECH_RE.sub("", body)))
    blocks = list(_SHOT_HEADING_RE.finditer(body))
    if blocks:
        for i, block in enumerate(blocks):
            end = blocks[i + 1].start() if i + 1 < len(blocks) else len(body)
            picture = body[block.start():end]
            if _FACADE.search(picture):
                yield i + 1, picture
    else:
        # Older Studio drafts use one timed line with optional inline dialogue.
        index = 0
        for line in body.splitlines():
            line = line.lstrip(" \t-*")
            timing = _STORYBOARD_TIME_HEADING.match(line)
            if _STORYBOARD_TIME_FIRST.match(line) or timing:
                index += 1
                if timing and timing["shot"]:
                    line = re.sub(r"^[｜|][^）)]*[）)][：:]", "", line[timing.end():].lstrip())
                picture = re.split(r'[「“"]|逐字口播|[台臺][词詞][：:]', line, maxsplit=1)[0]
                if _FACADE.search(picture):
                    yield index, picture
        if not index and "\n" not in body.strip() and _FACADE.search(body) and not re.search(
            r"[参參]考|[绑綁]定|@[图圖]片\d+\s*=", prompt
        ):
            yield 1, body


def storefront_scene_issue(prompt: str) -> str | None:
    """One uninterrupted spoken line may span a hard cut between exterior and interior."""
    for index, picture in _storefront_shots(storyboard_format.normalize_storyboard(prompt)):
        for scene in _SCENE_CUT.split(picture):
            if not _FACADE.search(scene):
                continue
            for match in _INDOOR_DISPLAY.finditer(scene):
                if _has_unnegated_term(scene, match.group()):
                    return (
                        f"镜头 {index} 把门头和「{match.group()}」写在同一画面。"
                        "门外只拍外立面和空手迎镜的花花，硬切到展厅内再拍陈列和选货，首句口播保持连贯；"
                        f"门头镜头的画面、表情和语气描写里也不要出现「{match.group()}」等室内挑货/展柜字眼"
                        "（回忆或感慨请改用中性表述，如「回忆过去不便时」），避免带偏视频画面。"
                    )
    return None


_WRIST_CONFLICT = re.compile(
    r"同一?(?:只|个|侧)?(?:手?腕|只手)|叠戴|[混融戴]在一起|一起佩?戴|融合|融为一体|共用表扣|连成一体|嵌入表盘"
    r"|戴(?:着)?(?:手|腕)?表的[左右]?手?腕上?(?:又|再|还)?[戴套].{0,8}镯"
)
_WRIST_PAIR = re.compile(
    r"(?:(?:手表|腕表|表)(?:和|与|跟|及|、|并|又|还|加上)(?:一只)?(?:翡翠|玉)?手?镯"
    r"|(?:手镯|玉镯|镯子|镯)(?:和|与|跟|及|、|并|又|还|加上)(?:一块)?(?:手表|腕表|表))"
)
_WRIST_PLACEMENT = re.compile(
    r"(?:[左右]手腕?|[左右]腕|手腕)上?(?:同时|还|又)?佩?戴|佩?戴(?:在|到)[左右](?:手|腕)"
)
_SAME_SIDE = re.compile(
    r"([左右])(?:手腕?|腕)(?:上|已|正)?佩?戴着?(?:一块)?(?:手|腕)?表[，,]\s*"
    r"\1(?:手腕?|腕)上?(?:又|再|还)?[戴套][^，,。；;]{0,8}镯"
)


def wrist_accessory_issue(prompt: str) -> str | None:
    """Block explicit same-wrist or fused props, not two objects sharing a frame or spoken words."""
    if not re.search(r"[镯鐲]", prompt) or not re.search(r"[表錶]", prompt):
        return None
    pictures = SHOT_CUE_LINE_RE.sub("", _SHOT_SPEECH_RE.sub("", storyboard_format.normalize_storyboard(prompt)))
    number = ""
    for line in pictures.splitlines():
        if shot := _SHOT_HEADING_RE.match(line):
            number = f"镜头 {shot['number']} "
        # Legacy inline speech is not a visual instruction.
        line = re.split(r'逐字口播|(?:口播|旁白|[画畫]外音|[对對]白|[台臺][词詞])\s*[：:]|[「“"]', line, 1)[0]
        line = simplified_speech(line)
        conflict = bool(_SAME_SIDE.search(line))
        for clause in re.split(r"[，,。；;！？]", line):
            if "镯" not in clause or not re.search(r"表(?!现|情|面|示|达|演)", clause):
                continue
            if re.search(r"严禁|禁止|避免|切勿|不[能可得许戴要与跟叠同融共]|绝不|分腕|分别|不同|摘|取下|拿掉|换成", clause):
                continue
            if _WRIST_CONFLICT.search(clause) or (_WRIST_PAIR.search(clause) and _WRIST_PLACEMENT.search(clause)):
                conflict = True
                break
        if conflict:
            return f"{number}手表和手镯不能同腕或融合。右腕戴表、左腕戴镯，或先摘表再在右腕戴镯。"
    return None


def ensure_storefront_space(prompt: str) -> str:
    """Keep the physical separation in the actual render prompt, even if the writer omits it."""
    if STOREFRONT_SPACE in prompt or not next(_storefront_shots(prompt), None):
        return prompt
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    header = _DURATION_HEADER_RE.match(prompt)
    offset = heading.start() if heading else header.end() if header else 0
    return f"{prompt[:offset]}{STOREFRONT_SPACE}\n\n{prompt[offset:]}"


def huahua_speaker_issue(copy: str, prompt: str = "") -> str | None:
    """Check who speaks, independently of whether co-stars' faces are visible."""
    prompt = storyboard_format.normalize_storyboard(prompt)
    if _SUPPORTING_SPEECH_LABEL_RE.search(copy):
        return "请将配角台词改成花花的转述，拾花集口播由花花一人完成"
    for line in prompt.splitlines():
        label = _SUPPORTING_SPEECH_LABEL_RE.match(line.lstrip(" \t-*【"))
        if label and (label["voice"] or label["quote"]):
            return "请将配角的对白或旁白改成花花口播，配角在镜头里只做无声动作"
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if heading:
        shots = prompt[heading.end():]
        blocks = list(_SHOT_HEADING_RE.finditer(shots))
        for index, block in enumerate(blocks):
            end = blocks[index + 1].start() if index + 1 < len(blocks) else len(shots)
            # Do not treat Huahua recounting a customer's words or inline pinyin cues as a second speaker.
            picture = SHOT_CUE_LINE_RE.sub("", _SHOT_SPEECH_RE.sub("", shots[block.end():end]))
            label = _SUPPORTING_SPEECH_LABEL_RE.search(picture)
            if _SUPPORTING_SPEAKS.search(picture) or (label and (label["voice"] or label["quote"])):
                return f"镜头 {block['number']} 安排了配角开口或跟读。配角可同框露脸，只有花花说话。"
    return None


def _shot_dialogue_text(text: str) -> str:
    return "".join(char for char in text if unicodedata.category(char)[0] in "LMN")


def _spoken_turns(copy: str, prompt: str) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    speaker = "花花"
    start = 0
    for match in storyboard_format.copy_speaker_pattern(prompt).finditer(copy):
        if text := copy[start:match.start()].strip():
            turns.append((speaker, text))
        speaker, start = match[1], match.end()
    if text := copy[start:].strip():
        turns.append((speaker, text))
    return [
        (role, "".join(text for _, text in group))
        for role, group in itertools.groupby(turns, key=lambda turn: turn[0])
    ]


def validate_shot_dialogue(
    prompt: str, copy: str, *, keep_opening: bool = False,
) -> list[str]:
    """Check only the written shot dialogue, not a rendered video's audio."""
    prompt = storyboard_format.normalize_storyboard(prompt)
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return ["请用【逐镜分镜】，把每镜台词写在对应画面下面"]
    shots = prompt[heading.end():]
    blocks = list(_SHOT_HEADING_RE.finditer(shots))
    if not blocks or shots[:blocks[0].start()].strip():
        return ["首镜前有未识别的文字或缺少画面。请把全片说明放在【逐镜分镜】前，第一镜写成「镜头 1：画面描述」。"]
    if _SHOT_SPEECH_RE.search(prompt, 0, heading.start()) or _SPEECH_TIMELINE_RE.search(prompt):
        return ["只在对应镜头下列台词，去掉镜头之外的口播总表"]

    spoken: list[tuple[str, str]] = []
    for index, block in enumerate(blocks):
        if int(block["number"]) != index + 1:
            return [f"镜头编号应为 {index + 1}，实际为 {block['number']}，请检查重复或漏号"]
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(shots)
        body = shots[block.end():end]
        if storyboard_format.unparsed_label(body):
            return [f"镜头 {index + 1} 有额外或无法识别的镜头或台词行，请逐镜核对"]
        voices = list(_SHOT_SPEECH_RE.finditer(body))
        silent = list(_SHOT_NO_SPEECH_RE.finditer(body))
        if len(voices) + len(silent) != 1:
            return [f"镜头 {index + 1} 须有一行对应的对白、画外音或无台词"]
        if voices:
            spoken.append((voices[0]["speaker"], voices[0]["text"]))

    if keep_opening and spoken:
        if _shot_dialogue_text(first_sentence(spoken[0][1])) != _shot_dialogue_text(first_sentence(copy)):
            return ["首句须在第一段口播里完整说完。画面可切换，不要把首句拆成短句或分到多条台词。"]

    actual = [
        (role, _shot_dialogue_text("".join(text for _, text in group)))
        for role, group in itertools.groupby(spoken, key=lambda turn: turn[0])
    ]
    expected = [(role, _shot_dialogue_text(text)) for role, text in _spoken_turns(copy, prompt)]
    return [] if actual and actual == expected else ["各镜台词合起来须和定稿逐字一致，保持顺序与说话人，不漏句、不重复"]


def replace_shot_dialogue(prompt: str, copy: str) -> str | None:
    """Project edits onto existing shot boundaries, preserving the speaker in each shot."""
    prompt = storyboard_format.normalize_storyboard(prompt)
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    lines = itertools.groupby(_SHOT_SPEECH_RE.finditer(prompt, heading.end()), key=lambda line: line["speaker"])
    groups = [(role, list(group)) for role, group in lines]
    turns = _spoken_turns(copy, prompt)
    if [role for role, _ in groups] != [role for role, _ in turns]:
        return None
    replacements: list[tuple[int, int, str]] = []
    for (_, matches), (_, text) in zip(groups, turns, strict=True):
        text = re.sub(r"\s*\n\s*", " ", text).strip()
        old_parts = [line["text"] for line in matches]
        old_text = "".join(old_parts)
        opcodes = SequenceMatcher(None, old_text, text, autojunk=False).get_opcodes()
        cuts = [0]
        offset = 0
        for part in old_parts[:-1]:
            offset += len(part)
            for _, old_start, old_end, new_start, new_end in opcodes:
                if old_start <= offset <= old_end and old_start < old_end:
                    fraction = (offset - old_start) / (old_end - old_start)
                    cuts.append(round(new_start + fraction * (new_end - new_start)))
                    break
        cuts.append(len(text))
        for match, (left, right) in zip(matches, itertools.pairwise(cuts), strict=True):
            part = text[left:right].strip()
            if _shot_dialogue_text(part):
                replacements.append((*match.span("text"), part))
            else:
                replacements.append((*match.span(), "无台词"))
    for a, b, text in reversed(replacements):
        prompt = prompt[:a] + text + prompt[b:]
    return prompt if not validate_shot_dialogue(prompt, copy) else None


def _storyboard_time_windows(video_prompt: str) -> list[tuple[float, float]]:
    windows: list[tuple[float, float, bool]] = []
    for line in video_prompt.splitlines():
        line = line.lstrip(" \t-+>#*_`【[|")
        heading = _STORYBOARD_TIME_HEADING.match(line)
        if heading:
            is_segment = heading.group("shot") is None
        else:
            heading = _STORYBOARD_TIME_FIRST.match(line)
            if not heading:
                continue
            is_segment = _STORYBOARD_SEGMENT_SUFFIX.match(line, heading.end()) is not None
        windows.append((float(heading["start"]), float(heading["end"]), is_segment))
        for shot in _STORYBOARD_INLINE_SHOT.finditer(line, heading.end()):
            windows.append((float(shot["start"]), float(shot["end"]), False))

    # Keep document order. A heading with detailed shots must also agree with those shots.
    result: list[tuple[float, float]] = []
    current_segment: tuple[float, float] | None = None
    segment_shots: list[tuple[float, float]] = []
    for start, end, is_segment in [*windows, (0.0, 0.0, True)]:
        if current_segment is not None and (is_segment or start >= current_segment[1]):
            if segment_shots and not _timeline_covers_checkpoints(segment_shots, list(current_segment)):
                return []
            result.extend(segment_shots or [current_segment])
            current_segment = None
            segment_shots.clear()
        if is_segment:
            current_segment = (start, end)
        elif current_segment is None:
            result.append((start, end))
        else:
            segment_shots.append((start, end))
    return result


def _timeline_covers_checkpoints(actual: list[tuple[float, float]], expected: list[float], tol: float = 0.25) -> bool:
    """Verify a continuous, ordered sequence of shots across each required boundary."""
    index = 0
    for segment_start, segment_end in itertools.pairwise(expected):
        first = index
        end = segment_start
        while index < len(actual):
            shot_start, shot_end = actual[index]
            if abs(shot_start - end) > tol or shot_end <= shot_start or shot_end <= end:
                return False
            end = shot_end
            index += 1
            if end >= segment_end - tol:
                break
        if index == first or abs(end - segment_end) > tol:
            return False
    return bool(actual) and index == len(actual)


def storyboard_time_issue(prompt: str, duration: int) -> str | None:
    """Check timed shots, without imposing segment boundaries on freely edited storyboards."""
    prompt = storyboard_format.normalize_storyboard(prompt)
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    shots = list(_SHOT_HEADING_RE.finditer(prompt, heading.end()))
    if not shots:
        return "请在【逐镜分镜】下按顺序列出镜头"
    timed = [(float(s["start"]), float(s["end"])) for s in shots if s["start"] is not None]
    if not timed:  # Some platforms use ordered, untimed shots.
        return None
    if len(timed) != len(shots):
        return "部分镜头缺少时间，请逐镜补齐起止秒数"
    if not _timeline_covers_checkpoints(timed, [0.0, float(duration)], tol=0.001):
        return f"镜头时间须从 0 秒连续覆盖至 {duration} 秒，不留间隔、不重叠"
    return None


def _find_line_or_clauses_in_order(script: str, line: str, start_pos: int) -> int:
    """Match a spoken segment verbatim OR as ordered fast-cut voiceover clauses."""
    found = script.find(line, start_pos)
    if found >= 0:
        return found + len(line)
    clauses = [c for c in re.split(r"[，,。！？!?；;、]+", line) if len(c) >= 2]
    if not clauses:
        return -1
    pos = start_pos
    for clause in clauses:
        hit = script.find(clause, pos)
        if hit < 0:
            return -1
        pos = hit + len(clause)
    return pos


def validate_stage2_storyboard(
    video_prompt: str,
    item: dict[str, Any],
    profile: RegionProfile,
    *,
    is_three_ref: bool,
    model_id: str = "",
) -> list[str]:
    issues = []
    if issue := spoken_issue({**item, "video_prompt": video_prompt}, profile):
        issues.append(issue)
    normalized = video_prompt.translate(str.maketrans({"圖": "图", "頻": "频"}))
    actual_refs = set(re.findall(r"@(?:图片|音频)\d+", normalized))
    if actual_refs != set(_storyboard_ref_tags(is_three_ref, model_id)):
        issues.append("参考素材标签缺失或混用了其他标签")
    script = re.sub(r"\s+", "", video_prompt)
    position = 0
    for field in SKELETON_COPY_FIELDS:
        line = re.sub(r"\s+", "", str(item.get(field) or ""))
        next_pos = _find_line_or_clauses_in_order(script, line, position) if line else -1
        if next_pos < 0:
            issues.append(f"分镜必须顺序逐字保留定稿 {field}")
        else:
            position = next_pos
    points = calculate_stage2_timeline(item)
    expected = list(dict.fromkeys([0.0, *points.values(), float(item["duration"])]))
    if not _timeline_covers_checkpoints(_storyboard_time_windows(video_prompt), expected):
        checkpoints = " → ".join(f"{point:.1f}" for point in expected)
        issues.append(f"镜头时间须连续、无明显重叠，并依次经过开场、转场和收尾切点（{checkpoints} 秒）")
    hits = [term for term in PROMPT_FORBIDDEN_TERMS if term in video_prompt]
    hits.extend(term for term in PROMPT_FORBIDDEN_UNNEGATED_TERMS if _has_unnegated_term(video_prompt, term))
    if hits:
        issues.append(f"分镜出现 2.1 视觉禁词：{'、'.join(hits)}")
    if is_cantonese_profile(profile) and not _has_cantonese_voice_lock(video_prompt):
        issues.append("香港分镜须显式锁定花花本人音色的跨语种粤语旁白")
    if fact_issue := showroom_fact_issue({"video_prompt": video_prompt}, profile):
        issues.append(fact_issue)
    return issues
