"""Product groups shared by request parsing and indexing the marketing library."""

import re

GROUPS = {
    "手镯": ["手镯", "镯子", "玉镯"],
    "吊坠": [
        "吊坠",
        "项链",
        "挂件",
        "平安扣",
        "观音",
        "笑佛",
        "佛公",
        "如意",
        "葫芦",
        "叶子",
        "无事牌",
        "福豆",
    ],
    "戒指": ["戒指", "蛋面戒", "指环"],
    "耳饰胸针": ["耳饰胸针", "胸针耳饰", "耳饰", "胸针", "耳钉", "耳坠", "耳环"],
    "手串": ["手串", "珠串", "珠链", "串珠"],
    "手链": ["手链"],
}
SIMPLIFY = str.maketrans(
    "鐲墜項鏈鍊掛觀葉無飾針釘環串臺灣個選預價錢證鑑實顏櫃與禮購買貨現場銀開贈蘆",
    "镯坠项链链挂观叶无饰针钉环串台湾个选预价钱证鉴实颜柜与礼购买货现场银开赠芦",
)
TRAD = str.maketrans("镯坠项链挂观叶无饰针钉环芦", "鐲墜項鍊掛觀葉無飾針釘環蘆")


def parse_style(label):
    name = re.sub(r"[、 /／和与與+·&]", "", label.translate(SIMPLIFY)).removeprefix("翡翠")
    for group, names in GROUPS.items():
        if name in names:
            if name in ("胸针耳饰", "耳饰胸针"):
                return group, "胸针和耳饰"
            return group, name
    raise ValueError("暂不支持这个款式：" + label)


# Clues in spoken copy can identify a category without being menu options.
CLUES = {
    "手镯": ("圈口", "正圈"),
    "吊坠": ("小坠", "佛", "翠叶"),
    "戒指": ("戒",),
    "耳饰胸针": ("耳针",),
}


def find_styles(copy):
    text = copy.translate(SIMPLIFY)
    return [
        group
        for group, names in GROUPS.items()
        if any(term in text for term in [*names, *CLUES.get(group, ())])
    ]
