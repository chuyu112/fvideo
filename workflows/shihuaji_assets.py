# ruff: noqa: E501
"""Domain assets, 11-market presets, 24 master templates, LLM routing catalog & 2.1 SOP gates for shihuaji workflow."""

from __future__ import annotations

import fcntl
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

from workflows.product_showcase_library import (
    extract_copy_categories,
    format_showcase_shots_for_prompt,
    select_showcase_shots,
)
from workflows.wardrobe_quality import load_ratings, rating_for_path, recommendation_weight

SHIHUAJI_SHOWROOM_AREA = "超过三千平方米"
TAIWAN_COPY_RULE = "台灣版面向全台灣姐姐，正常大白話說話不刻意拗方言，自然輪換留言口令免費發最新畫冊。"
_TAIWAN_ONLINE_PURCHASE_RE = re.compile(
    r"(?:[網网](?:[路絡络]上?|上)|[線线]上)(?:直接|先|就能)?(?:挑|[選选買买購购]|下[單单]|直[賣卖營营])"
)
# Use rounded-down local thresholds for natural speech (3,000 m² is 907.5 坪 or about 32,292 ft²).
SHOWROOM_AREA_BY_UNIT = {
    "坪": "三百坪",
    "平方呎": "",
    "平方尺": "千平米",
    "方尺": "千平米",
    "平方英尺": "千平米",
    "平方米": "千平米",
}
SHIHUAJI_BRAND_ORIGIN = (
    "货源说「缅甸源头翡翠」或直接说「源头翡翠」、产地直营。"
    "原版原句：「全是缅甸源头，天然真翡翠」「全是产地直营批发价」「就是拾花集珠宝，产地源头，直营拿货仓」「源头工坊直出」。"
    "非访客直接推荐时，可自然加上公司实体实力背书：「缅甸翡翠源头直营，公司在广东四会专业做翡翠二十年」（原料产地永远是缅甸翡翠，严禁把原料说成「广东源头」「廣東源頭」「四会源头」「四會源頭」；口播用中文「二十年」，禁用阿拉伯数字）。"
    "母版里涉及「广东源头/四会源头」一律改为「缅甸源头翡翠」或「源头翡翠」。"
    "翡翠只讲强信任：用肯定句，不要质疑，不要反问，不要猜测，口播不要写问号。"
)
SHIHUAJI_SHOWROOM_RULES = (
    "【叙事多元化随机 × 展厅与源头直发分流 × 商业地产常识】："
    "（1）叙事结构必须多元化随机，绝不是每条都写成「来客/访客去逛展厅」。"
    "只有开头以「来客/顾客到店逛展」视角切入时才写展厅；若不是访客逛展，而是直接面向当地姐姐介绍品牌"
    "（例如「某某的姐姐注意了，拾花集珠宝，缅甸翡翠源头直营，公司在广东四会专业做翡翠二十年」），"
    "就讲翡翠和品牌本身，不用交代购买渠道或报展厅面积，也严禁在口播里说「网上购买/线上直卖/线上选好」等生硬网购词。"
    f"（2）三千平米超大展厅（{SHIHUAJI_SHOWROOM_AREA} / 台灣郊區九百多坪）仅限于泰国曼谷、台湾郊区等特定大场地，绝不可一刀切统一套用到所有地区！"
    "香港、新加坡寸土寸金，展厅面积不可能跟台湾郊区比（严禁把香港写成三万二千呎、新加坡写成三万两千平方尺）；"
    "加拿大、澳大利亚等海外地区即便开设展厅也就几百平米精品空间。符合当地商业常识才真实可信。"
    "（3）即使在曼谷/台湾郊区且确实是来客视角，也不要每条都报面积（同批最多一条点到为止），"
    "并且【严禁前置超长定语腔】：绝对禁止说「面积超过XXXX的展厅/拾花集」「专程去超过XXXX的展厅」这种假话！"
    "确需提面积必须拆成自然短句先说地方再说规模，例如：「表姐带我去拾花集珠宝，展厅很大，有九百多坪」「我专程去了拾花集珠宝，展厅就在曼谷，有三千多平，很阔气」（香港则写精致好逛/一两千呎或不报面积）。"
    "（4）美国、加拿大、新加坡、马来西亚、英国、澳洲等没有单独确认本地门店的地区，禁止把国家名直接接在「展厅」前面，"
    "也禁止编造「搭早班机飞去展厅」「连线几万平方尺源头展厅」等违和台词，直接自然走线上自然光实拍选货、源头直发、包邮到家。"
)

# =============================================================================
# 1. 11-Market Localization Matrix (拾花集 2.1 SOP Chapter 6.3)
# =============================================================================


@dataclass(frozen=True)
class RegionProfile:
    id: str
    name: str
    flag: str
    script_type: str  # 繁體中文 / 简体中文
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

    def localization_block(self) -> str:
        """Render the region-driven 6-pillar localization contract (copy -> prompt -> video)."""
        return (
            f"- 对白与旁白语言：{self.dialogue_language or self.tone_guide}\n"
            f"- 地区人物发型审美：{self.hairstyle_guide or '自然清爽、贴合当地日常审美的发型（绑定@图片1主讲人时严格保持参考图原貌，此规范作用于同框客人/路人/氛围群像）'}\n"
            f"- 地区气候与服饰穿搭：{self.wardrobe_guide or '贴合当地气候季节与高端珠宝客群审美的轻奢、低调贵气、务实稳重穿搭（轻薄高档面料、剪裁挺括，严禁宽松棉麻睡衣感与拖鞋；绑定@图片1主讲人时遵循原貌，同框客人/顾问须严格贴合本规范）'}\n"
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
        currency="新台幣（口播自然說「幾千塊 / 幾萬塊台幣」，嚴禁阿拉伯數字）",
        tone_guide=(
            "正常通用大白話（繁體中文，不刻意說方言或裝台灣腔，說話爽快直接有帶貨衝擊力）。"
            "用肯定句把信任說死，不要質疑、不要反問、不要寫問號，絕不把翡翠混稱為玉。"
        ),
        local_cues="台北/新北/桃園/台中/台南/高雄生活圈。台灣有實體門市與展廳，緬甸翡翠源頭直營、公司在廣東四會專業做翡翠二十年，嫌百貨專櫃差價高（不提網購/線上買）。",
        default_selected=False,
        landmarks="台北101晴空或璀璨夜景、信義區豪華商業大道與精品商圈天際線（周邊招牌自然虛化無亂碼）",
        area_unit="坪",
        cities="台北、新北、桃園、台中、台南、高雄、基隆",
        pain_points_and_angle=(
            "貨源按原版說：全是緬甸源頭、天然真翡翠，產地直營批發價，公司在廣東四會專業做翡翠二十年。"
            "嫌百貨專櫃中間差價高。【素材池·每條只需挑 1 個核心爽點講透】："
            "同樣預算能挑到更透的翡翠 / 緬甸源頭直營、廣東四會二十年、自然光實拍 / 幾千塊台幣就能入手天然翡翠。"
            "不要把原版改成「有沒有處理過，光看水頭哪看得出來」。"
        ),
        cta_style="底下留言「畫冊」，我發給你。",
        region_markers=(
            "台湾", "台灣", "台北", "臺北", "新北", "桃园", "桃園", "台中", "臺中",
            "台南", "臺南", "高雄", "基隆", "台币", "台幣", "宝岛", "寶島",
        ),
        is_overseas_direct_ship=False,
        showroom_location="台灣",
        showroom_area_text="三百坪",
        showroom_scale_note="展廳在台灣，需提面積時自然說三百坪（或三百多坪）；主理人直接推薦時聚焦貨品與源頭直營，不寫展廳不報面積，也絕不喊「線上直賣/線上選好/網上買」。",
        dialogue_language="正常通用普通話自然口播（不刻意裝台灣腔或方言，100% 保留花花本人清晰普通話原聲），配繁體中文字幕（可選繁英雙語）",
        hairstyle_guide="溫婉精緻自然微捲長髮、俐落低盤髮或質感鎖骨髮，偏日台系柔和光澤層次與自然黑棕髮色，端莊講究不邋遢",
        wardrobe_guide="台系亞熱帶輕奢、低調貴氣、務實穩重的高端珠寶客群穿搭（輕薄高檔面料為主）：剪裁俐落的重磅桑蠶絲襯衫配高腰垂感西裝褲、收腰醋酸/真絲連衣裙、細膩冰絲/精紡薄針織開衫、精緻小香風薄款外套或真絲提花輕新中式，搭配精緻耳飾、小號皮質手袋與低跟鞋/樂福鞋（男士為高支棉商務襯衫或精紡針織 POLO 衫配西褲）；嚴禁寬鬆皺感棉麻/亞麻家居服、睡衣感套裝與平底拖鞋，杜絕厚重冬裝",
        street_and_scenes="台北信義區 101 豪華商業大道、敦南/仁愛頂級精品商圈、現代高端百貨與甲級商廈大堂、開闊大氣的豪華旗艦展廳與私享珠寶會所（嚴禁老舊小巷與窄騎樓）",
    ),
    RegionProfile(
        id="sg",
        name="新加坡",
        flag="🇸🇬",
        script_type="简体中文",
        currency="新币（口播自然用「几百新币 / 五百新币起 / 几千新币」，严禁阿拉伯数字）",
        tone_guide=(
            "正常通用大白话（不要刻意说方言，说话爽快直接有带货冲击力，可自然带新币、乌节路、狮城、逛Mall等大家都懂的当地说法）。"
        ),
        local_cues="乌节路/武吉知马/实龙岗/裕廊/淡滨尼/榜鹅华人圈，嫌乌节路商场铺租贵、看重天然真货；可自然写新加坡线下看货体验或源头直发包邮到家（不提网购/线上买），不报三千平米/三万两千平方尺超大面积，不编造请假跨岛等刻意剧情。",
        default_selected=False,
        landmarks="滨海湾金沙天际线、鱼尾狮晴空或夜景、乌节路繁华绿荫街景（周边店招自然虚化无乱码）",
        area_unit="平方尺",
        cities="新加坡、狮城、乌节路、武吉知马、实龙岗、裕廊、淡滨尼、榜鹅",
        pain_points_and_angle=(
            "新加坡店租人工贵导致乌节路专柜价格翻倍、怕买假货；"
            "主打缅甸翡翠源头直营、自然光看实物、配鉴定证书，线下到店体验或直接包邮寄到家皆可（不提网购/线上选货，不报三千平米/三万两千平方尺超大面积）。"
        ),
        cta_style="底下留言「六六六 / 八八八 / 加一 / 画册 / 品类词」，发你最新翡翠画册和报价（不用刻意留言要地址）",
        region_markers=(
            "新加坡", "狮城", "獅城", "乌节路", "烏節路", "滨海湾", "濱海灣",
            "武吉知马", "实龙岗", "裕廊", "淡滨尼", "榜鹅", "新币",
        ),
        is_overseas_direct_ship=True,
        showroom_location="新加坡",
        showroom_scale_note="新加坡寸土寸金，可自然写线下展厅看货体验，但绝不可套用三千平米或三万两千平方尺大展厅数字；非访客品牌直推时走缅甸翡翠源头直营、自然光实拍包邮到家，严禁喊「线上直卖/线上选好/网上买」",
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
        currency="港幣（口播用「幾千港幣起 / 源頭直營價」，嚴禁阿拉伯數字）",
        tone_guide=(
            "地道香港粵語（繁體中文），像香港本地姐妹自然傾偈，口氣真誠爽快（嚴禁混稱玉/玉石）。"
        ),
        local_cues="港島/九龍/新界/中環/尖沙咀/銅鑼灣/沙田，商場金行舖租天價搞到差價翻倍，與緬甸源頭一關之隔。",
        default_selected=False,
        landmarks="維多利亞港天際線、中環或尖沙咀現代街景、雙層紅的士與叮叮車遠景（招牌自然虛化無亂碼）",
        area_unit="平方呎",
        cities="香港、港島、九龍、新界、中環、尖沙咀、銅鑼灣、沙田",
        pain_points_and_angle=(
            "香港舖租天價搞到金行珠寶行價高；主打「同緬甸源頭一關之隔，拾花集珠寶源頭供貨送到香港屋企，"
            "平過香港珠寶行一半以上、自然光實拍、跟權威證書」。"
        ),
        cta_style="底下留言「畫冊 / 加一 / 翡翠」，我發給你最新翡翠畫冊（不用刻意留言要地址）",
        region_markers=(
            "香港", "港岛", "港島", "九龙", "九龍", "新界", "中环", "中環",
            "尖沙咀", "铜锣湾", "銅鑼灣", "沙田", "维港", "維港", "港币", "港幣", "港紙", "港纸",
        ),
        is_overseas_direct_ship=True,
        showroom_location="香港",
        showroom_scale_note="香港寸土寸金，展廳面積絕不可能跟台灣郊區或曼谷的三千平米（三萬二千呎）一樣！來客逛展可寫展廳精緻雅致、私密好挑，或克制提一兩千呎（拆短句，嚴禁面積當前綴）；非訪客直接推薦則講源頭供貨與包郵送到屋企，不寫展廳不報面積，絕不喊「線上買/網上揀」",
        dialogue_language="地道香港粵語（廣東話）自然口播（跨語種復刻花花本人清亮音色講粵語），配繁體中文字幕",
        hairstyle_guide="貴氣精緻港風名媛髮型：飽滿光澤波浪大捲髮、優雅高定低盤髮或俐落立體鎖骨髮，妝容精緻明艷有高級氣場",
        wardrobe_guide="香港富婆/名媛貴婦奢華穿搭（高定質感面料為主）：精緻粗花呢小香風套裝、重磅真絲/緞面優雅洋裝、剪裁挺括的高定淺色/香檳色西裝外套或羊絨披肩、華雅重磅真絲/宋錦盤扣新中式，搭配精緻鑽石/珍珠耳環、頂級質感小號皮質手袋與尖頭高跟鞋/精緻低跟鞋（男士為高定西裝或挺括高支商務襯衫）；嚴禁休閒居家感、寬鬆皺感棉麻或平底拖鞋",
        street_and_scenes="維多利亞港璀璨天際線、中環置地廣場與尖沙咀海港城一線豪華商業大道、頂級奢侈品商圈摩天樓、氣派奢華的香港商業區旗艦珠寶展廳與高層私享會所（嚴禁老舊窄巷與社區小街鋪）",
    ),
    RegionProfile(
        id="my",
        name="马来西亚",
        flag="🇲🇾",
        script_type="简体中文",
        currency="马币/令吉（口播用「几百马币起」，严禁阿拉伯数字）",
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
        currency="泰铢（口播用「几千泰铢起 / 缅甸源头直营一手价」，严禁阿拉伯数字）",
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
        showroom_area_text="超过三千平方米",
        showroom_scale_note="仅限曼谷特定大场地展厅（超过三千平方米）；非访客线上直卖时不写展厅不报面积，提面积必须拆短句绝不放门店前缀",
        dialogue_language="在泰华人温和真诚自然华语，简体中文配中英双语字幕",
        hairstyle_guide="热带温润光泽长发、优雅盘发或柔和斜刘海齐肩发",
        wardrobe_guide="曼谷热带轻奢低调贵气穿搭（轻薄高档面料为主）：剪裁利落的重磅真丝短袖/无袖收腰裙装、米白/香槟色醋酸轻奢套装或真丝薄缎新中式短袖，配精致耳饰与皮质手袋（严禁宽松棉麻家居服、平底拖鞋及大衣毛衣）",
        street_and_scenes="曼谷暹罗高端商场与轻轨街景、湄南河夜景、热带棕榈商业区、高端酒店大堂与曼谷三千平米拱顶展厅",
    ),
    RegionProfile(
        id="ca",
        name="加拿大",
        flag="🇨🇦",
        script_type="简体中文",
        currency="加币（口播用「几百加币起 / 源头直营价」，严禁阿拉伯数字）",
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
        showroom_scale_note="加拿大即便未来开设展厅也就几百平米精品空间，绝不可套用三千平米大展厅数字；默认直接走缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年、自然光实拍包邮到家",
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
        currency="澳币（口播用「几百澳币起 / 源头直营价」，严禁阿拉伯数字）",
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
        showroom_scale_note="澳大利亚即便未来开设展厅也就几百平米精品空间，绝不可套用三千平米大展厅数字；默认直接走缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年、自然光实拍包邮到家",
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
        currency="美元/美金（口播用「几百美金起 / 不到当地珠宝店三分之一价」，严禁阿拉伯数字）",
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
        currency="英镑（口播用「几百英镑起 / 不到专柜三分之一价」，严禁阿拉伯数字）",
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
        currency="日元（口播用「几万日元起 / 不到银座专柜三分之一价」，严禁阿拉伯数字）",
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
        dialogue_language="在日华人精致克制、细腻礼貌自然华语，配中英或中日双语字幕",
        hairstyle_guide="日系轻盈空气感低盘发、温柔层次锁骨发或整洁自然齐肩直发",
        wardrobe_guide="日系极简通勤轻奢穿搭：低饱和莫兰迪色羊绒针织、垂感风衣、精致真丝衬衫或雅致轻新中式",
        street_and_scenes="东京铁塔/晴空塔晴空、银座与表参道极净斑马线与林荫街景、日文竖排店招（自然虚化）、精致咖啡馆与源头展厅",
    ),
    RegionProfile(
        id="nz",
        name="新西兰",
        flag="🇳🇿",
        script_type="简体中文",
        currency="纽币（口播用「几百纽币起 / 源头直营价」，严禁阿拉伯数字）",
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
    key = region_id_or_name.strip()
    lowered = key.lower()
    if lowered in {"泰國", "泰国曼谷", "泰國曼谷", "曼谷", "bangkok", "thailand"}:
        lowered = "th"
    elif lowered in {"台灣", "臺灣", "taiwan"}:
        lowered = "tw"
    for profile in PRESET_REGIONS:
        if profile.id == lowered or profile.name == key:
            return profile
    return RegionProfile(
        id=f"custom_{abs(hash(key)) % 100000}",
        name=key,
        flag="🌏",
        script_type="简体中文",
        currency="当地货币（口播不用阿拉伯数字，强调缅甸源头直营一手价）",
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
        dialogue_language=f"面向{key}当地华人的自然亲切母语/华语口播，配适合当地的双语字幕",
        hairstyle_guide=f"贴合{key}气候与当地高端客群审美的精致利落发型",
        wardrobe_guide=f"贴合{key}气候季节与高端珠宝客群审美的轻奢、低调贵气、务实稳重穿搭（轻薄高档面料、剪裁利落，严禁宽松棉麻睡衣感、平底拖鞋及违背当地气候的衣着）",
        street_and_scenes=f"{key}标志性地标街景、当地日常商业街区与拾花集源头展厅",
    )


def list_preset_regions() -> list[dict[str, Any]]:
    return [r.to_dict() for r in PRESET_REGIONS]


# =============================================================================
# 2. 24 Master Templates Parser (P01-P12 + Z01-Z12)
# =============================================================================

DEFAULT_TEMPLATES_MD = Path(__file__).resolve().parent.parent / "docs" / "拾花集24条终版提示词合集_老彭12条+张圆圆12条.md"
_TEMPLATE_CACHE: dict[str, Any] = {"mtime": None, "items": []}


def _extract_copywriting_from_prompt(prompt: str) -> str:
    matches = re.findall(r"：\s*\{([^{}]+)\}", prompt)
    if not matches:
        matches = re.findall(r"\{([^{}]{6,})\}", prompt)
    return "".join(m.strip() for m in matches if m.strip())


def _extract_hook_from_copy(copywriting: str) -> str:
    m = re.split(r"[！？。?!]", copywriting.strip(), maxsplit=1)
    first = m[0].strip() if m else copywriting[:24]
    if len(first) < len(copywriting.strip()):
        end_char = copywriting.strip()[len(first)]
        return first + end_char
    return first


def load_master_templates(md_path: Path | None = None) -> list[dict[str, Any]]:
    path = md_path or DEFAULT_TEMPLATES_MD
    if not path.is_file():
        return []
    mtime = path.stat().st_mtime
    if _TEMPLATE_CACHE["mtime"] == mtime and _TEMPLATE_CACHE["items"]:
        return list(_TEMPLATE_CACHE["items"])

    text = path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"^##\s+((?:P|Z)\d{2})｜(.+?)\n(.*?)```text\n(.*?)\n```",
        re.MULTILINE | re.DOTALL,
    )
    templates: list[dict[str, Any]] = []
    for match in pattern.finditer(text):
        tid = match.group(1).strip()
        title = match.group(2).strip()
        meta_block = match.group(3)
        prompt_body = match.group(4).strip()

        dur_m = re.search(r"\*\*`?(\d+)s`?\*\*", meta_block)
        duration = int(dur_m.group(1)) if dur_m else 21
        ref_mode = 4 if ("图片3" in prompt_body or "音频4" in prompt_body) else 3
        series = "P系列" if tid.startswith("P") else "Z系列"
        copywriting = _extract_copywriting_from_prompt(prompt_body)
        hook = _extract_hook_from_copy(copywriting)

        templates.append(
            {
                "id": tid,
                "series": series,
                "title": title,
                "duration": duration,
                "ref_mode": ref_mode,
                "hook": hook,
                "copywriting": copywriting,
                "video_prompt": prompt_body,
            }
        )

    _TEMPLATE_CACHE["mtime"] = mtime
    _TEMPLATE_CACHE["items"] = templates
    return list(templates)


def list_master_template_summaries(md_path: Path | None = None) -> list[dict[str, Any]]:
    return [
        {
            "id": t["id"],
            "series": t["series"],
            "title": t["title"],
            "duration": t["duration"],
            "ref_mode": t["ref_mode"],
            "hook": t["hook"],
        }
        for t in load_master_templates(md_path)
    ]


def get_master_template(template_id: str, md_path: Path | None = None) -> dict[str, Any] | None:
    key = template_id.strip().upper()
    if not key:
        return None
    for t in load_master_templates(md_path):
        if t["id"] == key:
            return dict(t)
    return None


# =============================================================================
# 3. Unified LLM Model Catalog (Codex + AG 反重力 + Active Microkernel Providers)
# =============================================================================

DEFAULT_LLM_MODEL = "gpt-6.2-sol"
DEFAULT_REASONING_EFFORT = "xhigh"
CODEX_REASONING_EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra"]

AGY_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "agy:gemini-4-neon",
        "family": "gemini-4-neon",
        "provider_key": "agy.neon4",
        "provider": "agy",
        "name": "AG 反重力 · Gemini 4 Neon（推荐）",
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

# Official `grok` CLI catalog. Default slug is the unauthenticated `grok models` default
# (grok 1.0.104 / c886b8920efa). grok-4.7 is documented by the same binary as a `-m` id
# but was not listed until a logged-in `grok models` check. Efforts match `--reasoning-effort`.
GROK_BUILD_EFFORTS = ["low", "medium", "high", "xhigh"]
GROK_BUILD_MODEL_CATALOG: list[dict[str, Any]] = [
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
    {
        "id": "grok:grok-4.7",
        "slug": "grok-4.7",
        "provider": "grok_build",
        "name": "Grok 4.7 (Grok Build)",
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
    return slug.startswith(("agy:", "agy.", "gemini-", "claude-"))


def resolve_agy_model(llm_model: str, reasoning_effort: str = DEFAULT_REASONING_EFFORT) -> str:
    raw = (llm_model or "").strip()
    if raw.lower().startswith("agy:"):
        raw = raw[4:].strip()
    elif raw.lower().startswith("agy."):
        for entry in AGY_MODEL_CATALOG:
            if entry["provider_key"] == raw:
                raw = entry["family"]
                break
    if not raw or not is_agy_model(raw):
        raw = "gemini-4-neon"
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
    raw = (llm_model or DEFAULT_LLM_MODEL).strip()
    eff = (reasoning_effort or DEFAULT_REASONING_EFFORT).strip().lower()
    if eff not in CODEX_REASONING_EFFORTS:
        eff = DEFAULT_REASONING_EFFORT

    if raw in ("kimi.k2", "glm.4", "grok.3") or raw.startswith("openai:"):
        prov = raw.removeprefix("openai:")
        return prov, None, None, f"Cloud · {prov}"

    if raw == "grok.build" or raw.startswith("grok:"):
        grok_slug = raw.removeprefix("grok:")
        if raw == "grok.build" or grok_slug in {"", "build"}:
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

    codex_slug = raw.removeprefix("codex:") or DEFAULT_LLM_MODEL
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
                        "default_effort": "xhigh" if "xhigh" in efforts else efforts[-1],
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
                "default_effort": "xhigh",
            },
            {
                "id": "gpt-6.2-astra",
                "provider": "codex",
                "name": "GPT-6.2-Astra (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "xhigh",
            },
            {
                "id": "gpt-6.1-sol",
                "provider": "codex",
                "name": "GPT-6.1-Sol (Codex)",
                "efforts": list(CODEX_REASONING_EFFORTS),
                "default_effort": "high",
            },
        ]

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
    return codex_models + agy_models + grok_models + cloud_models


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
        "粵語" in profile.tone_guide
        or "粤语" in profile.tone_guide
        or "廣東話" in profile.tone_guide
        or "广东话" in profile.tone_guide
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
    "展厅VIP鉴赏区低头翻画册突然抬头微笑钩子",
    "拱顶大展厅高位广角滑轨俯冲+微雨/晚霞都市转场",
)

TRUST_ACTION_STYLES: tuple[str, ...] = (
    "花花柜台外净手单腕展示或试戴唯一一只（仅限1只）飘花手镯（戴镯手腕光腕无手表无金属手链，严禁手表与手镯同腕、严禁两只或多只手镯叠戴在一起防磕碰伤玉；若拍套镯过程，五指必须先并拢收窄从翡翠手镯中空圆心沿轴线平稳穿过滑入手腕，绝不横向穿模，更推荐直接拍已戴好唯一1只在净腕上轻转端详）",
    "花花与几位当地姐妹同排举手机俯拍满盘翡翠（从众热销）",
    "俯拍花花白皙双手缓缓打开无字深绿丝绒礼盒盖露出冰润手镯",
    "过肩侧后视角专业鉴定师白手套单手强光小手电动态打灯验货（不露正脸）",
    "过肩侧后视角珠宝搭配师一对一帮花花搭配整套翡翠（不露正脸）",
    "展厅驻场工坊镶嵌定制+茶席老客满意回购远景（零挡脸）",
    "展厅窗边自然光实拍高冰水头所见即所得（绝不滤镜摆拍）",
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
                "required": ["variant", "duration", "title", "hook", "copywriting", "video_prompt"],
                "properties": {
                    "variant": {"type": "integer"},
                    "duration": {
                        "type": "integer",
                        "description": "本条视频按口播文案自然语速+尾帧2秒定格规划的实际整数秒数（如 20、22、25，不得超过上限）。",
                    },
                    "title": {"type": "string"},
                    "hook": {"type": "string"},
                    "copywriting": {"type": "string"},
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
    """
    Deterministic per-video duration calculator calibrated on all 24 verified master templates
    (~5.4 spoken chars/sec + 2.0s silent smile tail freeze). Never forces a crisp 21s/25s
    script to pad out to 30s.
    """
    chars = _count_spoken_chars(copywriting)
    if chars <= 0:
        return max(min_duration, min(max_duration, 21))
    est = (chars / 5.6) + 2.0
    return max(min_duration, min(max_duration, round(est)))


_DURATION_HEADER_RE = re.compile(r"^【本条视频总时长：[^\n]*?】\s*")


def sync_prompt_duration_spec(video_prompt: str, duration: int) -> str:
    """Ensure the exact per-video duration and speaking cutoff are stated explicitly at the top of `video_prompt`."""
    speak_end = max(2.0, round(float(duration) - 1.0, 1))
    header = f"【本条视频总时长：{duration}秒｜全部口播台词在{speak_end}秒前自然说完，最后1.0秒闭唇微笑定格】"
    stripped = (video_prompt or "").strip()
    if not stripped:
        return header
    if _DURATION_HEADER_RE.match(stripped):
        return _DURATION_HEADER_RE.sub(header + "\n", stripped, count=1)
    return f"{header}\n{stripped}"


def _target_char_range(duration: int) -> tuple[int, int]:
    speak_sec = max(2.0, float(duration) - 2.0)
    lo = max(12, round(speak_sec * 3.8))
    hi = max(lo + 18, round(speak_sec * 6.0))
    return lo, hi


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
_METRIC_SHOWROOM_AREA = re.compile(r"(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)")
_SHOWROOM_AREA_MENTION_RE = re.compile(
    r"(?:九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)"
    r"|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡)"
    r"|(?:上?千多?|一?千多?)\s*(?:平方米|平方公尺|平米|㎡|平大?展[厅廳])"
    r"|[一两兩二三四五六七八九几幾]{1,3}千多?\s*(?:平方)?[尺呎]"
    r"|(?:几百|幾百|[三四五六七八]百多?)\s*(?:平方米|平方公尺|平米|㎡|坪|平方(?!尺|呎)))"
)
_OVERSIZED_SHOWROOM_AREA_RE = re.compile(
    r"(?:九百多?\s*坪|三[万萬](?:[两兩二]千多?|多)\s*(?:平方)?[尺呎]|三[万萬](?:[两兩二]千多?|多)\s*(?:方尺|平方英尺)"
    r"|(?:三千|3[ ,，]?000)\s*(?:多\s*)?(?:平方米|平方公尺|平米|㎡))"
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
_OTHER_REGION_SHOWROOM = {
    region_id: re.compile(
        rf"(?:{place})[^，,。！？!?；;\n{{}}]{{0,24}}(?:展[厅廳]|逛展)"
        rf"|展[厅廳]\s*(?:在|位[于於]|坐落[于於])\s*(?:{place})"
    )
    for region_id, place in {
        "tw": "曼谷|泰[国國]|香港",
        "th": "[台臺][湾灣]|香港",
        "hk": "曼谷|泰[国國]|[台臺][湾灣]",
    }.items()
}


def _area_speech_example(profile: RegionProfile) -> str:
    """Return a region-accurate natural split-sentence area example without leaking other cities."""
    if profile.id == "th":
        return "例：「表姐带我去拾花集珠宝，展厅很大，有三千多平」「我专程去了拾花集珠宝，展厅就在曼谷，有三千多平，很阔气」"
    if profile.id == "tw":
        return "例：「表姐帶我去拾花集珠寶，展廳很大，有九百多坪」「我專程去了拾花集珠寶，展廳就在郊區，有九百多坪，很闊氣」"
    if profile.id == "hk":
        return "例：「表姐帶我去拾花集珠寶，展廳好雅致，有一兩千呎」（香港寸土寸金，絕不寫三萬二千呎）"
    return "（本地区走自然光实拍、缅甸源头直营、公司在广东四会专业做翡翠二十年、包邮到家，完全不写展厅也不报面积）"


def showroom_fact_issue(item: dict[str, Any], profile: RegionProfile) -> str | None:
    """Flag known wrong showroom claims in generated copy and prompts."""
    text = "\n".join(str(item.get(field) or "") for field in ("copywriting", "hook", "title", "video_prompt"))
    location_text = re.sub(r"(?<=\d)[,，](?=\d{3}(?!\d))", "", text)
    if _GUANGDONG_SHOWROOM.search(location_text):
        return f"展厅地点有误。{SHIHUAJI_BRAND_ORIGIN}请按所选地区写展厅地址。"
    other_region = _OTHER_REGION_SHOWROOM.get(profile.id)
    if other_region is not None and other_region.search(location_text):
        return f"展厅地点与所选地区不符。{profile.name}版的展厅在{profile.showroom_location}。"
    for area in _METRIC_SHOWROOM_AREA.finditer(text):
        if "多" not in area[0] and not re.search(r"(?:超[过過]|逾)\s*$", text[:area.start()]):
            return f"展厅面积为{SHIHUAJI_SHOWROOM_AREA}，请加上「超过」或同义表述。"
    if profile.id == "tw" and _METRIC_SHOWROOM_AREA.search(str(item.get("copywriting") or "")):
        return f"{profile.name}版口播的展厅面积请用当地说法「{profile.showroom_area}」。"
    if not profile.showroom_area and profile.id != "global" and _OVERSIZED_SHOWROOM_AREA_RE.search(str(item.get("copywriting") or "")):
        return (
            f"展厅面积违背常识：{profile.name}寸土寸金或并非三千平米超大场地，"
            "三千平米（三万两千平方尺/呎/九百坪）仅限曼谷或台湾郊区等特定大场地，严禁统一套用！"
            "香港可写精致雅致/一两千呎或不报面积，加澳展厅也就几百平，非访客线上直卖则完全不写展厅、不报面积。"
        )
    return None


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
    title = str(item.get("title") or "")
    if speaker_issue := huahua_speaker_issue(copy, prompt):
        issues.append(speaker_issue)
    forbidden_origins = ("广东源头", "廣東源頭", "四会源头", "四會源頭")
    combined_origin_text = f"{title}\n{hook}\n{copy}\n{prompt}"
    hit_origins = [tok for tok in forbidden_origins if tok in combined_origin_text]
    if hit_origins:
        issues.append(
            f"版本#{idx} 不要说「{'/'.join(hit_origins)}」，请说「缅甸源头翡翠」或直接说「源头翡翠」（原版如「全是缅甸源头，天然真翡翠」「产地直营批发价」）。"
        )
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
            "非到店场景请直接走线上自然光实拍选货、缅甸源头直营、包邮到家，不写展厅也不报面积。"
        )
    if _ATTRIBUTIVE_AREA_MODIFIER_RE.search(copy):
        issues.append(
            f"版本#{idx} 禁止用「面积超过XXX的展厅/拾花集」这种前置定语腔，太假！"
            f"如确需提面积，必须拆成自然短句（{_area_speech_example(profile)}）。"
        )
    if is_cantonese_profile(profile) and _CANTONESE_TYPO_RE.search(copy):
        issues.append(f"版本#{idx} 港式粵語出現錯別字「交界」，託付/交給請寫「交畀」。")

    eff_duration = duration
    if auto_duration:
        est_dur = estimate_copywriting_duration_sec(copy, min_duration=min_duration, max_duration=max_duration)
        eff_duration = est_dur
    lo_chars, hi_chars = _target_char_range(eff_duration)

    if item.get("template_id") and profile.id == "tw" and len(prompt) >= 1200:
        needed_slots = detect_prompt_ref_slots(prompt)
        if "图片1" not in prompt or "图片2" not in prompt:
            issues.append(f"版本#{idx} 母版缺少核心图片参考绑定")
        if len(needed_slots) == 4 and "图片3" not in prompt:
            issues.append(f"版本#{idx} 4素材母版缺少图片3绑定")
        return issues

    if not _has_first_3s_region_marker(copy, hook, profile):
        sample_markers = " / ".join((profile.region_markers or (profile.name,))[:5])
        issues.append(
            f"版本#{idx} 前3秒（口播前16字内及hook）缺少【{profile.name}】地区标识，"
            f"必须在开头第一句明确带出地区或代表城市（如：{sample_markers}）"
        )

    chars = _count_spoken_chars(copy)
    if auto_duration:
        _, cap_hi = _target_char_range(max_duration)
        effective_min_dur = min(max_duration, max(min_duration, 16 if (min_duration <= 4 and max_duration >= 18) else min_duration))
        min_natural_chars, _ = _target_char_range(effective_min_dur)
        if chars > cap_hi + 10:
            issues.append(
                f"版本#{idx} 口播纯发声字数 {chars} 字超过最长上限 {max_duration} 秒容量（最多约 {cap_hi} 字），请精简避免超时截断"
            )
        elif chars < min_natural_chars:
            issues.append(
                f"版本#{idx} 口播纯发声字数仅 {chars} 字，低于动态区间 {effective_min_dur}–{max_duration} 秒最低要求（建议至少 {min_natural_chars} 字）"
            )
    elif chars < lo_chars or chars > hi_chars + 10:
        issues.append(
            f"版本#{idx} 口播纯发声字数 {chars} 字不在 {duration} 秒（预留尾帧2秒静音）推荐区间 {lo_chars}–{hi_chars} 字内"
        )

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
    if profile.id == "tw" and _TAIWAN_ONLINE_PURCHASE_RE.search(_spoken_only(copy)):
        issues.append(f"版本#{idx} 台湾口播不要写网上选购或下单，请直接讲翡翠卖点，结尾请观众留言拿画册")
    bad_spoken = [term for term in SPOKEN_FORBIDDEN_TERMS if term in copy]
    if re.search(r"千\s*平(?!方米|米)", copy):
        bad_spoken.append("千平")
    if bad_spoken:
        issues.append(
            f"版本#{idx} 口播含 SOP 禁用/易错读词：{', '.join(bad_spoken)}（须改用天然翡翠/画册/缅甸源头/底下留言/中间差价）"
        )
    if re.search(r"[0-9]", copy):
        issues.append(
            f"版本#{idx} 口播文案含阿拉伯数字，TTS 易误读，必须全部改为中文汉字数字（如六六六、八八八、加一、九百坪）"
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
    speak_end = max(2.0, round(duration - 2.0, 1))
    if duration <= 7:
        t1 = round(min(2.5, duration * 0.45), 1)
        return (
            f"总时长 {duration} 秒（超短抓停版，全部口播在 {speak_end} 秒前说完，结尾留 1.5–2 秒闭唇微笑定格）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态开场 + 前3秒带地区标识强钩子；\n"
            f"- 镜头2（{t1}–{duration}秒）：快切拱顶大展厅满盘飘花手镯快扫 + 花花拎无字莲花袋指向下方留言区闭唇定格。"
        )
    if duration <= 13:
        t1 = 2.8
        t2 = round(duration * 0.48, 1)
        t3 = round(duration * 0.74, 1)
        return (
            f"总时长 {duration} 秒（紧凑高完播 4 镜版，全部口播在 {speak_end} 秒前说完，结尾留 1.5–2 秒闭唇微笑定格）：\n"
            f"- 镜头1（0–{t1}秒）：目标地区地标强动态抓停 + 前3秒带地区标识钩子；\n"
            f"- 镜头2（{t1}–{t2}秒）：切入拱顶大展厅快推与人群融合赏翡翠；\n"
            f"- 镜头3（{t2}–{t3}秒）：1.5秒/镜 2连满盘快切（有真实圈口大小区分的冰透飘花手镯长阵[最小50mm圈口，涵盖50–53mm小圈口/54–58mm常规款/59–62mm大圈口] + 有大有小按20–38mm真实梯次排布的光滑无凹槽高冰平安扣/各具适配真实尺寸的无隔断纯黑丝绒扁平观音笑佛与多色天然蛋面，全部物理静止绝不自转）；\n"
            f"- 镜头4（{t3}–{duration}秒）：尾镜融合（翻开实体《拾花集珠寶》高清画册 → 纯净背景拎无字金色莲花手提袋指向下方留言区 + 结尾闭唇微笑定格）。"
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
        f"总时长 {duration} 秒（拾花集 2.1 完整 6 镜黄金漏斗，全部台词必须在 {speak_end} 秒前自然说完，最后 1.5–2 秒无台词闭唇微笑定格）：\n"
        f"- 镜头1（0–{t1}秒｜前3秒当地视觉地标 + 强动态抓停开场，绝不站桩、绝不门前假排队）：口播前16字内必须含【目标地区/城市 + 核心目标人群】双标识（如「新西兰四十到六十岁的姐姐们」「加拿大四十到六十岁的姐姐们」「台湾爱翡翠的姐妹们」，用中文数字严禁阿拉伯数字）；\n"
        f"- 镜头2（{t1}–{t2}秒｜源头大展厅广角快推 + 7类真实顾客生态 + 花花同画质同光影融在人群中赏翡翠）；\n"
        f"- 镜头3（{t2}–{t3}秒｜中段 1.2–1.8秒/镜 3连起量满盘高能微距快切，每件货各具真实适配尺寸、所有翡翠完全静止绝不自转）：① 冰透白底飘花手镯长阵（**主打灵动飘蓝花与飘绿花/阳绿花**，搭配白冰、晴水、淡春彩、紫罗兰、粉紫、黄翡，绝无黑沉手镯，**必须有真实圈口大小区分，最小 50mm 圈口**：涵盖 50–53mm 秀气小圈口、54–58mm 常规女款圈口、59–62mm 大圈口，条形粗细与每只飘蓝花/飘绿花走向各不相同）；② 浅米绒展盘光滑无凹槽高冰平安扣（**可含灵动飘蓝花与飘绿花**，搭配白冰、晴水、满绿、黄翡、紫罗兰、粉紫，**必须按 20–38mm 真实规格有大有小梯次陈列**：20–24mm 秀气款、25–30mm 经典女款、32–38mm 大气厚庄款，尺寸对比自然清晰，绝不全盘一般大）；③ 平整无隔断纯黑丝绒盘扁平浅浮雕高冰净瓶观音、大肚笑佛公等雕刻件（白冰/晴水/满绿/黄翡/紫罗兰，**亦可少量点缀黑亮起胶的高档墨翠雕刻件**，精致挂件 25–35mm 与经典大气件 38–52mm 错落排布）与五六十枚高鼓纯色天然翡翠蛋面钻戒（**蛋面必须高度纯净无瑕、匀净纯色绝不飘花**，按 7–10mm 精致款与 11–16mm 饱满大蛋面错落陈列，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫六类温润显白纯色，绝不出现黑沉或过艳失真杂色）；\n"
        f"- 镜头4（{t3}–{t4}秒｜核心信任与高光交互快切，配角绝不露正脸防抢口型）：① 单腕净手展示或试戴唯一一只（仅限1只）飘花手镯（**护玉与零穿模铁律**：戴手镯的手腕必须光腕完全无手表、无金属手链，**严禁手表与翡翠手镯同腕，也严禁两只或多只手镯叠戴在一起防磕碰伤玉**，另一只手腕自然不戴镯；若拍戴手镯过程，必须先将五指并拢收窄、大拇指内扣，让手从翡翠手镯中空圆环正中央沿轴线平稳穿过滑至手腕，严禁实心手镯侧向穿模穿过手背或手腕；更推荐直接切镜拍唯一1只手镯已妥帖戴在干净无表的单腕上轻抬翻转欣赏水头）或与顾客同排举手机俯拍满盘翡翠；② 过肩侧后视角单手强光小手电动态打灯查验或花花双手缓缓打开无字深绿丝绒礼盒盖；\n"
        f"- 镜头5（{t4}–{t5}秒｜尾镜A · 俯拍花花双手捧起翻开实体大开本《拾花集珠寶》高清翡翠画册利落翻页，页内仅干净高清珠宝美图无细碎乱码小字）；\n"
        f"- 镜头6（{t5}–{duration}秒｜尾镜B · 纯净柔和虚化展厅背景，完全无人或仅极远景模糊人影，花花一手轻提米金色无字金色莲花手提袋，另一手清晰做出手指轻点指向屏幕下方留言区动作，{speak_end}秒前说完正式 Slogan——注意「拾花集里，拾美好」逗号仅为约 0.1–0.2 秒极短轻气口小停顿、连贯自然带过绝不停顿过久，最后 1.5–2 秒闭唇微笑点头定格）。"
    )


def build_shihuaji_director_prompt(
    *,
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    brand_brief: str,
    model_name: str,
    master_tpl: dict[str, Any] | None,
    revision_feedback: str,
    skill_doc: str = "",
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
    template_block = ""
    is_three_ref_tpl = master_tpl is not None and master_tpl["ref_mode"] == 3
    audio_ref_tag = "@音频3" if is_three_ref_tpl else "@音频1"
    # 24 条原版的 @图片2 一律叫「拱顶大展厅」，不把地区名焊进参考图名称，避免口播跟着写成「美国展厅」。
    showroom_ref = "展厅参考图" if profile.id == "global" else "拱顶大展厅"
    if master_tpl is not None:
        ref_desc = (
            f"本母版为【极简 3 素材架构】（@图片1=花花、@图片2={showroom_ref}、@音频3=花花纯净干声，绝不强行加入门头镜头），裂变时请保留 3 素材绑定结构！"
            if is_three_ref_tpl
            else f"本母版为【4 素材架构】（@图片1=花花、@图片2=门头、@图片3={showroom_ref}、@音频1=花花纯净干声），裂变时请保持完整 4 素材绑定。"
        )
        multi_note = (
            "（⚠️ 本批需产出多条完全不同的差异化版本：保留母版的快切节奏、参考结构和零穿帮规范，但每条必须按各自指定的独立钩子母题重写全新开场、全新口播内容与差异化镜头侧重，严禁雷同复读！）"
            if len(target_variants) > 1 or any(v > 1 for v in target_variants)
            else ""
        )
        canto_tpl_note = (
            f"\n⚠️【香港粵語徹底改寫與花花音色鎖定鐵律】原母版為台灣國語，裂變為【香港】版本時必須將全部口播台詞徹底改寫為地道香港粵語（廣東話）口語，"
            f"並在 video_prompt 聲音總控與每個鏡頭畫外音行明確寫死「100% 跨語種復刻 {audio_ref_tag} 主播花花本人音色與清亮聲線說地道香港粵語（廣東話），嚴禁換成其他陌生港配女聲」，且絕不寫「@音频1/@音频3」斜杠混寫！"
            if is_cantonese
            else ""
        )
        template_block = (
            f"\n================ 【核心母版跨国本土化裂变基准：{master_tpl['id']}｜{master_tpl['series']}】 ================\n"
            f"母版标题：{master_tpl['title']}\n"
            f"参考结构要求：{ref_desc}\n"
            f"请 100% 继承下方爆款母版的抓停心理钩子、快切节奏、翡翠器型描写与尾镜翻画册+指向下方引导动作，"
            f"并将其中的地标画面、前3秒地域标识、简繁文字、面积单位、当地货币锚点、CTA 口令精准本土化为【{profile.name}】版本{multi_note}：{canto_tpl_note}\n"
            f"--- 母版终版提示词全文 ---\n{master_tpl['video_prompt']}\n--- 母版结束 ---\n"
        )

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
        market_guard = (
            f"【泰国展厅与线上分流】展厅在{profile.showroom_location}，来客逛展视角主打曼谷到店逛展"
            f"（确需提体量时可写「来自缅甸源头的拾花集珠宝，在曼谷开了个{profile.showroom_area}的展厅！」）。"
            "若非访客逛展而是直接品牌线上直卖（如缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年），则不写展厅不报面积、直接走包邮到家。"
        )
    elif profile.id == "tw":
        market_guard = (
            f"【台灣展廳與文案規則】展廳在{profile.showroom_location}。"
            "只有開頭以「來客/顧客逛展」身份切入時才寫展廳（同批最多一條在確需體現體量時提「超過九百坪」，絕不條條硬報面積）；"
            "主理人直接推薦時，講翡翠本身與品牌優勢。"
            + TAIWAN_COPY_RULE
        )
    elif profile.id == "hk":
        market_guard = (
            f"【香港展廳與線上分流·商業常識】展廳在{profile.showroom_location}。"
            "香港寸土寸金，展廳面積絕不可能跟台灣郊區或曼谷的三千平米一樣，嚴禁寫「三萬二千呎」這種浮誇假數字！"
            "只有開頭以「來客/顧客逛展」身份切入時才寫展廳（寫精緻雅致、私密好逛，或自然拆短句提一兩千呎，絕不把面積放門店前綴）；"
            "若不是訪客逛展而是直接品牌直推，則走線上售賣、公司在廣東四會專業做翡翠二十年、包郵到家，完全不寫展廳不報面積。"
        )
    elif profile.id == "global":
        market_guard = (
            "【全球华人版】叙事多元化随机，非访客直接推荐时走线上售卖、包邮到家（缅甸翡翠源头直营、公司在广东四会专业做翡翠二十年），不写展厅也不报面积；"
            "仅来客逛展视角才按已确认地点提及展厅，绝不把三千平米统一套到所有地区，绝不条条报面积。"
        )
    else:
        market_guard = (
            f"【口播展厅与线上直卖分流·商业常识】禁止把「{profile.name}」直接接在「展厅」前面，"
            "也禁止把曼谷/台湾郊区那种「三千平米 / 三万两千平方尺」超大展厅数字套到本地区（香港/新加坡寸土寸金，加拿大/澳洲即便开展厅也就几百平，统一写三千平太假！），"
            "更禁止编造「搭早班机飞去展厅」「连线几万平方尺展厅」等违和台词。"
            "本市场优先采用多元化非访客叙事与线上售卖、源头直发包邮到家（如「缅甸翡翠源头直营，公司在广东四会专业做翡翠二十年」），不写展厅、不报任何面积数字。"
            "地区名只用在开头的城市、人群与当地生活习惯，没有确认的当地门店地址就不要编。"
        )
    slogan_target = "拾花集珠寶，拾花集裡，拾美好。" if profile.script_type == "繁體中文" else "拾花集珠宝，拾花集里，拾美好。"
    timeline_guide = build_shot_timeline_guide(duration)
    marker_examples = "、".join((profile.region_markers or (profile.name,))[:6])

    if is_cantonese:
        good_examples_block = """【正面爆款地道香港粵語口播標杆（全篇純正廣東話活人聊天、零四字電報切塊、100%只講「翡翠」不混稱「玉」！）】
- 標杆1（反差八卦型，21秒｜112字，只打「專櫃買一件呢度揀好幾件」）：
  「香港嘅翡翠圈最近真係傳開晒，喺香港買緬甸源頭天然翡翠，就係咁抵。懂行嘅香港姊妹早就唔去金行專櫃捱貴價啦，直接搵拾花集珠寶源頭直發！上萬件高冰翡翠任你揀，喺專櫃買一件嘅預算，喺呢度竟然可以揀到好幾件！平過金行一大截，想睇呢批新貨我免費發畫冊畀你！下面留言加一，拾花集珠寶，拾花集裡，拾美好。」
- 標杆2（走心共鳴型，22秒｜120字）：
  「香港嘅姐姐們，日日咁辛苦搵錢，都要為自己留一件天然真翡翠。講真唔使再畀商場專櫃高價嚇親啦，拾花集珠寶由緬甸源頭供貨，價錢真係抵到你唔信！想揀一件戴一世嘅天然真翡翠，飄花手鐲、平安扣、蛋面統統都有。萬物都喺度漲，對自己好啲，就留一件天然真翡翠。下面留言加一發你最新畫冊，拾花集珠寶，拾花集裡，拾美好。」
- 標杆3（閨蜜實探安利型，22秒｜122字）：
  「呢排成個香港翡翠圈都喺度講一個寶藏源頭，懂行嘅姊妹都叫佢做翡翠界蜜雪冰城！我親自去拾花集珠寶大展廳睇過一轉，上萬件天然翡翠水頭真係靚到爆！同緬甸源頭一關之隔、一手批發價卻係專櫃高品質，我頭先都忍唔住揀咗好幾件！包郵包清關直送香港屋企，想睇最新款式同報價我發畫冊畀你！下面留言加一，拾花集珠寶，拾花集裡，拾美好。」"""
    elif profile.script_type == "繁體中文":
        good_examples_block = """【正面爆款口播標杆（全篇自然口語聊天、零四字電報切塊、100%只講「翡翠」不混稱「玉」！）】
- 標杆1（反差八卦型，21秒｜108字，只打「專櫃買一件這裡買好幾件」）：
  「台灣的富人圈最近都傳開了，在台灣買緬甸源頭翡翠，就是這麼划算。懂翡翠的姊妹早就不去專櫃買了，直接找拾花集珠寶就好！上萬件源頭翡翠隨便挑，在專櫃買一件的預算，來這裡居然可以挑好幾件！划算到超乎想像，想看這批新貨我免費發你畫冊！想知道在哪裡，底下留言九，拾花集珠寶，拾花集裡，拾美好。」
- 標杆2（走心共鳴型，22秒｜118字）：
  「台灣的姐姐們，每天辛苦賺錢，也該給自己留一件天然真翡翠。真的別太糾結預算，來拾花集珠寶台灣展廳看看！想挑一件能戴一輩子的天然真翡翠，手鐲、掛件、蛋面通通都有。萬物都在漲，唯有歲月在走，對自己好一點，就留一件天然真翡翠。底下留言加一，發你最新畫冊，拾花集珠寶，拾花集裡，拾美好。」
- 標杆3（閨蜜實探安利型，22秒｜118字）：
  「這幾天整個台灣翡翠圈都在傳一個寶藏地方，懂行的人都叫它翡翠界蜜雪冰城！我親自來逛了一圈，就在拾花集珠寶，上萬件源頭翡翠水頭都超讚！源頭工坊直出、產地批發價卻是專櫃高品質，我剛才都忍不住挑了好幾件！比專櫃足足省了一大截，想看最新款式我發你畫冊！想知道在哪裡，底下留言加一，拾花集珠寶，拾花集裡，拾美好。」"""
    elif profile.id == "sg":
        good_examples_block = """【正面爆款口播标杆（全篇自然口语聊天、零四字电报切块、100%只讲「翡翠」不混称「玉」！）】
- 标杆1（反差八卦型，21秒｜110字）：
  「新加坡的翡翠圈最近都传开了，同样预算买天然翡翠，就是能省下这么多。懂行的姐妹早就不去乌节路专柜买了，直接找拾花集珠宝源头直发！上万件天然真翡翠自然光现挑，在专柜买一件的预算，这里居然能挑好几件！包邮包清关送到家，想看带价画册我免费发你！底下留言加一，拾花集珠宝，拾花集里，拾美好。」
- 标杆2（走心共鸣型，22秒｜118字）：
  「新加坡的姐姐们，每天辛苦赚钱，也该给自己留一件天然真翡翠。真的别再被专柜高价吓退了，拾花集珠宝从缅甸源头供货，价格亲民到你想不到！想挑一件能戴一辈子的天然真翡翠，飘花手镯、平安扣、蛋面通通都有。万物都在涨，唯有岁月在走，对自己好一点，就留一件天然真翡翠。底下留言加一，发你最新画册，拾花集珠宝，拾花集里，拾美好。」"""
    else:
        good_examples_block = "按本地区的说话习惯直接写口播，沿用本地区的称呼、面积单位、货币和留言方式。"

    cantonese_rule_line = (
        "\n- **【香港粵語（廣東話）口播與花花音色強鎖鐵律】**：全片口播必須使用**地道香港繁體粵語（廣東話）**！"
        "`copywriting`、`hook`、`title` 一律用純正港式粵語口語（自然運用 係/唔使/喺呢度/揀/睇啱/好抵/平過/畀你/嘅/啲/啦/呀/喎 等字詞，絕不寫成普通話書面語或台灣腔）；"
        f"並且在 `video_prompt` 聲音總控與每個鏡頭末尾畫外音行**嚴格鎖定唯一精確標籤 `{audio_ref_tag}`（絕不寫 `@音频1/@音频3` 斜杠混寫）**，顯式寫明「**跨語種 100% 復刻 {audio_ref_tag} 主播花花本人音色、清亮聲線、音高、共鳴與親切尾音質感，僅將語言切換為地道香港粵語（廣東話）自然口播，嚴禁漂移或替換成陌生粵語配音員/標準港配女聲，全程 no music**」！"
        if is_cantonese
        else ""
    )
    voiceover_line_guide = (
        f"每个镜头末尾必须附纯粤语画外音台词行（标明「【純粵語畫外音旁白｜地道香港廣東話｜100%復刻 {audio_ref_tag} 主播花花本人音色與聲線，絕不換陌生港配女聲｜畫面內所有人物均無對白】」，尾镜加注「『拾花集珠寶，拾花集裡，拾美好』中『拾花集裡，拾美好』逗号仅为约0.1至0.2秒极短轻气口小停顿、紧凑连贯说完，不要停顿太久」），拼接后与 `copywriting` 完全一致！"
        if is_cantonese
        else f"每个镜头末尾必须附纯画外音台词行（固定使用单一精确标签 `{audio_ref_tag}`，绝不写斜杠混写；尾镜加注「『拾花集里，拾美好』逗号仅为约0.1至0.2秒极短轻气口小停顿、紧凑连贯说完，不要停顿太久」），拼接后与 `copywriting` 完全一致！"
    )

    ref_section = (
        f"- 极简 3 素材参考绑定（@图片1=花花、@图片2={showroom_ref}、@音频3=花花纯净干声）"
        if is_three_ref_tpl
        else f"- 4 份锁定参考绑定（@图片1=花花、@图片2=门头、@图片3={showroom_ref}、@音频1=花花纯净干声；请固定写 `@音频1`，绝不写 `@音频1/@音频3` 斜杠混写）"
    )
    skill_section = f"\n<loaded_skill>\n{skill_doc.strip()}\n</loaded_skill>\n" if skill_doc.strip() else ""

    if auto_duration:
        natural_lo = min(
            duration,
            max(min_duration, 19 if (min_duration <= 4 and duration >= 22) else min_duration),
        )
        nat_lo_chars = max(12, round(max(2.0, float(natural_lo) - 2.0) * 5.0))
        nat_hi_chars = max(nat_lo_chars + 12, round(max(2.0, float(duration) - 2.0) * 5.7))
        duration_rule_text = (
            f"画幅 {ratio}；**采用「随文案自动定秒」动态区间模式（{natural_lo}～{duration} 秒，严禁超过上限 {duration} 秒，也不必每条硬拉满 {duration} 秒！）**："
            f"请按每条钩子与内容节奏在 **{natural_lo}～{duration} 秒** 之间自然定秒，"
            f"口播纯发声字数落在 **{nat_lo_chars}～{nat_hi_chars} 字**（按约 5.6 字/秒 + 尾帧 2 秒闭唇微笑定格计算该条实际整数秒数填入 `duration` 字段，且该条 `video_prompt` 首行总时长与逐秒分镜严格对齐其自身 `duration`）；结尾带 **`{slogan_target}`**。"
        )
        timeline_header = (
            f"（⚠️ 动态时长区间 {natural_lo}–{duration}s：下方 6 镜漏斗以单条上限 {duration}s 为参考比例，请按每条实际 `duration` 等比排布各镜起止秒数并写清具体秒数！）\n"
            + timeline_guide
        )
    else:
        duration_rule_text = (
            f"成片固定 {duration} 秒（`duration` 字段填 {duration}），画幅 {ratio}；`copywriting` 纯发声字数落在 **{lo_chars}～{hi_chars} 字**"
            f"（留最后 1.5–2 秒闭唇微笑定格）；结尾带 **`{slogan_target}`**。"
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
    return f"""你是【拾花集珠宝 × 主播花花】的顶级出海翡翠短视频首席导演与爆款口播编剧。仅做纯文本创作，不执行任何 shell 命令，不读写任何文件。
{skill_section}
请严格按照《拾花集AI视频制作SOP（2.1版）》以及 24 套终版实测爆款标准，专门针对【{profile.name}】市场，输出以下 {batch_size} 条**完全不同钩子、不同口播内容与不同分镜侧重**、可直接送入 {model_name}（全能参考 mixed2video）的高活人感爆款口播文案与完整电影级纪实分镜视频提示词（对应 variant 编号：[{variant_list_str}]）。

================ 一、项目核心定位与参考素材 ================
- 品牌与供货来源：{SHIHUAJI_BRAND_ORIGIN}
- 创作总心法：**写文案要带脑子，懂常识，懂人性，不浮夸！** 叙事结构必须多元化随机（绝不是每条都写成“访客去逛展厅”），说人话、讲真细节、让人听着舒服放心。
- 主角人设：**花花**，大陆专业做翡翠二十年的珠宝团队真诚分享者（说话大方舒服、绝不刻意硬装台湾人或新加坡人、不堆砌夸张口癖）；来客在玻璃柜台外侧自然逛展，主理人推荐时展示实拍货盘；绝不写死花花具体衣服款式（统一写「完全遵循 @图片1 原貌，不做服装或饰品改动」）。
- {_HUAHUA_SPEAKER_LOCK} 配角的提问与反应由花花转述，即使母版原有配角台词也按这一条重新编排。
{ref_section}

================ 二、目标地区【{profile.name}】全域本土化契约（⚠️地区决定文案、决定提示词、决定生成视频内容！） ================
- 文字体系：{profile.script_type}（`copywriting`、`title`、`hook` 严格统一{profile.script_type}）
{profile.localization_block()}
- 货币与预算锚点：{profile.currency}
- 展厅规模与常识原则：本地区用「{profile.area_unit}」。{profile.showroom_scale_note or "海外即便开展厅也多为几百平精品空间，绝不可把特定大场地的三千平米超大展厅一刀切套用到本地区。"} 仅当「来客/顾客到店逛展」视角确需体现空间感时才偶尔提及（同批最多一条，绝不条条硬报）；**绝对禁止「面积超过XXXX的展厅/拾花集」「去超过XXXX的展厅」这类前置定语腔（太假！）**，提面积必须拆成自然短句（{_area_speech_example(profile)}）；主理人直接推荐时聚焦翡翠和品牌。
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

{good_examples_block}

2. **前 3 秒必须同时精准锚定「地区 + 目标人群」双标识**：每条 `copywriting` 开头前 16 个发声字内及 `hook` 必须含【{profile.name}】地区或城市标识（可用词：{marker_examples}）**并且强烈建议直接点出精准人群与年龄段**（例如「{profile.name}四十到六十岁的姐姐们」「{profile.name}四五十岁爱翡翠的姐妹们」「{profile.name}懂翡翠的姐姐们」——注意口播里年龄必须用中文汉字如「四十到六十岁」「四五十岁」，严禁写阿拉伯数字 `40-60`！）。
3. **多版本差异化钩子与「高性价比超级代号」打法**：
   - 超级代号心法：像「翡翠界蜜雪冰城」一样，用大众 1 秒秒懂的国民级口碑品牌做类比代号，瞬间下载“亲民/好逛/严选/透明/源头价”心智，严禁使用廉价感品牌伤翡翠高冰质感；**每条视频最多只用 1 个代号**，严禁多代号堆砌！
   - 本市场适配代号池：{codenames_pool_text}
{variant_hooks_guide}
4. **时长、字数与结尾**：{duration_rule_text}（⚠️ 品牌收尾 **`{slogan_target}`** 念法铁律：「拾花集里，拾美好」/「拾花集裡，拾美好」之间的逗号**仅为约 0.1–0.2 秒极短轻气口小停顿**，紧凑自然一气呵成说完，**严禁停顿过久或冷场**！）
5. **口播黑名单**：严禁 `中国台湾/图册/A货/溢价/评论区扣/工厂价/家人们/买到就是赚到/不仙图/广东源头/四会源头` 及任何阿拉伯数字 `0-9`。面积用完整单位。翡翠只讲强信任，用肯定句：不要质疑，不要反问，不要猜测，不要写问号。货源请说「缅甸源头翡翠」或直接说「源头翡翠」（原版原句如「全是缅甸源头，天然真翡翠」「全是产地直营批发价」「直营拿货仓」「源头工坊直出」），严禁说「广东源头」「四会源头」。

================ 四、video_prompt 2.1 电影级纪实分镜与零穿帮完整结构 ================
每条 `video_prompt` 写成高密度导演脚本（建议 1600–2800 字），**第一行必须写明该条具体总时长与口播截止秒数**（格式：`【本条视频总时长：XX秒｜全部口播台词在XX.0秒前自然说完，最后1.5至2秒闭唇微笑定格】`），并严格包含：① 参考资产与声音总控（全程 `no music`，严格绑定单一精确音频标签 `{audio_ref_tag}` 100% 复刻花花本人音色，并明确写明「拾花集里，拾美好」逗号仅为 0.1–0.2 秒极短小停顿、绝不停顿过久）；② `【真实顾客探店纪实与 2.1 快切零穿帮规范】`（微单 35–50mm 手持纪实、三大光学融合铁律、禁降质词与嘴部否定词、翡翠起量满盘静止不自转且**每件品类按真实行业尺寸各有大小、绝不全盘一般大**（手镯必有真实圈口梯次、最小 50mm 圈口，涵盖 50–53mm 小圈口 / 54–58mm 常规款 / 59–62mm 大圈口；光滑无凹槽平安扣按 20–38mm 有大有小梯次陈列：20–24mm 秀气款 / 25–30mm 经典款 / 32–38mm 厚庄大扣；无隔断黑绒盘扁平观音笑佛 25–52mm 有大小差异；蛋面钻戒 7–16mm 错落饱满）、**品类色系与花色铁律（video_prompt 须用纯正向描写，不要把任何禁项词写进反向否定句里）**：手镯与平安扣均可带灵动飘花（飘蓝花、飘绿花，花色自然各异）及白冰、晴水、淡春彩、满绿、紫罗兰、粉紫、黄翡（手镯只呈现浅亮透润色系、不出现深黑发暗料）；雕刻件（观音/笑佛等）可用白冰/晴水/满绿/黄翡/紫罗兰，亦可少量点缀黑亮高档墨翠雕刻件；多色翡翠蛋面钻戒必须高度纯净起荧光、纯色匀净绝不飘花，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫六类温润显白纯色（video_prompt 中勿出现多色彩虹词、刺眼深红或深黑蛋面等反向字眼，避免视频模型反向出红出黑）、**护玉与手镯零穿模铁律：严禁戴手表的手腕同时佩戴翡翠手镯、严禁两只或多只手镯叠戴在一起，且绝不允许手镯穿模**（全身全程仅单只干净无表无金属的手腕单独佩戴唯一1只手镯，另一只手腕不戴镯，绝不双镯同腕磕碰；若拍套戴手镯动作，手掌必须五指并拢收窄、拇指内扣，从翡翠手镯中空圆环正中央沿轴线平稳穿过滑到手腕，绝不出现手镯实体直接横向穿过手背/手腕穿模；或直接展示唯一1只手镯已妥帖戴在干净无表的单腕上轻转端详）、配角过肩不露正脸、无字金色莲花袋）；③ 逐秒分镜 `镜头1（0-3.0秒）` ~ `镜头N（…-XX.0秒）`（每个镜头起止秒数严格对齐该条 `duration`）：
{timeline_header}
{voiceover_line_guide}
{template_block}{feedback_block}
请严格按 JSON Schema 输出 `items`（长度必须正好为 {batch_size}，variant 字段严格依次为 [{variant_list_str}]，每条口播与分镜角度完全独立不雷同）。"""


def build_fallback_sop_items(
    profile: RegionProfile,
    variants: int,
    duration: int,
    ratio: str,
    *,
    auto_duration: bool = True,
    min_duration: int = 4,
) -> list[dict[str, Any]]:
    """Deterministic offline-safe 2.1 SOP fallback items (100% gate compliant)."""
    is_cantonese = is_cantonese_profile(profile)
    is_trad = profile.script_type == "繁體中文"
    slogan = "拾花集珠寶，拾花集裡，拾美好。" if is_trad else "拾花集珠宝，拾花集里，拾美好。"
    showroom_scene = f"{profile.showroom_location}拱顶展厅" if profile.showroom_location else "拱顶展厅参考场景"
    cta_pool = ["六六六", "八八八", "加一"]
    out: list[dict[str, Any]] = []

    for v in range(1, variants + 1):
        slot = _resolve_matrix_slot(profile, v)
        cta = cta_pool[(v - 1) % len(cta_pool)]
        angle_name = slot["name"]
        codename = slot["codename"]
        if is_cantonese:
            if codename:
                s1 = f"呢排香港翡翠圈都喺度傳一個寶藏源頭，叫佢做{codename}！"
            else:
                hk_openers = [
                    "今次香港懂翡翠嘅姊妹真係有福啦！",
                    "香港姐姐們，日日咁辛苦搵錢，都要犒賞自己一件天然真翡翠。",
                    "香港鍾意戴飄花手鐲嘅姊妹一定要睇呢批新料！",
                    "香港揀觀音同笑佛翡翠，原來源頭價錢真係差咁遠！",
                    "難怪香港身邊懂翡翠嘅閨蜜呢排日日換新款！",
                    "喺香港幫媽咪揀一件體面又保真嘅天然翡翠，就嚟拾花集。",
                    "香港準備入手人生第一隻天然翡翠先唔好掃走呀！",
                    "香港鍾意翡翠蛋面戒指嘅姊妹快啲睇呢批新貨！",
                    "香港懂東方美學嘅姊妹都知，天然翡翠真係越戴越潤！",
                ]
                s1 = hk_openers[(v - 1) % len(hk_openers)]
            s2 = "拾花集珠寶緬甸源頭直營，香港展廳精緻好逛、自然光睇貨，滿盤天然翡翠真係靚到爆！"
            s3 = "喺金行專櫃買一件嘅預算，喺呢度竟然可以揀到好幾件，包郵包清關直送香港屋企！"
            s_ext = "自然光實拍所見即所得，件件跟權威證書，完全唔使驚踩坑！" if min_duration >= 24 else ""
            s4 = f"想睇新款高清畫冊，下面留言{cta}我免費發畀你！{slogan}"
        elif is_trad:
            trad_region = "台灣" if profile.id == "tw" else profile.name
            if codename:
                s1 = f"最近{trad_region}都在傳一個寶藏源頭，叫它{codename}！"
            else:
                trad_openers = [
                    f"這下{trad_region}懂翡翠的姊妹都要羨慕啦！",
                    f"{trad_region}姐姐們，辛苦賺錢，也該犒賞自己一件天然真翡翠。",
                    f"{trad_region}愛戴飄花手鐲的姊妹一定要看這批新料！",
                    f"{trad_region}挑觀音跟笑佛翡翠，原來源頭差別這麼大！",
                    f"難怪{trad_region}身邊懂翡翠的閨蜜最近天天換新款！",
                    f"在{trad_region}幫媽媽挑一件體面又保真的天然翡翠，就來拾花集。",
                    f"{trad_region}準備入手人生第一隻天然翡翠先別滑走！",
                    f"{trad_region}喜歡翡翠蛋面戒指的姊妹快看這批新貨！",
                    f"{trad_region}懂東方美學的姊妹都知道，天然翡翠越戴越潤！",
                ]
                s1 = trad_openers[(v - 1) % len(trad_openers)]
            s2 = f"拾花集珠寶的台灣展廳{profile.showroom_area}，滿盤天然真翡翠都好清亮！"
            s3 = "專櫃買一件的預算，這裡居然能挑好幾件，我試戴完都忍不住心動了！"
            s_ext = "現場還能免費專業鑑定，自然光實拍所見即所得，完全不怕踩坑！" if min_duration >= 24 else ""
            s4 = f"想看新款高清畫冊，底下留言{cta}我免費發妳！{slogan}"
        else:
            if codename:
                s1 = f"最近{profile.name}都在传一个宝藏源头，叫它{codename}！"
            else:
                simp_openers = [
                    f"{profile.name}四十到六十岁的姐姐们，懂翡翠的一定要看这里！",
                    f"{profile.name}四五十岁的姐姐们，辛苦赚钱，也该犒赏自己一件天然真翡翠。",
                    f"{profile.name}四十到六十岁爱戴飘花手镯的姐姐一定要看这批新料！",
                    f"{profile.name}爱挑观音和笑佛翡翠的姐姐们，原来源头差别这么大！",
                    f"难怪{profile.name}身边四五十岁懂翡翠的闺蜜最近天天换新款！",
                    f"在{profile.name}给自己或妈妈挑一件体面又保真的天然翡翠，就来拾花集。",
                    f"{profile.name}四十到六十岁准备入手天然翡翠的姐姐先别划走！",
                    f"{profile.name}喜欢翡翠蛋面戒指的姐姐们快看这批新货！",
                    f"{profile.name}懂东方美学的姐姐们都知道，天然翡翠越戴越润！",
                ]
                s1 = simp_openers[(v - 1) % len(simp_openers)]
            s2 = "我看了拾花集珠宝的自然光实拍，满盘天然真翡翠水头超赞！"
            s3 = "专柜买一件的预算，这里居然能挑好几件，包邮包清关直接送到家！"
            s_ext = "自然光实拍所见即所得，件件带权威证书，完全不用担心踩坑！" if min_duration >= 24 else ""
            s4 = f"想看新款高清画册，底下留言{cta}我免费发你！{slogan}"
        if profile.id == "th":
            s2 = f"来自缅甸源头的拾花集珠宝，在曼谷开了个{profile.showroom_area}的展厅！"
            s3 = "我进门就挑花眼了，光是冰透的飘花手镯，就想挨个试戴！"
        copy = f"{s1}{s2}{s3}{s_ext}{s4}"
        item_dur = (
            estimate_copywriting_duration_sec(copy, min_duration=min_duration, max_duration=duration)
            if auto_duration
            else duration
        )
        speak_end = max(2.0, round(item_dur - 2.0, 1))
        voice_ctrl = (
            f"@音频3 严格锁定全片唯一说话人花花的真实声纹与清亮音色质感，**全片必须跨语种 100% 复刻 @音频3 主播花花本人音色、声线、音高与亲切尾音来演绎地道香港粤语（广东话）自然口播，严禁漂移或替换成陌生港配女声/播音腔**。"
            f"全程无背景音乐（no music），品牌收尾「拾花集珠寶，拾花集裡，拾美好。」中「拾花集裡，拾美好」逗号仅为约 0.1–0.2 秒极短轻气口小停顿、紧凑连贯念完绝不停顿过久，全部台词在{speak_end}秒前说完，最后1.5至2秒闭唇微笑定格。\n\n"
            if is_cantonese
            else (
                f"@音频3 严格锁定全片唯一说话人花花的真实音色。全片始终由 @音频3 原声连贯分享，全程无背景音乐（no music），品牌收尾「拾花集里，拾美好」逗号仅为约 0.1–0.2 秒极短轻气口小停顿、紧凑自然念完绝不停顿过久，全部台词在{speak_end}秒前说完，最后1.5至2秒闭唇微笑定格。\n\n"
            )
        )
        vo_tag = (
            "【純粵語畫外音旁白｜地道香港廣東話｜100%復刻 @音频3 主播花花本人音色與清亮聲線，絕不換陌生港配女聲｜畫面內所有人物均無對白】"
            if is_cantonese
            else "【纯画外音旁白｜说话人：主播花花（@音频3原声），画面内所有人物均无对白】"
        )
        vo_tail_tag = (
            "【純粵語畫外音旁白｜地道香港廣東話｜100%復刻 @音频3 主播花花本人音色｜『拾花集裡，拾美好』逗號僅約0.1至0.2秒極短小停頓連貫帶過，勿停頓太久｜畫面內人物僅做手勢與微笑無對白】"
            if is_cantonese
            else "【纯画外音旁白｜说话人：主播花花（@音频3原声）｜『拾花集里，拾美好』逗号仅约0.1至0.2秒极短小停顿连贯带过，勿停顿太久｜画面内人物仅做手势与微笑无对白】"
        )
        prompt = (
            f"【本条视频总时长：{item_dur}秒｜全部口播台词在{speak_end}秒前自然说完，最后1.5至2秒闭唇微笑定格】\n"
            f"@图片1 严格锁定女性主角花花的高清锐利五官、发型、穿着、干净无麦克风领口、颈间同款满绿翡翠吊坠与自然淡雅妆容（完全遵循 @图片1 原貌，不做服装或饰品改动）；"
            f"@图片2 严格锁定{showroom_scene}的空间格局与浅米白香槟金展柜；"
            f"{voice_ctrl}"
            f"【主题角度：{angle_name}｜真实顾客探店纪实与 2.1 快切零穿帮规范】\n"
            f"高端便携微单 35mm-50mm 真实手持随拍纪实质感，{ratio} 满屏构图无黑边、无字幕、无花字、无水印。花花全程以真实喜欢翡翠的顾客身份在柜台外侧逛展分享，与人群同画质同光影融为一体绝无贴图感；男顾客不背双肩包、室内不打伞；试戴或展示翡翠手镯时必须遵守护玉与零穿模物理常识——戴手镯的那只手腕完全光腕干干净净、绝不同腕佩戴手表或任何金属手链，且**全程仅单腕单独佩戴唯一1只手镯，严禁两只或多只手镯叠戴在一起防磕碰伤玉**（另一只手腕不戴镯；若 @图片1 左手腕有腕表，改戴在干净无表的右手腕或摘去手表）；若出现戴手镯动作，手掌必须先五指并拢收窄、拇指内扣，顺着翡翠手镯中空圆环正中央沿轴线平稳穿过手镯空心滑至手腕，绝不出现手镯侧向穿模穿过手背或手腕，或直接自然呈现唯一1只飘花手镯已妥帖戴在干净无表单腕上轻转欣赏；所有翡翠起量密集铺满托盘且完全静止稳放绝不自行旋转，每类货品皆按真实佩戴尺寸有大有小绝不千篇一律一般大：手镯长阵有清晰圈口梯次（最小50mm圈口，涵盖50–53mm小圈口、54–58mm常规女款、59–62mm大圈口）；平安扣表面绝对光滑如镜无同心凹槽、正中极小针孔，且按20–38mm真实规格有大有小分排陈列（20–24mm秀气款、25–30mm经典女款、32–38mm大气厚庄款）；观音佛公25–52mm大小错落、均为背面平整扁平浅浮雕平躺于无隔断纯黑丝绒盘；手提袋仅印极简金色莲花徽标绝无英文字母。\n\n"
            f"镜头1（0-3.0秒｜{profile.landmarks}强动态抓停开场）：动态推进{profile.landmarks}，花花轻快转身回眸浅笑招手。\n"
            f"{vo_tag}：{{{s1}}}\n\n"
            f"镜头2（3.0-8.0秒｜@图片2 拱顶大展厅快推与人群融合）：广角快推 @图片2 拱顶大展厅，花花在长柜外与便装顾客同画质融合欣赏天然翡翠。\n"
            f"{vo_tag}：{{{s2}}}\n\n"
            f"镜头3（8.0-14.5秒｜1.5秒/镜 3连起量满盘微距快切与净腕单镯）：有真实圈口大小区分的冰透白底飘花手镯长阵（主打灵动飘蓝花与飘绿花，搭配白冰/晴水/紫罗兰/粉紫/黄翡，最小50mm圈口，涵盖50–62mm大中小圈口）、浅米绒光滑无凹槽高冰平安扣（可带灵动飘蓝花与飘绿花，搭配白冰/晴水/满绿/紫罗兰/黄翡，20–38mm有大有小错落排布，涵盖20–24mm/25–30mm/32–38mm绝不一般大）、无隔断纯黑丝绒扁平浅浮雕观音笑佛等雕刻件（25–52mm各具适配尺寸，涵盖白冰/晴水/满绿/黄翡/紫罗兰及少量黑亮高档墨翠雕刻件）与多色高冰纯色天然翡翠蛋面钻戒（7–16mm大小错落，每枚蛋面必须高度纯净无瑕、纯色匀净绝不飘花，配色仅限白冰、晴水、满绿、黄翡、紫罗兰、粉紫，温润显白真实天然翡翠质感，盘中翡翠全部静止绝不自转）；花花在干净无手表、无金属饰品的单只手腕上自然展示已妥帖戴好的唯一一只（仅限1只）冰透飘蓝花或飘绿花手镯，轻抬手腕缓缓翻转欣赏水头光泽（或五指并拢收窄从手镯空心圆环正中央沿轴线平稳穿套至干净无表的手腕，严禁手表与翡翠手镯同腕、严禁两只或多只手镯叠戴在一起、严禁手镯穿模）。\n"
            f"{vo_tag}：{{{s3}}}\n\n"
            f"镜头4（14.5-{item_dur}秒｜翻开高清画册 + 纯净背景指向下方定格）：俯拍花花双手翻开实体大开本《拾花集珠寶》高清翡翠画册，切回 @图片2 纯净虚化展厅背景，花花一手轻提无字金色莲花手提袋、一手清晰指向屏幕下方留言区，最后2秒闭唇浅笑定格。\n"
            f"{vo_tail_tag}：{{{s_ext}{s4}}}"
        )
        out.append(
            {
                "region": profile.name,
                "variant": v,
                "duration": item_dur,
                "title": f"{profile.name}·{angle_name} #{v}",
                "hook": s1,
                "copywriting": copy,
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
            "（严格还原 @图片2 的服装款式、领口、袖长、剪裁版型、颜色花纹与真实面料垂坠褶皱，"
            "自然贴合 @图片1 原人物的肩颈腰臀身形与站姿动作）"
        )
        if desc_clean:
            garment_part += f"，并按说明「{desc_clean}」微调细节"
    else:
        style_text = desc_clean or "温润优雅的浅香槟米白新中式真丝连衣裙"
        garment_part = (
            f"仅将 @图片1 中所有角度视图里人物身上的衣服，精准替换为：{style_text}"
            "（剪裁合身、高级面料垂坠质感与真实布料褶皱自然贴合原人物身形与动作）"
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


def _proof_eligible_for_slot(proof: dict[str, Any], *, has_showroom: bool, is_direct_online: bool) -> bool:
    if not proof.get("enabled", True):
        return False
    if proof.get("requiresShowroom") and is_direct_online:
        return False
    return True


def select_act2_proofs_for_batch(
    proofs: list[dict[str, Any]],
    region_ids: list[str],
    narrative_modes: list[str] | None = None,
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
    modes = narrative_modes or ["guest_then_spokesperson"] * len(region_ids)
    chosen: list[dict[str, Any]] = []
    uses: Counter[str] = Counter()
    prev_family = last_used_family

    for slot_idx, reg_id in enumerate(region_ids):
        reg_profile = get_region_profile(reg_id) if reg_id else None
        has_showroom = bool(reg_profile and reg_profile.showroom_location)
        is_direct = (modes[slot_idx] if slot_idx < len(modes) else "") == "direct_online"
        eligible = [p for p in enabled if _proof_eligible_for_slot(p, has_showroom=has_showroom, is_direct_online=is_direct)] or enabled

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


def _pick_single_act2_proof(
    profile: RegionProfile,
    *,
    is_direct_online: bool,
    skeleton_id: str = "",
    batch_used_briefs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    try:
        proofs = load_act2_proof_library()["proofs"]
    except (OSError, ValueError):
        return None
    has_showroom = bool(profile.showroom_location)
    eligible = [p for p in proofs if _proof_eligible_for_slot(p, has_showroom=has_showroom, is_direct_online=is_direct_online)] or proofs
    used_ids = {str(b.get("act2_proof_id") or "") for b in (batch_used_briefs or []) if b.get("act2_proof_id")}
    fresh = [p for p in eligible if p["id"] not in used_ids] or eligible
    seed = sum(ord(ch) for ch in f"{profile.id}:{skeleton_id}:{len(used_ids)}")
    return dict(fresh[seed % len(fresh)])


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
    for key in ("trustLevers", "forbiddenClauses", "guestSegmentForbiddenSignals"):
        require(is_text_list(payload.get(key)) and bool(payload[key]), key)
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
    direct_capable = {
        "S03", "S05", "S08", "S09", "S10", "S11", "S12", "S13", "S14", "S15",
        *(f"S{i:02d}" for i in range(16, 51)),
    }
    prev_modes: list[str] = []
    for idx_slot, (sk, pivot) in enumerate(chosen):
        result = dict(sk, assigned_pivot_device=pivot)
        categories = sk.get("params", {}).get("focusCategory", [])
        if categories:
            focus_index = focuses[sk["id"]]
            if focus_index == 0 and mode == "random":
                focus_index = rng.randrange(len(categories))
            result["focus_category"] = categories[focus_index % len(categories)]
            focuses[sk["id"]] = focus_index + 1
        if not result.get("assigned_narrative_mode"):
            if normalize_skeleton_mode(mode) == "sequential":
                n_mode = str(sk.get("narrativeMode") or "guest_then_spokesperson")
            else:
                reg_id = region_ids[idx_slot] if idx_slot < len(region_ids) else ""
                reg_profile = get_region_profile(reg_id) if reg_id else None
                has_showroom = bool(reg_profile and reg_profile.showroom_location)
                can_direct = (not has_showroom) or (sk["id"] in direct_capable)
                if not can_direct:
                    n_mode = "guest_then_spokesperson"
                elif len(prev_modes) >= 2 and prev_modes[-1] == prev_modes[-2] == "guest_then_spokesperson":
                    n_mode = "direct_online"
                elif len(prev_modes) >= 2 and prev_modes[-1] == prev_modes[-2] == "direct_online" and has_showroom:
                    n_mode = "guest_then_spokesperson"
                else:
                    direct_prob = 0.65 if not has_showroom else 0.35
                    n_mode = "direct_online" if rng.random() < direct_prob else "guest_then_spokesperson"
            result["assigned_narrative_mode"] = n_mode
            prev_modes.append(n_mode)
        picked.append(result)
    try:
        act2_proofs = load_act2_proof_library()["proofs"]
    except (OSError, ValueError):
        act2_proofs = []
    if act2_proofs and picked:
        assigned_proofs = select_act2_proofs_for_batch(
            act2_proofs,
            region_ids,
            [str(item.get("assigned_narrative_mode") or "guest_then_spokesperson") for item in picked],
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
_STAGE1_TEXT_FIELDS = ("title", "copywriting", "hook", *SKELETON_COPY_FIELDS, "cta_keyword", "english_copywriting")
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
STAGE2_STORYBOARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["video_prompt"],
    "additionalProperties": False,
    "properties": {"video_prompt": {"type": "string", "minLength": 1}},
}


def build_narrative_topic_prompt(
    *, profile: RegionProfile, skeleton: dict[str, Any], library_meta: dict[str, Any],
    recent_history: list[dict[str, Any]], batch_used_briefs: list[dict[str, Any]],
    brand_brief: str = "", revision_feedback: str = "",
) -> str:
    topic_skeleton = {key: skeleton.get(key) for key in (
        "id", "name", "mechanism", "generatorQuestions", "guestLogic", "spokespersonLogic",
        "assigned_pivot_device", "assigned_narrative_mode", "focus_category", "market_fit_note", "brandRevealPolicy",
    )}
    is_direct_online = skeleton.get("assigned_narrative_mode") == "direct_online"
    mode_hint = (
        "本条为【主理人花花视角】，可以介绍拾花集珠宝，也可以大方介绍展厅、展厅人气与挑货服务；收口发最新翡翠图册/画册。"
        if is_direct_online
        else "本条为【访客花花视角】，分享逛拾花集珠宝展厅、挑翡翠、赏翠品茶的体验，也可以介绍展厅；收口发最新翡翠图册/画册。"
    )
    return f"""第 1 步 选题。为拾花集珠宝的{profile.name}版选定一个具体拍摄切口。最高准则：写文案要带脑子，懂常识，懂人性，不浮夸，且前 3 秒必须狠狠抓住刷视频的人。仅输出 title 和 creative_brief 的 JSON，不写口播或分镜，不执行命令或读写文件。
市场：{profile.name}（{profile.script_type}，货币：{profile.currency}，城市：{profile.cities}）
本地线索：{profile.local_cues}｜语气：{profile.tone_guide}
{mode_hint}
{TAIWAN_COPY_RULE if profile.id == 'tw' else ''}
【资深获客运营铁律：3 秒必须拉住人，8 秒内必须把事情说清楚！（来自 101 条实测爆款复盘）】
- 前端短视频唯一目标是获客（让人停滑并愿意开口留言），不是写散文讲故事！
- **0–3 秒（第一句 = 地区 + 人群 + 强事件）**：必须用 101 条爆款验证过的 8 大实战开场之一（学结构自由创作，绝不死抄同一句，严禁原片里的竞品名与开原石赌石）：
  1. 反向警告/避坑专柜：「台灣的姐姐，千萬不要在台北百貨買翡翠！」「在新加坡買翡翠最虧的一件事，就是先去了專櫃！」
  2. 突发大事/人传人新闻体：「台灣昨晚發生了一件大事，愛翡翠的圈子已經開始人傳人，第一件就是這裡開了一家源頭翡翠直營展廳！」「這幾天全台北都在傳一個地方…」
  3. 地域羡慕/全网眼红：「大家都要羨慕台灣人了，因為這裡開了一家源頭翡翠直營展廳，拾花集珠寶！」「呢下香港中環嘅姊妹哋真係要眼紅喇！」
  4. 现象揭秘/高比例从众：「為什麼台灣人都喜歡戴翡翠，不是因為有錢，而是這裡開了一家源頭翡翠直營展廳，拾花集珠寶。」（用逗号/句号，不用问号）
  5. 地域+精准年龄/人群点名+直接利益：「台灣四十歲以上的姐姐看過來，同樣種水這裡只要專櫃一半的價格！」
  6. 内行秘密/绝不去热门商圈：「到了新加坡才發現，真正懂行的人從來不逛烏節路，而是直奔源頭！」
  7. 敢公开底价/物价反差：「我敢說，我們是少數敢把緬甸源頭底價攤開講的二十年老牌！」「新加坡什麼都在漲價，買翡翠卻不用花大錢！」
  8. 限时赶场/情绪走心犒劳：「還好趕到了，台灣這場源頭翡翠特選展！」「台灣的姐姐，辛苦賺錢連自己喜歡的翡翠都不捨得買，賺錢的意義在哪！」
- **真实价差常识**：源头价差只说真实可信的「专柜买一件的钱，这里可以拿两三件」「同预算种水升一档」「去掉中间商差价直接拿一手源头价」；**严禁吹「专柜几万这里几千」的十倍夸张差价，也严禁写「几千块买冰种/高冰」**。
- **3–8 秒（紧接第二句 = 8 秒内把事情说清）**：拉停后 5 秒内必须立刻交代清楚「到底是什么事 / 是什么源头直营或展厅 / 核心价格或品质反差在哪」，绝不拖拖拉拉铺垫背景。
- **严禁 101 条爆款中 0 条使用的流水账日记开头**（如「周末在台北百货看中……」）。creative_brief.scene 只用一句简短日常话写清地点场合，不要抄写街景地标/红绿灯/穿搭等视觉镜头词（画面留给第 3 步分镜）。
骨架：{json.dumps(topic_skeleton, ensure_ascii=False)}
思维协议：{json.dumps(library_meta.get('thinkingProtocol', []), ensure_ascii=False)}
同骨架近期：{json.dumps(recent_history, ensure_ascii=False)}
同批已选：{json.dumps(batch_used_briefs, ensure_ascii=False)}
本批指定重点：{brand_brief or '无'}
上轮反馈：{revision_feedback or '无'}
标题用当地说法，十至十八字，自带反差/警告或悬念，避免数字、问号和空泛大词。简报写清人物、场景、诱因、亲眼证据、情绪变化、转身理由和代言承诺。CTA 意图选骨架的 ctaIntent 原值。"""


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
    - 15s ultra-fast slot (or explicit `max_duration <= 16`): allows down to 14s (`MIN_AD_DURATION_SEC`).
    - Normal auto-duration slot (`max_duration >= 20`): keeps the 20s floor so edits never silently shrink to 14s.
    """
    if not auto_duration:
        return max_duration
    if is_fast_15s or max_duration <= 16:
        return min(max_duration, max(4, min(min_duration, MIN_AD_DURATION_SEC)))
    normal_floor = 20 if max_duration >= 20 else MIN_AD_DURATION_SEC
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
            "稳定中近景正面交代源头保障与领画册口令，可带花花展厅赏翠或手持实体画册/无字莲花袋指向留言区。",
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
            "稳定中近景正面收口，呈现自然光实拍与权威证书保障，翻实体画册指向留言区。",
        ),
    },
    "product_spotlight": {
        "name": "单品龄段直推体",
        "target_min": 20,
        "target_max": 25,
        "beats": ("单品抓停段", "挑货价差段", "免费画册收口段"),
        "stage2_mode": "单品实看与展厅试戴（高颜值单品 + 花花欣赏）",
        "stage2_visual": (
            "柔和自然光下聚焦主打翡翠单品近景特写，切花花在展厅柔和窗光下温和迎镜与姐妹聊天。",
            "交错单品自然光微距轻转、花花在展柜前挑翡翠与迎光欣赏水头，搭配销售轻声讲解或茶台赏翠镜头。",
            "花花稳定中近景轻松收口，递出实体画册或无字精美礼盒，指向下方留言区。",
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
            "花花稳定正面利落报口令、翻实体画册或提无字莲花袋指向留言区，干净收尾。",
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
            "花花在展厅茶台或展柜旁稳定中近景正面收口，翻实体高清画册或精美礼盒，指向下方留言区自然收尾。",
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
            "切至窗边自然光实拍起光水头、销售给花花或素人细致讲解翡翠、花花开心赏翠品茶的松弛互动。",
            "花花正面轻松交代权威证书与包邮保障，翻开实体画册指向留言区自然收口。",
        ),
    },
}

AD_FORMAT_EXEMPLARS: dict[str, dict[str, tuple[str, str]]] = {
    "breaking_announce": {
        "simp": (
            "新加坡昨晚刚传开一件大事，爱翡翠的圈子已经开始人传人了！懂行的姐妹早就不去商场专柜当冤大头，全都在抢拾花集珠宝的缅甸源头一手货！专柜买一件的钱这里直接带走两三件，几百新币就能挑到水头透亮的好货，件件配权威证书直接寄到家！想要新款画册底下留言加一，拾花集珠宝，拾花集里，拾美好。",
            "从今天起大家全都要眼红新加坡了，因为以前去商场咬牙才买得起的天然翡翠现在直接源头价拿！拾花集珠宝缅甸源头直营店，上千款飘花手镯和挂件挑到手软，件件带证书包邮寄到家！想看这批新货底下留言翡翠，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "這幾天整個台灣翡翠圈都傳瘋了，懂行的姐妹買翡翠早就不去百貨專櫃花冤枉錢！說的就是拾花集珠寶，緬甸源頭直營店，千款翡翠任你挑，專櫃買一件的預算這裡能帶走兩三件，件件附鑑定證書！想看這批新款底下留言翡翠，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
            "從今天起全都要羨慕台灣姐姐了，在台灣買緬甸源頭天然翡翠直接按一手源頭價拿！拾花集珠寶砍掉層層轉手加價，單買一件也是源頭價，滿盤翡翠水頭清亮，每一件都配鑑定證書！想挑新款底下留言加一，發你最新翡翠畫冊。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "呢下香港啲姊妹真係要眼紅喇，喺香港買天然翡翠從此唔使再畀金行專櫃搵笨！講緊嘅就係拾花集珠寶，緬甸源頭直營一手供貨，過千款翡翠任你揀，唔使交商場天價舖租，證書跟足全港包郵送到屋企！想睇最新畫冊下面留言加一，我即刻發畀你。拾花集珠寶，拾花集裡，拾美好。",
            "呢幾日香港翡翠圈已經傳開晒，識貨嘅姊妹買完一隻即刻介紹成班老友去搶！就係拾花集珠寶，緬甸源頭直接供貨，滿盤手鐲水頭通透到發光，商場買一件嘅錢呢度直接帶走兩三件，一物一證寄到屋企門口！想睇新款下面留言翡翠，我發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
    "warning_compare": {
        "simp": (
            "在新加坡买翡翠最亏的一件事，就是还没看源头货就直接冲去商场专柜刷卡！专柜贵就贵在天价铺租和层层加价，拾花集珠宝是缅甸源头直营店，去掉中间商之后几百新币起就能挑到透亮好货，配齐证书包邮寄到家！想看画册底下留言翡翠，拾花集珠宝，拾花集里，拾美好。",
            "新加坡现在吃的用的全都在疯涨，买天然好翡翠却根本不用花大钱！说白了绕开商场中间差价，直接找拾花集珠宝拿缅甸源头一手货，专柜买一件的预算这里直接挑两三件，自然光实拍所见即所得，件件带证书寄到家！想挑心仪款式底下留言加一，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "台灣的姐姐，不要去專櫃買貴了！直接找拾花集珠寶，緬甸源頭直營店，千款翡翠任你挑，自然光實拍看清種水，每件都配鑑定證書。想看新款底下留言手鐲，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
            "台灣現在便當咖啡樣樣都在漲，買翡翠千萬別再去百貨專櫃花冤枉錢！直接找拾花集珠寶拿緬甸源頭一手貨，專櫃買一件的預算這裡能帶走兩三件，件件附鑑定證書。想逛逛這批新貨底下留言六六六，發你新款畫冊。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "九成九香港朋友都唔知，喺香港買天然翡翠，最蝕就係急住喺商場金行埋單！商場貴就貴喺天價舖租同轉手加價，拾花集珠寶緬甸源頭一手直供，慳返呢一大截之後，金行買一件嘅錢呢度直接揀兩三件，證書跟足順豐送到屋企！想睇最新款式下面留言加一，我即刻發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。",
            "香港姊妹買翡翠千祈唔好再做水魚，畀商場專櫃層層加價！直接搵拾花集珠寶拿緬甸源頭貨，一樣水頭嘅翡翠平過香港金行一大截，自然光實拍清清楚楚，件件跟權威證書送到屋企門口！想睇新款下面留言翡翠，我發畫冊畀你揀。拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
    "product_spotlight": {
        "simp": (
            "新加坡四十到七十岁的姐姐们听我一句劝，买飘花手镯千万别再去商场多花冤枉钱！看看拾花集珠宝这批缅甸源头一手货，水头清透戴上手立刻提气场，直接按源头价拿，几百新币起就能带走，配齐证书包邮寄到家！想看这批手镯底下留言手镯，拾花集珠宝，拾花集里，拾美好。",
            "新加坡爱戴平安扣的姐姐先别划走，同样预算你在商场只能看普通款，在拾花集珠宝直接拿下冰透源头货！缅甸源头直接供货，温润清亮怎么搭衣服都显高级，专柜一件的钱这里直接挑两三件，件件带证书寄到家！想要款式画册底下留言平安扣，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "台灣四十到七十歲的姐姐們，別去百貨專櫃買貴了！看看拾花集珠寶這批緬甸源頭翡翠，水頭清亮，千款翡翠任你挑，專櫃買一件的錢這裡能拿兩三件，件件配權威證書。想看新款底下留言畫冊，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
            "台灣愛戴飄花手鐲的姐姐，不要去專櫃多花冤枉錢了！看看拾花集珠寶剛到的緬甸源頭飄花手鐲，滿盤隨便挑，少了中間商層層加價，每件都附鑑定證書。想看手鐲款式底下留言手鐲，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "香港姊妹買飄花手鐲千祈唔好急住去金行捱貴價，睇下拾花集珠寶呢批緬甸源頭貨先！水頭清亮戴上手即刻顯貴氣，唔使交商場舖租，證書跟足包郵送到屋企門口！想睇下呢批手鐲下面留言手鐲，我即刻發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。",
            "香港四十歲以上嘅姊妹最識貨，戴翡翠蛋面戒指想夠體面又唔使使冤枉錢，直接睇拾花集珠寶！緬甸源頭一手供貨，顆顆飽滿起光，專櫃買一件嘅錢呢度揀兩三件，一物一證送到屋企！想睇最新款式下面留言戒指，我發畫冊畀你慢慢揀。拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
    "short_punch": {
        "simp": (
            "在新加坡买翡翠不想在专柜多花冤枉钱，认准拾花集珠宝这一家缅甸源头直营店就够了！全都是缅甸源头一手好货，千款翡翠任你挑，专柜一件的钱这里直接带走两三件，配证书包邮寄到家！想要画册底下留言加一，拾花集珠宝，拾花集里，拾美好。",
            "新加坡懂翡翠的姐妹早就集体绕开商场专柜，全都在找拾花集珠宝的缅甸源头一手货！直接省掉中间商差价，几百新币起就能挑到透亮好货，每件带证书直接寄到家！想看这批新货底下留言翡翠，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "這下全都要羨慕台灣姐姐了，在台灣買緬甸源頭翡翠直接按源頭一手價拿！拾花集珠寶千款翡翠任你挑，專櫃一件預算這裡帶走兩三件，件件配鑑定證書！想看最新款式底下留言加一，發你新款畫冊。拾花集珠寶，拾花集裡，拾美好。",
            "台灣買天然翡翠最不吃虧的地方我直接告訴你，認準拾花集珠寶就夠了！緬甸源頭直營店，千款翡翠任你挑，少了中間商加價，自然光實拍看清種水！底下留言翡翠，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "香港姊妹買天然翡翠唔想再畀專櫃搵笨，記住拾花集珠寶呢間緬甸源頭直營就夠喇！過千款翡翠任你揀，專櫃一件錢呢度帶走兩三件，證書跟足包郵到屋企！想睇畫冊下面留言加一，拾花集珠寶，拾花集裡，拾美好。",
            "香港搵好翡翠唔使再周圍撲喇，認住拾花集珠寶緬甸源頭一手貨，唔使交商場天價舖租！水頭清亮件件跟權威證書，全港包郵送到屋企門口！想睇最新款式下面留言翡翠，我即刻發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
    "guest_story": {
        "simp": (
            "到了新加坡才发现，真正懂翡翠的姐妹早就不逛商场专柜，全都偷偷直奔这家源头好货！我上手一试整盘飘花手镯水头清透起光，算下来根本不用交专柜铺租，差点就多花大几千冤枉钱！亲眼验过才敢喊你来看，这就是拾花集珠宝！缅甸源头一手供货配鉴定证书，底下留言加一领画册，拾花集珠宝，拾花集里，拾美好。",
            "差点在新加坡商场专柜多花冤枉钱，还好懂行的闺蜜一把拦住我，带我直奔这家缅甸源头好货！整盘手镯和挂件在自然光下透亮到惊艳，专柜一件的钱这里居然直接挑两三件，试完根本不想空手走！亲身比过才敢推，这就是拾花集珠宝！每件带证书包邮到家，底下留言画册看新款，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "台灣的姐姐，千萬別去專櫃買貴了，我剛看了拾花集珠寶這支飄花手鐲，水頭清透到驚豔，直接按源頭一手價拿！難怪懂行的都往這跑。親眼驗過才敢推薦，這就是拾花集珠寶！緬甸源頭直供件件附證書，底下留言畫冊我傳給妳。拾花集珠寶，拾花集裡，拾美好。",
            "差點在百貨專櫃多花冤枉錢，還好懂行朋友一把攔住我，帶我找到拾花集珠寶！整盤飄花手鐲和蛋面超透亮，專櫃一件的錢這裡直接拿兩三件，逛完真不想空手走。親身挑過才敢說，這就是拾花集珠寶！緬甸源頭翡翠配權威證書，底下留言畫冊領最新款式。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "差啲喺商場金行多使冤枉錢，好彩識貨老友一把拉住我，帶我直衝呢間緬甸源頭好貨！上手一睇滿盤飄花手鐲同平安扣通透到發光，價錢平過金行一大截，睇完真係忍唔住挑多隻！親眼驗過先敢推介，呢度就係拾花集珠寶！件件跟權威證書全港包郵，下面留言畫冊發新款畀你，拾花集珠寶，拾花集裡，拾美好。",
            "嚟到香港先知，真正識貨嘅姊妹早就唔去金行專櫃做水魚，全搵呢間緬甸源頭直營！我親手試戴咗幾隻飄花手鐲，水頭又清又顯白，同樣預算喺呢度直接揀兩三件，難怪人人買完都回頭！親身睇過先敢講，呢度就係拾花集珠寶！證書跟足送到屋企，下面留言加一發畫冊畀你，拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
    "light_qa": {
        "simp": (
            "新加坡好多姐妹最怕买翡翠花冤枉钱，其实只要记住一条：绕开商场铺租，直接找源头！拾花集珠宝缅甸源头一手供货，专柜买一件的钱这里直接拿两三件，几百新币起就能挑到透亮好货，每件配权威证书直接寄到家！想先看款式底下留言翡翠，我发画册给你。拾花集珠宝，拾花集里，拾美好。",
            "新加坡不少姐妹问我，同样预算凭什么别人戴的翡翠就是更透更亮？秘密就一句话：人家早就不去专柜交铺租了！拾花集珠宝缅甸源头直营店，自然光实拍配齐证书包邮寄到家！想看今年新款底下留言加一，拾花集珠宝，拾花集里，拾美好。",
        ),
        "trad": (
            "台灣好多姐姐買翡翠最怕買貴又怕看走眼，其實記住一條就夠了：直接跳過百貨專櫃找源頭！拾花集珠寶緬甸源頭一手供貨，千款翡翠任你挑，少了中間商加價，每件配權威證書！想先逛逛新款底下留言加一，發你最新畫冊。拾花集珠寶，拾花集裡，拾美好。",
            "台灣不少姐妹聊到挑翡翠，都說百貨櫃位隨便問問就貴到嚇人，其實早就可以直接看源頭！拾花集珠寶緬甸源頭直供，砍掉層層轉手加價，專櫃一件預算這裡直接挑兩三件，每一件自然光看清實物、證書跟足！想看最新款式底下留言翡翠，發你新款畫冊。拾花集珠寶，拾花集裡，拾美好。",
        ),
        "hk": (
            "香港好多街坊成日問，點解人哋用一樣預算買到嘅翡翠靚咁多，秘密得一句：唔好再去金行交舖租！拾花集珠寶緬甸源頭一手供貨，唔使層層加價，證書跟足順豐送到屋企門口！想睇最新款式下面留言加一，我即刻發畫冊畀你。拾花集珠寶，拾花集裡，拾美好。",
            "香港唔少姊妹第一次挑翡翠最驚做水魚買貴貨，其實認準緬甸一手源頭就搞掂！拾花集珠寶慳返商場層層加價，金行買一件嘅錢呢度直接揀兩三件，自然光實拍清清楚楚，一物一證寄到屋企！想睇下新款下面留言翡翠，我發畫冊畀你揀。拾花集珠寶，拾花集裡，拾美好。",
        ),
    },
}


def get_skeleton_ad_format(skeleton: dict[str, Any]) -> str:
    fmt = str(skeleton.get("adFormat") or "").strip()
    return fmt if fmt in AD_FORMAT_SPECS else "guest_story"


def get_ad_format_spec(skeleton: dict[str, Any]) -> dict[str, Any]:
    return AD_FORMAT_SPECS[get_skeleton_ad_format(skeleton)]


def _pick_format_exemplars(
    ad_format: str, profile: RegionProfile, *, is_direct_online: bool = False,
) -> tuple[str, str]:
    bank = AD_FORMAT_EXEMPLARS.get(ad_format) or AD_FORMAT_EXEMPLARS["breaking_announce"]
    if is_cantonese_profile(profile):
        ex1, ex2 = bank["hk"]
    elif profile.script_type == "繁體中文":
        ex1, ex2 = bank["trad"]
        if profile.id != "tw":
            target_name = _primary_opening_region(profile).split("、")[0]
            for old, new in (("台灣展廳", f"{target_name}展廳"), ("台灣", target_name)):
                ex1 = ex1.replace(old, new)
                ex2 = ex2.replace(old, new)
    else:
        ex1, ex2 = bank["simp"]
        if profile.id != "sg":
            target_name = _primary_opening_region(profile).split("、")[0]
            for old, new in (
                ("新加坡", target_name),
                ("几百新币就能挑到水头透亮的好货", "同样预算直接挑到高出两档的好货"),
                ("几百新币起就能挑到透亮好货", "同样预算直接挑到高出两档的好货"),
                ("几百新币起就能带走", "直接按源头一手价带走"),
            ):
                ex1 = ex1.replace(old, new)
                ex2 = ex2.replace(old, new)
    if is_direct_online:
        for old, new in (("台灣展廳", "源頭直營"), ("香港展廳", "源頭直營"), ("本地展厅", "源头直营"), ("展廳", "直營"), ("展厅", "直营")):
            ex1 = ex1.replace(old, new)
            ex2 = ex2.replace(old, new)
    return ex1, ex2


def _short_voice_style(profile: RegionProfile) -> str:
    if is_cantonese_profile(profile):
        return "地道香港繁體粵語爆款投流帶貨口吻（敢講、爽快、有衝擊力，自然用 係/唔使/做水魚/平一半/發畀你）"
    if profile.script_type == "繁體中文":
        return "正常通用大白話（繁體中文，不刻意拗方言），像爆款投流帶貨主播一樣爽快有衝擊力"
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
    showroom_beat: dict[str, str] | None = None,
    showroom_elements: list[dict[str, str]] | None = None,
    copy_angle: dict[str, Any] | None = None,
    corpus_seed: int | None = None,
) -> str:
    from workflows.clean_script_engine import build_clean_stage1_prompt
    from workflows.region_agents import get_region_agent

    region_agent = get_region_agent(profile.id)
    is_host = (
        skeleton.get("role_mode") == "host"
        or skeleton.get("assigned_narrative_mode") == "direct_online"
    )
    role_mode = "host" if is_host else "visitor"
    theme_id = str(skeleton.get("themeId") or "showroom").strip()
    is_fast_15s = bool(skeleton.get("fast_15s")) or duration <= 16
    if is_fast_15s:
        fast_hi = min(max(14, duration), 16)
        fast_lo = min(fast_hi, max(13, min_duration if min_duration <= 15 else 14))
        duration_rule = (
            f"⚡【15 秒极速快节奏版】（总时长目标 {fast_lo}–{fast_hi} 秒，含末尾 1 秒微笑定格，发声字数控制在约 60–75 字）："
            f"把当前模板浓缩成 3 句极短大白话，0–3s 直接抛最强钩子，中段 1 句核心卖点/对比，结尾 1 句干脆留口令，零废话零铺垫！"
        )
    elif auto_duration:
        hard_floor = resolve_effective_min_duration(
            min_duration=min_duration, max_duration=duration, auto_duration=True, is_fast_15s=False,
        )
        target_hi = min(duration, max(hard_floor, 28))
        target_lo = min(target_hi, max(hard_floor, 20))
        if theme_id == "tvc":
            duration_rule = (
                f"电影级 TVC 留白节奏，总时长落在 {target_lo}–{target_hi} 秒"
                f"（旁白精炼至约 45–85 字，给足自然光影与微距画面呼吸感，严禁塞满叫卖口播）"
            )
        elif theme_id == "drama":
            duration_rule = (
                f"故事短剧自然对白节奏，总时长落在 {target_lo}–{target_hi} 秒"
                f"（按四幕戏剧节拍与情绪停顿自然演绎，约 80–130 字）"
            )
        else:
            duration_rule = (
                f"最低 {hard_floor} 秒起、自然落在 {target_lo}–{target_hi} 秒"
                f"（最高 {duration} 秒，约 {round((target_lo - 1) * 5.0)}–{round((target_hi - 1) * 5.4)} 字）"
            )
    else:
        if theme_id == "tvc":
            duration_rule = f"固定 {duration} 秒 TVC 留白节奏（精简旁白约 45–85 字，留足光影呼吸）"
        else:
            lo_chars, hi_chars = _target_char_range(duration)
            duration_rule = f"固定 {duration} 秒（约 {lo_chars}–{hi_chars} 字）"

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
        agent_title=region_agent.title,
        opening_markers=opening_markers,
        duration_rule=duration_rule,
        suggested_cta=suggested_cta,
        slogan=slogan,
        recent_history=recent_history,
        batch_used_briefs=batch_used_briefs,
        brand_brief=brand_brief,
        revision_feedback=revision_feedback,
        topic=topic,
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


def _sanitize_spoken_field(text: str, *, is_trad: bool) -> str:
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
    if is_trad:
        out = out.replace("姐姐们", "姐姐們").replace("画册", "畫冊")
    out = _arabic_digits_to_chinese(out)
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


def sanitize_stage1_copy(item: dict[str, Any], profile: RegionProfile) -> dict[str, Any]:
    """Deterministically repair mechanical typos (digits, ?, banned word slips) so great try=1 copy never retries."""
    cleaned = dict(item)
    is_trad = profile.script_type == "繁體中文"
    for field in ("title", "hook", *SKELETON_COPY_FIELDS, "cta_keyword"):
        if isinstance(cleaned.get(field), str) and cleaned[field].strip():
            cleaned[field] = _sanitize_spoken_field(cleaned[field], is_trad=is_trad)
    for field in ("title", "hook", "guest_copy"):
        if isinstance(cleaned.get(field), str) and cleaned[field].strip():
            cleaned[field] = _smooth_region_comma_prefix(cleaned[field], profile)
    # Silently ensure closing brand slogan if LLM omitted it while writing naturally
    spokes = str(cleaned.get("spokesperson_copy") or "").strip()
    if spokes and "拾美好" not in spokes:
        slogan = "拾花集珠寶，拾花集裡，拾美好。" if is_trad else "拾花集珠宝，拾花集里，拾美好。"
        sep = "" if spokes[-1] in "。！!，" else "，"
        cleaned["spokesperson_copy"] = f"{spokes}{sep}{slogan}"
    if all(cleaned.get(f) for f in SKELETON_COPY_FIELDS):
        cleaned["copywriting"] = combine_skeleton_copy(cleaned)
    elif isinstance(cleaned.get("copywriting"), str):
        cleaned["copywriting"] = _smooth_region_comma_prefix(
            _sanitize_spoken_field(cleaned["copywriting"], is_trad=is_trad),
            profile,
        )
    # Keep hook aligned with start of sanitized guest_copy
    guest = str(cleaned.get("guest_copy") or "").strip()
    hook = str(cleaned.get("hook") or "").strip()
    if guest and hook and _spoken_only(hook)[:6] != _spoken_only(guest)[:6]:
        cleaned["hook"] = re.split(r"[。！？!?]", guest, maxsplit=1)[0][:24]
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
    if re.search(r"[?？\d]", title):
        issues.append("选题标题须用当地口语和中文数字，避免问号")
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


def validate_stage1_copy(
    item: dict[str, Any],
    profile: RegionProfile,
    skeleton: dict[str, Any],
    library_meta: dict[str, Any],
    *,
    recent_history: list[dict[str, Any]] | None = None,
    batch_used_briefs: list[dict[str, Any]] | None = None,
    duration: int | None = None,
    auto_duration: bool = True,
    min_duration: int = 4,
) -> list[str]:
    issues = validate_narrative_topic(
        item, profile, skeleton, recent_history=recent_history, batch_used_briefs=batch_used_briefs,
    )
    guest, pivot, spokesperson = (str(item.get(key) or "").strip() for key in SKELETON_COPY_FIELDS)
    copy = combine_skeleton_copy(item)
    if profile.id == "tw" and _TAIWAN_ONLINE_PURCHASE_RE.search(_spoken_only(copy)):
        issues.append("台湾口播不要写网上选购或下单，请直接讲翡翠卖点，结尾请观众留言拿画册")
    ad_format = get_skeleton_ad_format(skeleton)
    is_direct_online = skeleton.get("assigned_narrative_mode") == "direct_online"
    is_visitor_story = (ad_format == "guest_story") and (not is_direct_online)
    if not all(_count_spoken_chars(part) for part in (guest, pivot, spokesperson)):
        issues.append("三段口播（guest_copy / pivot_line / spokesperson_copy）均须有内容")
    spoken_chars = _count_spoken_chars(copy)
    if duration is not None:
        is_fast_15s = bool(skeleton.get("fast_15s")) or duration <= 16
        eff_max_dur = min(duration, 18) if (is_fast_15s and auto_duration) else duration
        hard_floor = resolve_effective_min_duration(
            min_duration=min_duration, max_duration=eff_max_dur, auto_duration=auto_duration, is_fast_15s=is_fast_15s,
        )
        floor = hard_floor if auto_duration else duration
        lo, _ = _target_char_range(floor)
        _, hi = _target_char_range(eff_max_dur)
        est_sec = estimate_copywriting_duration_sec(copy, min_duration=4, max_duration=max(eff_max_dur, 60))
        if auto_duration and hard_floor >= MIN_AD_DURATION_SEC and est_sec < hard_floor:
            min_chars_for_floor = max(lo, round((hard_floor - 2) * 5.2))
            issues.append(
                f"口播有 {spoken_chars} 个发声字（估算约 {est_sec} 秒），最低不能低于 {hard_floor} 秒（请至少写到 {min_chars_for_floor} 字）"
            )
        elif not lo <= spoken_chars <= hi + 10:
            issues.append(f"口播有 {spoken_chars} 个发声字，预留末尾两秒后须满足至少 {floor} 秒（{lo}–{hi} 字）")
    guest_ratio = _count_spoken_chars(guest) / max(1, spoken_chars)
    pivot_chars = _count_spoken_chars(pivot)
    if is_visitor_story:
        if not 0.15 <= guest_ratio <= 0.65:
            issues.append("第一段（客人抓人段）发声字数占比须在 15%–65% 内")
        if pivot_chars < 8:
            issues.append("第二段（实力背书段）发声字数至少须在 8 字以上")
        guest_signals = (
            *library_meta.get("guestSegmentForbiddenSignals", []), "評論", "畫冊", "發你", "帶你挑",
            "帶妳挑", "帶你揀", "帶妳揀", "幫你揀", "發畀你", "我們", "咱們", "我哋", "我屋企間舖",
        )
        if hits := sorted({term for term in guest_signals if term in guest}):
            issues.append(f"客人段出现推销或商家身份信号：{'、'.join(hits)}")

        if _GUEST_SELF_HUAHUA_RE.search(pivot + spokesperson):
            issues.append(
                "访客视角切入的文案不是花花本人，后段严禁自称「我是花花 / 我係花花」或以花花口吻收口，"
                "请改为「这就是拾花集珠宝 / 呢度就係拾花集珠寶」自然承接；只有非访客主理人直说模式才可自称花花"
            )
        if _FORCED_LEAVE_RE.search(guest):
            issues.append("访客剧情请保持简单自然，不要编造「请假去 / 请假跨岛」等刻意折腾的桥段")

        policy = skeleton.get("brandRevealPolicy")
        if policy == "pivot" and not re.search(r"拾花集珠[宝寶]", pivot + spokesperson):
            issues.append("第二段或第三段须点名拾花集珠宝")
        if policy == "early" and not re.search(r"拾花集珠[宝寶]", guest + pivot):
            issues.append("early 骨架须在前两段自然提及拾花集珠宝")
    else:
        if not 0.15 <= guest_ratio <= 0.65:
            issues.append("第一段（抓人开场段）发声字数占比须在 15%–65% 内，避免头重脚轻")
        if pivot_chars < 6:
            issues.append("第二段（实力背书段）发声字数至少须在 6 字以上")
    spoken_spokesperson = _spoken_only(spokesperson)
    if copy.count("拾花集") < 2 or not re.search(r"拾花集[里裡裏]拾美好$", spoken_spokesperson):
        issues.append("口播至少两处拾花集，结尾须带品牌 Slogan")
    origin_hits = re.findall(r"(?:[缅緬]甸)?(?:翡翠)?源[头頭](?:翡翠)?", copy)
    origin_ok = bool(origin_hits) if not is_visitor_story else bool(origin_hits and re.search(r"(?:[缅緬]甸)?(?:翡翠)?源[头頭](?:翡翠)?", pivot + spokesperson))
    if not origin_ok:
        issues.append("转身句或代言段须自然陈述一次缅甸源头翡翠或源头翡翠事实")
    elif len(origin_hits) > 3:
        issues.append("源头翡翠表述过多，请控制在 1–3 次内避免机械复读")

    hook = str(item.get("hook") or "")
    title = str(item.get("title") or "")
    cta = str(item.get("cta_keyword") or "").strip()
    spoken = "\n".join((copy, hook, title, cta))
    spoken_hook = _spoken_only(hook)
    spoken_guest = _spoken_only(guest)
    if not spoken_hook or (
        not spoken_guest.startswith(spoken_hook)
        and spoken_hook[:6] != spoken_guest[:6]
    ):
        issues.append("hook 须取自客人段开头")
    if not cta or cta not in spokesperson:
        issues.append("代言段须包含 cta_keyword 行动口令")
    banned = (
        *library_meta.get("forbiddenClauses", []), *SPOKEN_FORBIDDEN_TERMS, *JADE_CONFUSION_TERMS,
        *(term for term in SPOKEN_DOUBT_PHRASES if term not in {"带回家", "帶回家"}),
        "到底真不真", "到底是不是真的", "可能是", "说不定", "說不定",
        "順手要了份畫冊", "找店員要了畫冊", "一件件挑出來的", "嚴苛把關", "歡迎蒞臨",
    )
    if hits := sorted({term for term in banned if term in spoken}):
        issues.append(f"文案触碰口播红线：{'、'.join(hits)}")
    if re.search(r"[?？\d]", spoken):
        issues.append("口播、标题与口令不得用问号或阿拉伯数字")
    if re.search(r"(?:这|這|那|块|塊|件|懂|挑|選|选|买|買|戴|卖|賣|真)玉(?!米|兰|蘭)", spoken):
        issues.append("翡翠不得混称为玉")
    if is_cantonese_profile(profile) and not any(marker in copy for marker in CANTONESE_MARKERS):
        issues.append("香港版须有地道繁体粤语口语特征")
    if _FLAT_DIARY_OPENING_RE.search(spoken_guest) and not _STRONG_HOOK_SIGNAL_RE.search(spoken_guest[:20]):
        issues.append(
            "前 3 秒开头太像流水账（不要用「周末/昨天/那天我在…」平铺直叙），"
            "请直接用地域人群点名+强反向警告/避坑、差点买亏阻拦或预算反差抓停观众（如「台灣的姐姐，千萬不要在台北百貨買翡翠！」）"
        )
    first_sentence = re.split(r"[。！？!?]", guest, maxsplit=1)[0]
    first_sentence_chars = _count_spoken_chars(first_sentence)
    if duration is not None and first_sentence_chars < 15:
        issues.append(
            f"开篇第一句太短促（仅 {first_sentence_chars} 字），请自然连着说出地区、人群和核心看点"
        )
    if duration is not None and _WEAK_MOMENTS_OPENER_RE.search(first_sentence):
        issues.append(
            "开篇第一句太弱或太绕（没语言冲击力、不像爆款广告），"
            "请直接用强劝阻、专柜价差或一手源头直营狠句拍停滑屏"
        )
    if duration is not None and not _AD_HOOK_PUNCH_RE.search(guest[:50]):
        issues.append(
            "开篇第一段缺少爆款广告抓停钩子（不够抓注意力），"
            "请自然带出强劝阻/价差/热议/眼红/源头直营/宽龄段姐姐喊停之一"
        )
    if not _has_first_3s_region_marker(copy, hook, profile):
        issues.append(f"开头前十六个发声字及 hook 须含【{profile.name}】地区或城市标识")
    if copy.count("翡翠界") > 1:
        issues.append("全篇最多使用一个超级代号")
    if fact_issue := showroom_fact_issue(dict(item, copywriting=copy), profile):
        issues.append(fact_issue)
    if _SHOWROOM_AREA_MENTION_RE.search(copy):
        if is_direct_online:
            issues.append("非访客品牌直推模式严禁出现展厅面积数字（不写坪数/平方尺/平米），直接讲自然光实拍包邮送到家")
        elif any(bool(old.get("mentioned_showroom_area")) for old in (batch_used_briefs or [])):
            issues.append(
                "同批已有文案提及展厅面积，本条请勿复读面积数字（不写坪数/平方尺/平米），聚焦货品细节或源头直发"
            )
    if _AWKWARD_SHOWROOM_RE.search(copy):
        issues.append(
            "口播出现生硬违和的跨地区展厅表述（如「连线/飞去几万平方尺展厅」），"
            "非到店场景请改写为自然光实拍、缅甸源头直营、包邮送到家"
        )
    if _ATTRIBUTIVE_AREA_MODIFIER_RE.search(copy):
        issues.append(
            "禁止用「面积超过XXX的展厅/拾花集」这种生硬前置定语腔，太假！"
            f"如确需提面积，请拆成自然短句（{_area_speech_example(profile)}）"
        )
    if is_cantonese_profile(profile) and _CANTONESE_TYPO_RE.search(copy):
        issues.append("港式粵語出現錯別字「交界」，託付/交給請寫「交畀」")
    if is_cantonese_profile(profile) and _CANTONESE_UNNATURAL_RE.search(copy):
        issues.append("港式粵語請用「夾紅的 / 夾的士」，勿寫普通話直譯「拼紅的士」")
    if is_cantonese_profile(profile) and re.search(r"[發发][你妳]", copy):
        issues.append("港式粵語請用「發畀你 / 發畫冊畀你」，勿混入普通話「發你」")
    if _AI_JARGON_RE.search(copy):
        issues.append("翡翠行話請自然說「自然光看種水 / 水頭透亮」，勿生硬壓縮成「看種水量厚裝」或造詞「看晶底」")
    if _ONLINE_SELL_RE.search(copy):
        issues.append(
            "101 条爆款原片 0 条说「线上直卖/线上直营/线上选好/线上挑好/网上买/网上睇啱/源头直卖」（高客单翡翠提网购会立刻拉起客户防备心！）；"
            "请删掉线上/网上购选字眼，直接讲「缅甸翡翠源头直营、自然光实拍、包邮送到家、先领画册看款」"
        )
    if _LAB_REPORT_CLICHE_RE.search(copy):
        issues.append(
            "口播像实验室质检报告（请勿写「并排看/正面看侧面看/量过两枚厚度差不多/大小颗数接近/粗幼相近/转一圈看棉絮/逐样对/深浅疏密」），"
            "请用活人卖货口语直接讲种老水足、自然光清透起光、源头好价与权威证书"
        )
    if _CLUNKY_CURRENCY_QUOTE_RE.search(copy):
        issues.append("收口或报价表述生硬（请勿写「附新台币报价 / 用新币标清楚 / 港纸实价逐件标明」），请自然说「最新翡翠画册和报价」")
    if _EXAGGERATED_PRICE_GAP_RE.search(copy):
        issues.append(
            "价差表述过于夸张（请勿写「专柜几万块、这里只要几千块」这种十倍价差），"
            "请改为真实可信的「专柜买一件的钱，这里可以拿两三件」或「同预算种水直接升一档」"
        )
    if _LOW_PRICE_HIGH_ICE_RE.search(copy):
        issues.append(
            "价格与种水档次不符常识（请勿写「几百/几千块买冰种/高冰/玻璃种」），"
            "请改为「专柜买一件的钱，这里可以拿两三件」或「同预算种水升一档」"
        )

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
    counts = [_count_spoken_chars(str(item.get(field) or "")) for field in SKELETON_COPY_FIELDS]
    if not all(counts):
        raise ValueError("三段口播均须有发声字")
    duration = float(item["duration"])
    speak_end = round(duration - 1.0, 1)
    if speak_end < 2.0:
        raise ValueError("成片至少三秒，须预留一秒定格时间")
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


_STAGE2_VISUAL_RULES = """真实探店纪实：微单 35–50mm 手持，人物与背景同光向、色温、景深、曝光与颗粒，反射与接触阴影可信，无贴图感。满屏无黑边、无字幕、无水印。遵循花花参考图原貌、服装和饰品，不加领夹麦。配角与素人自然入画（以过肩/侧身/中远景为主，镜内无对白，嘴部动作自然）。
【101 原版必含的活人展厅与人气分镜（严禁全片拍成冷冰冰的桌面静物摆拍！）】
- 主理人花花模式：可大方展现展厅实景，穿插「大厅众多本地素人客人在展柜与货盘前挑选翡翠的热闹画面」「专业服务员/导购手持托盘耐心给素人客人讲解翡翠种水与圈口的镜头」「主理人花花在展厅货柜旁迎镜介绍拾花集珠宝与展厅」。
- 访客花花模式：可大方展现展厅实景，穿插「花花亲自在展厅满盘翡翠前俯身挑翡翠的镜头」「花花迎着自然光细看、真心欣赏翡翠水头的镜头」「专业销售站在身旁给花花一对一讲解翡翠的镜头」「花花坐在展厅雅致茶台边开心赏翠、轻抿品茶的镜头」，也可自然带过背景里其他素人挑货的人气氛围。
翡翠可用满盘快切，物件静止摆放、不自转，宏观与微距比例真实。手镯圈口 50–62mm（50–53mm 小圈口、54–58mm 常规款、59–62mm 大圈口），无凹槽平安扣 20–38mm（20–24mm、25–30mm、32–38mm 梯次），扁平观音佛公在无隔断黑绒盘按 25–52mm 陈列，蛋面钻戒 7–16mm。
色系只写正向描写。手镯与平安扣选飘蓝花、飘绿花、白冰、晴水、淡春彩、满绿、紫罗兰、粉紫或黄翡，手镯以浅亮透润为主。雕刻件可用白冰、晴水、满绿、黄翡、紫罗兰或少量黑亮墨翠。蛋面纯净起荧、纯色匀净，只用白冰、晴水、满绿、黄翡、紫罗兰、粉紫。
净腕单镯：干净无表无金属的单侧手腕只戴唯一一只，另一腕不戴镯。优先拍已妥帖佩戴后轻转端详。若拍套戴，五指并拢、拇指内扣，沿中空圆环轴线缓慢穿入，保证零穿模。代言/收口段可翻实体高清画册，末镜带无字金色莲花袋，指向下方留言区后闭唇微笑。"""
_CANTONESE_VOICE_LOCK = (
    "跨语种 100% 复刻花花本人清亮音色、声线、音高、共鸣和亲切尾音，"
    "用地道香港繁体粤语（廣東話）自然口播。"
)
_HUAHUA_SPEAKER_LOCK = (
    "【花花独播】@图片1 花花是唯一说话人。同步对白只对花花的口型，画面只露出花花的嘴部。"
    "花花画外音覆盖手部、托盘、商品或环境，画面中无人口型跟读。"
    "顾客、顾问等配角只做无声动作，台词进行时配角嘴部保持在画外。"
)


def _has_cantonese_voice_lock(video_prompt: str) -> bool:
    return bool(re.search(r"粵語|粤语|廣東話|广东话", video_prompt) and re.search(r"跨[语語]([种種]|言)", video_prompt))


def complete_stage2_storyboard_voice(
    video_prompt: str, profile: RegionProfile, *, is_three_ref: bool, model_id: str = "",
) -> str:
    if not video_prompt.strip():
        return video_prompt
    voice_notes = []
    if _HUAHUA_SPEAKER_LOCK not in video_prompt:
        voice_notes.append(_HUAHUA_SPEAKER_LOCK)
    if is_cantonese_profile(profile) and not _has_cantonese_voice_lock(video_prompt):
        audio = _storyboard_ref_tags(is_three_ref, model_id)[-1]
        voice_notes.append(f"聲音總控與各段畫外音只鎖定 {audio}。{_CANTONESE_VOICE_LOCK}")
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
    is_host = (
        skeleton.get("role_mode") == "host"
        or skeleton.get("assigned_narrative_mode") == "direct_online"
    )
    role_mode = "host" if is_host else "visitor"
    seed = sum(ord(c) for c in str(item.get("title") or skeleton.get("id") or "1"))
    refs_200 = (
        list(showcase_refs)
        if showcase_refs is not None
        else select_showcase_ref_images_200(
            count=2 if seed % 2 == 0 else 3,
            copywriting=str(item.get("copywriting") or ""),
            title=str(item.get("title") or ""),
            seed=seed,
        )
    )
    # With 2–3 showcase refs attached, total images >= 4, so audio is universally @音频1
    audio_tag = "@音频1" if refs_200 or not is_three_ref or model_id in _WAN_AUDIO_ONE_MODELS else "@音频3"
    duration_header = (
        f"【本条视频总时长：{duration}秒｜全部口播台词在{timeline['speak_end_sec']:.1f}秒前自然说完，最后1.0秒闭唇微笑定格】"
    )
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
_STORYBOARD_RANGE = (
    r"(?P<start>\d+(?:\.\d+)?)\s*(?:秒|s)?\s*[-–—~～至−]\s*(?P<end>\d+(?:\.\d+)?)\s*(?:秒|s)"
)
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
SHOT_STORYBOARD_HEADING = "【逐镜分镜】"
SHOT_STORYBOARD_HEADING_RE = re.compile(r"(?m)^[ \t]*【逐[镜鏡]分[镜鏡]】[ \t]*$")
_SHOT_HEADING_RE = re.compile(
    rf"(?m)^[ \t]*(?:[-*#]+[ \t]*)?[镜鏡][头頭][ \t]*\d+[ \t]*"
    rf"(?:[（(\[][ \t]*{_STORYBOARD_RANGE}[ \t]*[）)\]][ \t]*)?[：:][ \t]*\S"
)
_SHOT_SPEECH_RE = re.compile(
    r"(?m)^[ \t]*(?P<speaker>花花|富婆)[ \t]*(?:同步[对對]白|[画畫]外音|旁白)"
    r'[ \t]*[：:][ \t]*[「“"](?P<text>[^\n]+)[」”"][ \t]*$'
)
_SHOT_NO_SPEECH_RE = re.compile(r"(?m)^[ \t]*[无無]台[词詞][。.]?[ \t]*$")
_SPEECH_TIMELINE_RE = re.compile(
    r"(?im)^[ \t]*(?:[#*【\[]+[ \t]*)?(?:(?:口播|[台臺][词詞]|旁白)[时時][间間][轴軸]|(?:dialogue|voice-over|voiceover) timeline)\b"
)
_COPY_SPEAKER_RE = re.compile(r"(花花|富婆)\s*[：:]")
_SUPPORTING_SPEECH_LABEL_RE = re.compile(
    r"(?:富婆|[顾顧]客|(?:珠[宝寶]|[销銷]售)?[顾顧][问問]|店[员員]|[鉴鑑]定[师師]|"
    r"[镶鑲]嵌[师師]傅|配角)(?P<voice>同步[对對]白|[对對]白|[画畫]外音|旁白|台[词詞])?"
    r"[ \t]*[：:][ \t]*(?P<quote>[「“\"])?"
)
_SUPPORTING_SHOT_RE = re.compile(r"双人|雙人|两人同框|兩人同框|[顾顧][问問]|[顾顧]客|富婆|店[员員]|配角|[鉴鑑]定[师師]|[镶鑲]嵌[师師]傅")
_SUPPORTING_MOUTH_OFFSCREEN_RE = re.compile(
    r"(?:嘴部|口部|脸部|臉部|下半[张張][脸臉])(?:始[终終])?(?:在[画畫]外|不入[镜鏡])|"
    r"(?:仅|僅|只)(?:露出?|拍|保留)(?:配角|[顾顧][问問]|[顾顧]客)?(?:的)?(?:手|背影|肩)|"
    r"(?:配角|[顾顧][问問]|[顾顧]客)不入[镜鏡]"
)


def huahua_speaker_issue(copy: str, prompt: str = "") -> str | None:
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
            shot = shots[block.start():end]
            voice = _SHOT_SPEECH_RE.search(shot)
            if voice:
                picture = shot[:voice.start()]
                if _SUPPORTING_SHOT_RE.search(picture) and not _SUPPORTING_MOUTH_OFFSCREEN_RE.search(picture):
                    return f"镜头 {index + 1} 有花花口播和配角入画，请写清配角嘴部在画外，只拍手部、托盘或背影"
    return None


def _shot_dialogue_text(text: str) -> str:
    return "".join(char for char in text if unicodedata.category(char)[0] in "LMN")


def _spoken_turns(copy: str) -> list[tuple[str, str]]:
    turns: list[tuple[str, str]] = []
    speaker = "花花"
    start = 0
    for match in _COPY_SPEAKER_RE.finditer(copy):
        if text := copy[start:match.start()].strip():
            turns.append((speaker, text))
        speaker, start = match[1], match.end()
    if text := copy[start:].strip():
        turns.append((speaker, text))
    return [
        (role, "".join(text for _, text in group))
        for role, group in itertools.groupby(turns, key=lambda turn: turn[0])
    ]


def validate_shot_dialogue(prompt: str, copy: str) -> list[str]:
    """Check only the written shot dialogue, not a rendered video's audio."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return ["请用【逐镜分镜】，把每镜台词写在对应画面下面"]
    shots = prompt[heading.end():]
    blocks = list(_SHOT_HEADING_RE.finditer(shots))
    if not blocks or shots[:blocks[0].start()].strip():
        return ["请按顺序编号列出镜头，并把每镜台词写在对应画面下面"]
    if _SHOT_SPEECH_RE.search(prompt, 0, heading.start()) or _SPEECH_TIMELINE_RE.search(prompt):
        return ["只在对应镜头下列台词，去掉镜头之外的口播总表"]

    spoken: list[tuple[str, str]] = []
    for index, block in enumerate(blocks):
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(shots)
        body = shots[block.end():end]
        voices = list(_SHOT_SPEECH_RE.finditer(body))
        silent = list(_SHOT_NO_SPEECH_RE.finditer(body))
        if len(voices) + len(silent) != 1 or (index == len(blocks) - 1 and voices):
            return [f"镜头 {index + 1} 须有一行对应的对白、画外音或无台词，结尾定格写无台词"]
        if voices:
            spoken.append((voices[0]["speaker"], voices[0]["text"]))

    actual = [
        (role, _shot_dialogue_text("".join(text for _, text in group)))
        for role, group in itertools.groupby(spoken, key=lambda turn: turn[0])
    ]
    expected = [(role, _shot_dialogue_text(text)) for role, text in _spoken_turns(copy)]
    return [] if actual and actual == expected else ["各镜台词合起来须和定稿逐字一致，保持顺序与说话人，不漏句、不重复"]


def replace_shot_dialogue(prompt: str, copy: str) -> str | None:
    """Project edits onto existing shot boundaries, preserving the speaker in each shot."""
    heading = SHOT_STORYBOARD_HEADING_RE.search(prompt)
    if not heading:
        return None
    lines = itertools.groupby(_SHOT_SPEECH_RE.finditer(prompt, heading.end()), key=lambda line: line["speaker"])
    groups = [(role, list(group)) for role, group in lines]
    turns = _spoken_turns(copy)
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
    expected = [0.0, *points.values(), float(item["duration"])]
    if not _timeline_covers_checkpoints(_storyboard_time_windows(video_prompt), expected):
        checkpoints = " → ".join(f"{point:.1f}" for point in expected)
        issues.append(f"镜头时间须连续、无明显重叠，并依次经过第一段、第二段、第三段和定格切点（{checkpoints} 秒）")
    hits = [term for term in PROMPT_FORBIDDEN_TERMS if term in video_prompt]
    hits.extend(term for term in PROMPT_FORBIDDEN_UNNEGATED_TERMS if _has_unnegated_term(video_prompt, term))
    if hits:
        issues.append(f"分镜出现 2.1 视觉禁词：{'、'.join(hits)}")
    if is_cantonese_profile(profile) and not _has_cantonese_voice_lock(video_prompt):
        issues.append("香港分镜须显式锁定花花本人音色的跨语种粤语旁白")
    if fact_issue := showroom_fact_issue({"video_prompt": video_prompt}, profile):
        issues.append(fact_issue)
    return issues
