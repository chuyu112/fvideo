"""花花八色翡翠秀。一次生成整片，按选项使用原版配乐或视频模型原声。"""

import random
import re
from dataclasses import dataclass

MUSIC_SHA256 = "c6efd8b4e66363e90038a9481c4348501db469232bec35792a6e08364d4ecf64"
NAME = "新中式高定汉服珠宝翡翠走秀"
# Pin the TVC-specific six-view sheet independently of the main studio identity.
IDENTITY_SHA256 = "67b616284c0cf47ccfa80cd49d4a1767d520828c0e110a528d013dd8fc0f1a6c"


@dataclass(frozen=True)
class Look:
    costume: str
    jade: str
    color: str
    styling: str
    direction: str
    scene: str
    hex: str = ""
    verse: str = "玉润生辉"

    @property
    def stone(self) -> str:
        return _STONE_NAMES.get(self.jade, f"通体{self.jade}")

    @property
    def garment_color(self) -> str:
        if self.jade == "天空蓝":
            # Keep the approved wardrobe blue. Only the stones take the lighter colour.
            return "明亮通透的天蓝色"
        # White ice is transparent. Echo its edge on the textile without making the outfit see-through.
        return "冰白色，主体不透肤，薄纱边缘映出冰白光" if self.jade == "白冰" else self.color

    @property
    def jewelry(self) -> str:
        stone = self.stone
        return (
            f"双耳围钻镶嵌耳饰｜左右耳各一枚{stone}蛋面耳坠，两颗主石均呈{self.color}。\n"
            f"锁骨短链｜一枚围钻镶嵌的{stone}蛋面吊坠，中央主石呈{self.color}。\n"
            f"围钻镶嵌戒指｜{self.rings('蛋面')}戒面呈{self.color}。\n"
            f"右腕整料圆条手镯｜一只{stone}手镯，整圈从内缘到外弧均呈{self.color}。"
        )

    def rings(self, cut: str = "") -> str:
        stone = self.stone
        hands = ("左", "右") if self.jade == "帝王绿" else ("右",)
        return "，".join(f"{side}手中指戴一枚{stone}{cut}戒指" for side in hands) + "。"


LOOKS = (
    Look(
        "青碧", "晴水", "清透偏绿的浅青绿色",
        "纯白棚。正面全身，人物占画高约八成，镜头与腰线齐平。自然中分，发顶轻轻撑起，"
        "头发向脑后盘成饱满扁椭圆发髻，一支细银簪横穿。"
        "晴水造型清雅修长，腰侧留一条轻软飘带，衣料显出清晰绿意。",
        "她垂眸静立，第一步向镜头走来，裙褶由中间向两侧舒展。硬切彩色近景，取景从眉眼到敞开的领口。她抬眼，"
        "晴水耳坠轻摆，吊坠贴在白皙锁骨下。右手顺着腰间飘带轻拂而过，短切拂过飘带的指尖，"
        "浅青绿色的晴水戒面接住亮光。切回全身，镜头贴着台步后退。下一步落地，长带在腰侧回落。",
        "晴水起步",
    ),
    Look(
        "朱砂", "红翡", "鲜亮的正红色",
        "正红棚。乌发深侧分，鬓发沿额角向后掠起，在后脑上方盘成丰厚舒展的单髻。一支花丝金凤钗斜贯髻面，"
        "凤尾顺着发髻向后展开，回眸时露出完整金凤侧影。"
        "朱砂造型华贵，腰部利落，后幅暗织凤羽，迈步时展开。",
        "红衣侧身掠过，肩膀先停，脸回向镜头。耳下红翡在发际外轻晃，正面露出红翡蛋面吊坠。"
        "右手落在腰侧，红翡戒面在柔哑的衣料前映出清晰的钻边，长袖自然垂在腕边。直到本组最后一帧，"
        "右手中指的红翡蛋面戒指从中心到边缘始终是鲜亮正红色，与锁骨下的正红色红翡吊坠一致，"
        "仅弧顶有一小点白色高光，身后凤羽暗纹缓缓落定。",
        "红袖回眸",
    ),
    Look(
        "月白", "白冰", "无色透明，边缘泛冰白光",
        "浅月蓝摄影棚，一道斜光从肩后穿过。月白造型轻盈，袖口用一层透光冰白纱。"
        "中分乌发如缎垂向后背，双耳露出，白花钗只点在一侧耳后。",
        "她垂眸，右手从透光纱袖中拂出。斜光穿过纱袖，勾亮白冰戒面的弧顶。镜头随她抬眼，"
        "白冰耳坠和锁骨间的单颗白冰吊坠浮出亮边。白纱从画边掠过。",
        "月下抬眸",
    ),
    Look(
        "墨韵", "墨翠", "漆黑如墨的纯黑色",
        "深灰暗棚。仍是同一位女超模，梳利落的古风高马尾。前额自然中分，发根微蓬，两鬓顺着耳廓向后上方梳拢，"
        "全部长发在头顶偏后高高扎成一束。马尾根部环扣一顶小巧的男式束发冠，黑色锦缎冠带绣银色卷云纹，"
        "正面竖起镂空银色花丝冠饰，中央嵌一颗椭圆乳白玉，冠尖点缀细珠。乌黑长马尾从冠后高高扬起，"
        "划出一道弧线，再顺直垂至腰背，发尾完全散开，不盘髻。额角各留一缕细发，耳垂与下颌线完整露出。"
        "保留原有女性五官、红唇和眉心一枚红色竖菱花钿。剑客服饰利落，握剑侧收袖，"
        "冠心乳白玉固定在发冠，锁骨下的墨翠吊坠主石通体漆黑。",
        "她侧身迈出最后一步，右肩略靠近镜头，右臂垂于身侧，右手反握剑柄，倒提一柄出鞘长剑。剑柄尾朝上，"
        "剑身从小指一侧向身后斜下延伸，剑尖低悬在地面上方，始终留在裙摆外侧。重拍，黑靴踏定。贴地镜头中，"
        "剑尖随最后一步轻摆后停住。镜头沿剑脊的冷光上摇，越过剑格，手背朝镜，"
        "握剑的右手中指戴漆黑墨翠蛋面戒指，围钻映出一线银光，戒面通体纯黑。袖边若露出右腕，"
        "可见一段纯黑光面的墨翠圆条手镯。镜头升至胸前，漆黑的墨翠蛋面吊坠贴在锁骨下方。"
        "镜头上摇到束发冠完整入画，深灰背景上一道窄侧光勾出高马尾的轮廓。她肩身不动，侧脸回眸，"
        "长马尾在肩后慢半拍回摆，漆黑的墨翠耳坠轻轻一荡。人和剑已静，水墨仍在身后翻涌。",
        "执剑女侠",
    ),
    Look(
        "紫云", "紫罗兰", "带柔和粉调的淡紫色",
        "柔和浅紫棚。乌发三七侧分，一道饱满的发浪掠过额角，在脑后横盘成低而宽的云髻。"
        "髻侧簇着一朵银丝累成的重瓣牡丹，细珠藏在花心。腰线清晰，旋身时下摆如花瓣展开。"
        "颈前紫罗兰蛋面吊坠迎光仍能看清柔和的粉紫色，白光只闪在外圈细钻和弧顶一线。",
        "她从侧身旋向正面，眼神先回到镜头，粉紫色紫罗兰耳坠与锁骨间粉紫色紫罗兰蛋面吊坠迎光。右臂向外舒展，袖片随之舒展，"
        "右手的粉紫色紫罗兰戒指划过裙摆，袖边偶露的紫罗兰手镯整段呈淡紫色，透着柔和粉调。身体停住，裙摆继续铺开。金箔笔触顺着裙摆的弧线擦过画边。",
        "紫云旋身",
    ),
    Look(
        "浅青", "天空蓝", "清透匀净的中浅天蓝色",
        "中性浅灰棚，白光。衣料保留晴日正午的明亮天蓝。"
        "乌发中分，发根轻蓬，发丝从两鬓顺滑后收，在脑后盘成宽展的扇形单髻。半月形镂银发梳沿髻顶嵌入，"
        "一排细小珍珠描出月弧。浅青是衣名。天蓝广袖随步展开，褶影仍然是蓝色。",
        "她干净利落地向身侧展袖。袖布顺势垂下，手背斜对镜头，天空蓝戒指在袖边迎光。下一拍收肩转正，"
        "露出两枚天空蓝耳坠与锁骨下的天空蓝吊坠。肩后白色细圆环与十字线对齐。最后一拍，右腕退出画面，镜头停在眼神上。",
        "浅青展袖",
    ),
    Look(
        "杏黄", "黄翡", "蜜糖金黄色",
        "白灰过渡棚。杏黄造型明艳，展袖时线条舒展。乌发偏分，"
        "沿耳后收成横向舒展的单髻，重心在后脑，正面头顶是一道自然弧线。一枝金累丝桂花横梳斜倚髻侧，"
        "露出双耳及下颌。雍容华贵，神态从容。",
        "侧影回转，广袖铺开，切回正面半身。右手顺势轻停在左肩外缘，前臂低于吊坠。"
        "耳饰、吊坠和中指戒面都是蜜糖金黄色。袖口覆腕，若露出一小截手镯，也只呈蜜糖金黄色。",
        "杏黄转身",
    ),
    Look(
        "绿织", "帝王绿", "浓正鲜亮的帝王绿色",
        "黑底左右两道冷蓝竖光同时亮起，光柱只照背景。乌发光洁后收，厚实端正的盘髻托起明制金凤冠。"
        "冠心金凤昂首，双翼由数层镂空金羽向两侧舒展，帝王绿小颗粒点缀羽眼，两束细珠穗垂在耳后，"
        "正面露出完整耳坠。绿织造型保留凤冠霞帔的仪式感，霞帔分垂两侧。"
        "拖尾宽阔，肩外和裙裾少量鎏金点缀，锁骨中央完整露出。",
        "正面半身，凤冠两翼对称，耳下满绿帝王绿耳坠与锁骨下满绿帝王绿围钻蛋面吊坠同框。切到腰侧，手背向镜，"
        "双手在腰前自然错开，宽袖自然垂落。两枚满绿帝王绿蛋面戒指同时朝向镜头，互不遮挡。拉开全身，凤冠顶端、"
        "肩线、腰封、裙裾完整入画，左右光柱立在裙幅之外。",
        "凤冠霞帔",
    ),
)
PAIRS = tuple((look.costume, look.jade) for look in LOOKS)
def color_look(jade: str, costume: str = "", color: str = "", hex_code: str = "", verse: str = "玉润生辉") -> Look:
    # A swatch is a UI hint only. The written colour, never the hex, describes the jade.
    if not hex_code:
        tones = {"粉": "EB9EBB", "紫": "AD85CD", "绿": "37A968", "蓝": "63ABDD", "黄": "E8AB31",
                 "青": "539C95", "白": "F0F5F7", "红": "C73A40", "橙": "F78B42", "黑": "24242B"}
        hex_code = next((tones[c] for c in jade + color if c in tones), "88969D")
    return Look(costume or jade.removesuffix("色")[:2] or jade, jade, color or jade,
                "柔光棚拍，发丝收至耳后，露出双耳与锁骨。", "台步向前，侧身回眸，镜头切近肩颈。",
                "衣玉相映", hex_code, verse)


EXTRA_LOOKS = (
    color_look("粉紫色", "粉霞", "柔和透亮的浅粉紫色", "DCA4D7", "粉霞映玉"),
    color_look("油青", "青岚", "沉静偏灰的深青绿色，细腻油润", "4A7269", "青岚入袖"),
    color_look("苹果绿", "青果", "明快微偏黄的鲜嫩苹果绿", "95CB50", "新绿初匀"),
    color_look("甜绿", "春芽", "清甜柔润、明度偏高的浅鲜绿色", "77DA9B", "春意盈盈"),
    color_look("辣阳绿", "翠焰", "饱满浓艳、高饱和的鲜阳绿色", "00A448", "翠色灼灼"),
    color_look("阳绿", "晴翠", "明亮鲜正、略带暖意的阳绿色", "34B960", "日照晴翠"),
)
PALETTE = LOOKS + EXTRA_LOOKS


# The masthead verse belongs to the cover. Each inside page follows its jade, even after reordering.
COVER_VERSE = "罗衣何飘飘"
VERSES = {
    "晴水": "一襟春水", "红翡": "红袖添香", "白冰": "月华如练", "墨翠": "墨色藏锋",
    "紫罗兰": "紫绡凝露", "天空蓝": "天光入玉", "黄翡": "杏色流金", "帝王绿": "翠映华裳",
}


@dataclass(frozen=True)
class VerseStyle:
    family: str
    label: str
    size: int


# The sizes compensate for each typeface's ink coverage on a 1080-unit short edge.
# Allocate the full set even for a partial selection so manual reordering keeps the style.
_VERSE_STYLES = (
    VerseStyle("Xingkai SC", "清秀行楷", 114),
    VerseStyle("Kaiti SC", "端正楷书", 104),
    VerseStyle("LingWai SC", "凌慧细笔", 146),
    VerseStyle("Weibei SC", "北魏碑体", 110),
    VerseStyle("Libian SC", "隶变体", 100),
    VerseStyle("HanziPen SC", "翩翩硬笔", 133),
    VerseStyle("Baoli SC", "报隶体", 98),
    VerseStyle("Hannotate SC", "手札体", 120),
)


def verse_styles(seed: int) -> dict[int, VerseStyle]:
    shuffled = random.Random(seed).sample(_VERSE_STYLES, len(_VERSE_STYLES))
    return dict(enumerate(shuffled, 1))


def selected_typography(seed: int, order: list[int]) -> dict[int, VerseStyle]:
    pool = verse_styles(seed)
    free = iter(style for i, style in pool.items() if i not in order)
    return {i: pool[i] if i in pool else next(free) for i in sorted(order)}


# Keep the print spelling separate from the numeric shot IDs used by task recovery.
_NUMBER_FORMS = (
    ("01", "02", "03", "04", "05", "06", "07", "08"),
    ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT"),
    tuple("一二三四五六七八"),
    tuple("壹贰叁肆伍陆柒捌"),
)


def issue_labels(seed: int) -> tuple[str, ...]:
    # Choose a balanced spread once per edition, not once per frame. Long English
    # words need an open margin, so keep them out of the narrow cover and finale.
    forms = [0, 0, 2, 3, 3, 1, 0, 3]
    if seed:
        rng = random.Random(f"issue:{seed}")
        positions = (1, 2, 4, 5, 6)
        inside = [forms[i] for i in positions]
        rng.shuffle(inside)
        for i, form in zip(positions, inside, strict=True):
            forms[i] = form
        forms[7] = rng.choice((0, 2, 3))
    return tuple(_NUMBER_FORMS[form][i] for i, form in enumerate(forms))


# Native lettering is rendered by the video model. Describe a composition it can
# see, not just a font name. Keep the ink tied to the jade and the grid to the shot.
_TITLE_INK = {
    "晴水": "深松烟墨", "红翡": "暖象牙白", "白冰": "深藏青墨", "墨翠": "象牙白",
    "紫罗兰": "黑葡萄紫墨", "天空蓝": "深靛墨", "黄翡": "近黑的焦茶墨", "帝王绿": "暖象牙白",
}

# Each tuple specifies headline, wardrobe caption, issue number and verse.
_PAGE_TYPE = (
    ("刊头下方分列发髻两旁，宽扁重宋", "右侧腰线外", "刊头右端分两行，编号大一倍", ""),
    ("右上沿页边纵排，窄长宋体，落笔尖锐", "左下裙摆外", "左上横排，字母疏排，编号与其齐底",
     "左侧肩线外"),
    ("横排居中，天头留白，秀长细宋，字距舒展", "左侧肩线外", "横题右端，基线对齐",
     "右侧腰线外"),
    ("大字分列头顶两侧，方正碑体，横平竖直", "左侧腰线外", "顶端正中分两行，上小下大",
     "右侧肩线外"),
    ("左上横排，瘦长宋体，撇捺舒展", "右侧肩线外", "左下斜体横排，放大尾字",
     "左侧肩线外"),
    ("分列发髻两侧，与眉线齐底，重宋横细竖粗", "右侧肩线外", "左下独立两行，疏排 LOOK，细横线下放大编号",
     "左侧肩线外"),
    ("横题右对齐，扁阔重宋，留足头顶空白", "左侧肩线外", "左上横排，窄体大号编号",
     "右侧腰线外"),
    ("左上纵排，端庄大宋，避让冠饰", "右侧腰线外", "右上分两行，字母在上，编号居中",
     "左侧腰线外"),
)


def _native_lettering(look: Look, index: int, label: str, style: VerseStyle) -> str:
    headline, costume, issue, verse = _PAGE_TYPE[index]
    if len(look.jade) != 2 and index in (0, 3, 5):
        headline = "完整横排在刊头下，窄长宋体" if not index else "整词在左上纵排，重宋横细竖粗，留出头顶空白"
        costume, verse = ("左下裙摆外", "右侧肩线外") if index else ("右侧腰线外", "")
        if index:
            issue = "右上独立两行，编号放大"
    if len(look.jade) > 3:
        headline += "，长题整列缩小一档"
    ink = _TITLE_INK.get(look.jade, "近黑墨色")
    line = (f"本套印字｜玉名「{look.jade}」{headline}。本页文字统一用{ink}。"
            f"衣名在{costume}独立竖排小字「{look.costume}」。编号「LOOK {label}」在{issue}。")
    if index:
        line += f"衣名另一侧竖排「{VERSES.get(look.jade, look.verse)}」，放在{verse}，错开高低。"
    return line + f"竖诗用{style.label}，字号{style.size}。"


@dataclass(frozen=True)
class Fashion:
    silhouettes: tuple[str, ...]
    details: tuple[str, ...]
    fabrics: tuple[str, ...] = ()


# Keep construction cues independent from the stone palette and from camera position.
_FASHION = {
    "新中式": Fashion(
        ("长对襟外衫与直落细褶裙", "偏襟短上衣衔接长裙", "斜裁长衫错落叠穿", "收腰长袍配弧形摆"),
        ("细滚边沿襟线转折", "侧腰盘扣排成短弧", "侧缝嵌入同色细绦", "留白处隐约浮出折枝纹"),
    ),
    "唐代": Fashion(
        ("高腰阔摆长裙配轻薄披帛", "短襦与放射状长裙", "半臂外搭配曳地裙", "宽博长衣叠高腰裙"),
        ("裙摆暗织团花", "后肩的飘带纹绕出长弧", "裙侧缀小片宝相花绣", "联珠纹沿后摆疏密展开"),
    ),
    "宋代": Fashion(
        ("直身长褙子配百褶裙", "窄襟长衫配细褶长裙", "对襟短衫与长裙上下分裁", "瘦长褙子罩疏褶裙"),
        ("襟缘细绣兰草", "裙侧留大幅素面", "背幅用疏淡的远山暗纹", "裙褶中若隐若现折枝花"),
    ),
    "现代": Fashion(
        ("立体收腰长礼裙", "西装式短外套配长裙", "斜裁流线礼服", "雕塑感肩线配垂直长裙"),
        ("隐形省道收出腰线", "裁片边缘干净无明线", "侧腰单褶勾勒曲线", "后摆以直线拼缝收束"),
    ),
    "前卫": Fashion(
        ("不对称包裹式长裙", "弧形外轮廓与窄腰长裙", "折纸式腰部结构配长摆", "斜向层叠的雕塑礼服"),
        ("肩外围出弧形褶片", "腰侧立体折扇向后展开", "裙幅浮现几何压纹", "裙侧纱层形成轻微悬浮感"),
    ),
    "潮牌": Fashion(
        ("短款机能夹克配阔腿工装裤", "宽肩飞行夹克配束脚长裤", "短款棒球衫叠穿直筒裤", "工装马甲配伞兵裤"),
        ("侧腰以同色织带收束", "侧缝拼接轻量网眼面料", "后幅用放大的弧形车线", "侧摆压出运动感双线"),
        ("高密棉斜纹", "同色防撕裂尼龙", "压纹空气层面料", "哑光科技棉"),
    ),
    "复古": Fashion(
        ("旧上海斜襟礼服", "复古收腰伞摆裙", "垂坠小披肩叠长礼服", "弧肩外套配高腰长裙"),
        ("后摆织入扇形暗花", "腰侧收成放射褶", "肩外点缀复古缎结", "下摆用装饰艺术风格曲线"),
    ),
    "高定西装": Fashion(
        ("戗驳领单扣收腰西装配高腰直筒西裤", "双排扣宽肩西装配垂坠阔腿裤",
         "缎面青果领晚宴西装配侧缝滚边长裤", "无领深V短西装配高腰锥形西裤"),
        ("衣缘手工拱针", "腰部用长公主线收省", "袋盖顺腰线斜裁", "肩线平直、袖山略微抬起"),
        ("精纺羊毛", "羊毛真丝混纺", "哑光羊绒呢", "细斜纹西装料"),
    ),
    "民国复古风": Fashion(
        ("海派改良斜襟旗袍，敞开的弧形领口", "短款小西装搭配低方领真丝旗袍",
         "低圆领长款旗袍搭配短披肩", "海派偏襟短衫配高腰八片长裙"),
        ("腰侧盘花扣收束", "同色细嵌条描出流畅曲线", "下摆暗织玉兰花影", "局部采用老上海扇形几何绣纹"),
        ("素绉缎", "同色暗花真丝", "丝绒与薄绉纱", "提花香云纱"),
    ),
    "科幻风": Fashion(
        ("悬弧肩线的流线连体长裤", "仿生分片短外套配锥形长裤",
         "一体成型的曲面礼服", "立体折面上衣配无缝直筒裤"),
        ("曲面衣片沿肩胛展开", "局部使用同色半透明叠片", "侧缝以细密激光压纹勾线", "衣摆形成轨道状弧线"),
        ("微压纹科技织物", "柔哑涂层面料", "同色微孔提花", "半哑光弹力织物"),
    ),
}
# Keep the original mix (and its cache keys) when no style has been selected.
DEFAULT_STYLES = tuple(_FASHION)
_FASHION.update({
    "新潮": Fashion(
        ("斜裁短西装叠低领背心配落地阔腿裤", "短款廓形夹克配高腰弧线裤",
         "露锁骨的单肩长上衣配直筒西裤", "宽肩短马甲配不对称裹身长裙"),
        ("利落斜向拼缝从肩外侧收至腰间", "下摆错落叠出两道锐角",
         "外侧用宽幅折边勾勒轮廓", "腰间同色哑光皮革拼接"),
        ("涂层斜纹棉", "挺括双面缎", "细纹哑光皮革", "高密精纺面料"),
    ),
    "新生代": Fashion(
        ("方领短针织衫配高腰百褶中裙", "轻薄开衫叠圆领背心配直筒牛仔裤",
         "敞领短衬衫配微阔长裤", "简洁低圆领上衣配轻盈的伞摆长裙"),
        ("袖口用细密罗纹收边", "衣摆以轻柔弧线收束", "侧缝藏入细褶", "肩线自然落下"),
        ("细针棉织物", "轻薄棉麻", "柔软天丝", "水洗棉布"),
    ),
})
STYLE_KEYWORDS = tuple(_FASHION)
# Standalone fixed wardrobe from the original TVC, indexed by look, never by shot position.
ORIGINAL_STYLE = "原版汉服"
_HANFU = (
    "青碧直身对襟长褙子过膝，两侧襟边和宽直袖口疏绣白花。米白平口内搭，青碧高腰封正中系米白小结，"
    "两条细长飘带垂至膝下。素面青碧百褶裙直落鞋面。外袍与百褶裙呈晴水浅青绿色，宽袖随动作自然滑落。",
    "朱砂正红重缎大袖礼服，黑色窄束腰，交领在锁骨下方相叠。盘金绣凤凰从腰侧铺向曳地后摆，凤尾随步伐逐层展开。",
    "月白色轻纱外衫近乎纯白，只在褶影里透极淡冷蓝，内搭白色宽弧领，披纱落在背后。",
    "玄黑暗纹长袍、银腰带，交领向两肩打开，内襟落在吊坠下方，右袖收至小臂。",
    "粉紫色暗花缎短襦，宽弧领，腰结偏侧。淡紫色渐变至白色的长裙外罩数层轻纱，写意牡丹从裙底向上渐疏。",
    "织锦外袍、广袖、高腰封和长裙通身明亮天蓝，阴影仍是蓝色。对襟敞开露出两侧锁骨，平口内搭浅一阶，"
    "上缘在吊坠下方两指。银丝云鹤暗纹从后肩延伸至袖背。",
    "广袖外袍、平口内搭、高腰长裙通身蜜糖金黄色，金线桂花暗纹由腰侧铺向裙裾，宽袖随动作自然滑落。",
    "明制帝王绿重锦大礼服，鎏金龙凤从肩外铺向宽阔拖尾，霞帔分垂两侧，方领中央露出完整锁骨。",
)
_FABRICS = ("哑光真丝", "柔雾绉缎", "细密提花", "轻盈丝罗叠衬", "丝绒与同色缎面", "挺括绢纺", "水波纹缎")


@dataclass(frozen=True)
class Design:
    label: str
    brief: str
    main: str


def dress_design(look_id: int, styles: tuple[str, ...], revision: int) -> Design:
    """Stable for the approved preview, including after reorders, refreshes and retries."""
    slot = look_id - 1
    if styles == (ORIGINAL_STYLE,):
        brief = (_HANFU[slot] if slot < len(_HANFU) else
                 "同色暗花长褙子，低方领内搭与垂地百褶裙，宽袖自然垂落。")
        return Design(ORIGINAL_STYLE, brief, ORIGINAL_STYLE)
    presets = tuple(name for name in styles if name in _FASHION)
    custom = tuple(name for name in styles if name not in _FASHION)
    if not presets:
        # A free-form brief lets the model choose the cut, without inheriting a preset.
        focus = ("肩线与腰省", "衣片比例与层叠", "面料肌理与垂坠", "外轮廓与下摆", "局部褶裥与收边")
        selected = custom[(slot + revision) % len(custom)]
        detail = focus[(revision + 2 * slot) % len(focus)]
        return Design(selected, f"以「{selected}」为主，围绕{detail}设计新款，自主选择相符的材料和裁剪。", "")
    cycle, primary = divmod(slot + revision, len(presets))
    main = presets[primary]
    accent = main
    if len(presets) > 1:
        step = 1 + (cycle + slot) % (len(presets) - 1)
        accent = presets[(primary + step) % len(presets)]
    shapes, details = _FASHION[main].silhouettes, _FASHION[accent].details
    shape = shapes[(cycle + slot) % len(shapes)]
    detail = details[(cycle // len(shapes) + slot) % len(details)]
    fabrics = _FASHION[main].fabrics or _FABRICS
    fabric = fabrics[(revision + slot * 3) % len(fabrics)]
    if main != accent:
        detail = (detail.replace("裙摆", "下摆").replace("裙侧", "侧缝")
                  .replace("裙幅", "衣片").replace("裙褶", "褶裥"))
    label = main if main == accent else f"{main}×{accent}"
    return Design(label, f"以{main}的{shape}为轮廓，面料为{fabric}。局部融入{accent}细节，{detail}。", main)



_STYLE = (
    "【二、整体视觉风格与珠宝规范】\n"
    "服装按每组的主风格确定廓形与妆发，辅助风格只影响局部工艺。"
    "国际高定时装珠宝秀、竖版时尚杂志动态封面与国风电子时尚MV相结合。"
    "品牌「拾花集珠宝」，系列《东方霓裳·翡翠共赏》。\n"
    "以翡翠定衣色，全片无珠链。每组镜头结束，在下一组入点整套硬切换色，双耳、锁骨、"
    "手指和右腕的四类翡翠在同一帧全部换好。每套按该段逐件指定的颜色呈现。每组只准一种玉色。"
    "服装主色与该组四类玉石一一对应，内外层不拼撞色。金属、背景和灯光均不改变玉色。绸缎压低反光，玉石透光，"
    "耳坠、吊坠和戒指各自主石的弧顶留一道柔亮的月牙光，细钻围镶只闪细碎白光。四类始终佩戴。\n"
    "每组只用文字设计一套新款。根据本组风格自由设计裁片、面料层次、纹样细节和收边。"
    "融合成一件完整作品，造型定下后，组内各机位保持版型、材质和纹样一致。\n"
    "1. 双耳各一枚白金围钻镶嵌翡翠蛋面短耳坠。乌发收至耳后，耳垂至下颌之间没有发丝和簪穗。\n"
    "2. 极细锁骨短链只配一颗椭圆弧顶翡翠蛋面吊坠，白金细爪、单圈小钻。贴在锁骨窝正下方的肌肤上，"
    "坠底和衣领之间留两指宽净肤。领缘向两边打开，肩部装饰避开颈前。\n"
    "3. 围钻镶嵌翡翠蛋面戒指的数量和左右手位置按各套分镜逐项佩戴。手指舒展，手背略朝镜头，戒面迎光。\n"
    "4. 右腕只戴一只整料圆条翡翠手镯。手镯随每次换装更换，不单为露镯抬手。走秀、抬手、"
    "展袖时袖口随动作自然垂落，手镯可露出、半遮或完全藏在袖中，不要求四类同时入镜。若手镯入镜，"
    "哪怕只露出一小段，也要呈现本套指定的玉色。"
)


_PERSON = (
    "【三、人物统一锁定】\n"
    "不设固定首帧。@图片1 是唯一人物基准，六格均为花花本人。从左到右，第4格正脸特写锁定脸宽、"
    "面颊饱满度、眼距、鼻翼、唇形和下巴长度，第5格侧脸特写校准鼻梁、下颌弧度和侧脸轮廓。"
    "左侧第1至3格为正、侧、背全身照，只参考头身比例、肩宽和身形。第6格只参考后脑轮廓。"
    "不沿用白色短袖、黑色短裤、披发或垂钻耳饰。妆发、服装和四类翡翠按各组指定造型呈现。"
    "成片只拍一人，首帧直接进入走秀，不展示参考图和六格排版。"
    "全片同一位二十多岁的东亚职业超模，高挑修长，肩颈舒展，保留本人脸型，肤色白皙，乌黑长发，利落长眉、"
    "清冷眼神、丝绒红唇。神态从容，嘴唇自然闭合，不说话、不对口型。台步稳，目光先于肩线转向镜头，"
    "衣摆比身体晚半拍停下。\n"
    "全部为成年女性高定秀场妆发，露额露耳，鬓角干净。按各组描述设计发型，华贵造型乌发丰厚有光泽，"
    "发型干净流畅，耳垂以下留空。衣料的细节集中在肩外、后幅和侧缝，"
    "领口和袖缘少用繁绣。"
)


_NEGATIVE = (
    "【九、负面提示词】\n"
    "人物换脸、五官漂移、幼态妆发、左右对称发包、双环盘发、筒状高髻、厚重齐刘海、垂发盖耳、"
    "发饰跨造型残留。高领封颈、衣襟盖住吊坠、珠链、长链、叠链、绳编挂件、超大吊坠、吊坠压在衣料上、"
    "戒指消失、首饰换手、玉色混杂、塑料质感。上组手镯残留、戒面串色、耳饰左右异色、吊坠或戒指主石被高光漂白、"
    "旧款从袖口再次出现。道具遮脸、手指畸形、服装融化、原地连续转圈、拼贴越界、文字压住珠宝、"
    "无关水印、对白字幕、画幅黑边。"
)


# The manuscript uses decimal seconds. Only round once, at the 24 fps edit boundary.
INTERLUDE_START = 11.6
INTERLUDE_END = 13.1
FINALE_START = 21.2
ENDING_START = 24.7
_STARTS = {
    1: (0,),
    2: (0, INTERLUDE_END),
    3: (0, 6.2, INTERLUDE_END),
    4: (0, 6.2, INTERLUDE_END, 18.5),
    5: (0, 6.2, INTERLUDE_END, 18.5, FINALE_START),
    6: (0, 3.5, 6.2, INTERLUDE_END, 18.5, FINALE_START),
    7: (0, 3.5, 6.2, 8.9, INTERLUDE_END, 18.5, FINALE_START),
    8: (0, 3.5, 6.2, 8.9, INTERLUDE_END, 15.8, 18.5, FINALE_START),
}


def slot_timings(count: int, duration: int = 26) -> dict:
    """Nominal screen time, excluding the independently timed interlude and hold."""
    starts = _STARTS[count]
    stops = (*starts[1:], 26)
    scale = duration / 26
    return {
        "starts": [round(start * scale, 3) for start in starts],
        "lengths": [
            round((end - start - (INTERLUDE_END - INTERLUDE_START if start < INTERLUDE_END <= end else 0)) * scale, 3)
            for start, end in zip(starts, stops, strict=True)
        ],
        "interlude": round((INTERLUDE_END - INTERLUDE_START) * scale, 3),
    }


def _frame(seconds: float, duration: int) -> int:
    return round(seconds * 24 * (duration / 26))


def beat_frames(count: int, duration: int = 26) -> list[int]:
    return [_frame(t, duration) for t in (*_STARTS[count], 26)]


# The source manuscript uses seconds with exactly two decimal places. Retiming only
# those tokens preserves look numbers, reference indices, ratios and dimensions.
_TIMESTAMP = re.compile(r"(?<![0-9.])[0-9]+[.][0-9]{2}(?=—|秒)")


def _retime(section: str, duration: int) -> str:
    if duration == 26:
        return section
    return _TIMESTAMP.sub(lambda m: f"{_frame(float(m[0]), duration) / 24:.2f}", section)


def _layout(ratio: str) -> tuple[str, str]:
    if ratio == "adaptive":
        return "自适应", "按实际画幅构图，人物从头顶到鞋面完整入镜。"
    width, height = map(int, ratio.split(":"))
    if width > height:
        return "横屏", "横向展开秀场，保留左右行进空间，跟拍沿台步横移。两侧留出刊头与衣名的位置。"
    if width < height:
        return "竖屏", "利用纵深呈现修长身形，台步朝镜头推进。"
    return "方形", "以人物为中心，四侧留白均衡，发冠与裙摆都在正方形安全区内。"


def _compose(section: str, layout: str) -> str:
    if layout == "竖屏":
        return section
    label = "横" if layout == "横屏" else layout
    section = section.replace("竖版", label + "版").replace("竖幅", label + "画幅")
    if layout == "横屏":
        section = (section.replace("左上为双耳", "左格为双耳").replace("右上为手部", "右格为手部")
                   .replace("下半幅为黑白", "中央格为黑白").replace("左上黑白", "左格黑白")
                   .replace("右上彩色", "右格彩色").replace("下格为横画幅全身", "中央格为全身"))
    return section


_CLASSIC = {ORIGINAL_STYLE, "新中式", "唐代", "宋代"}
_HAIR = {
    "高定西装": "乌发深侧分，顺滑后梳束成低马尾。肩线挺括，领内只配低口同色内搭。",
    "潮牌": "高束马尾，耳侧干净。机能剪裁强调运动感，敞开领口，衣料和配件均无字母或商标。",
    "民国复古风": "三十年代海派造型，深侧分手推波纹短发别至耳后，眉眼精致，唇色如丝绒。",
    "科幻风": "贴头后梳直发，露出耳侧与颈部。保持真人肌肤，面部无遮挡，科技面料的反光弱于玉石。",
    "复古": "蓬松侧分波浪发收在耳后，轮廓柔和。",
    "新潮": "湿发感利落后梳，眼尾用干净的上扬细线，耳侧与锁骨敞开，步伐果断。",
    "新生代": "轻盈高马尾配自然裸妆，露出双耳与锁骨，步伐轻快，回眸时自然微笑。",
    "前卫": "发丝向后收紧，形成简洁的雕塑轮廓，留出耳侧与锁骨。",
    "现代": "简洁侧分长发拢到耳后，发尾自然下垂。",
}
# Contemporary looks retain the colour-specific lighting and movement without inheriting period props.
_EDITORIAL = {
    "晴水": ("清透起步", "纯白棚，衣色清透偏绿。", "垂眸起步，抬眼时切至耳垂和锁骨，手指顺着腰线掠过。"),
    "红翡": ("朱砂回眸", "正红棚，柔哑衣料衬托鲜红玉色。", "侧身回眸，右手停在腰侧，红翡戒面通体正红。"),
    "白冰": ("月下抬眸", "浅月蓝棚，侧逆光勾出玉石边缘。", "她抬眼迎光，白冰耳坠和透明吊坠折出清亮弧边。"),
    "墨翠": ("墨韵定身", "深灰棚，窄光勾出肩线。", "落脚踏定，右手垂于身侧，镜头从漆黑戒面上摇至锁骨和眉眼。"),
    "紫罗兰": ("紫云旋身", "浅紫棚，紫罗兰吊坠主石保持自然的粉紫色。",
             "侧身转向镜头，锁骨下紫罗兰蛋面吊坠迎光，身体停稳，衣料随之落定。"),
    "天空蓝": ("迎光转身", "中性灰棚，浅青是衣名，服装为正午天蓝，阴影仍为蓝色。",
            "利落转正，天空蓝耳坠与锁骨下的天空蓝吊坠同框。"),
    "黄翡": ("杏黄侧影", "白灰过渡棚。", "侧影回转，右手轻落腰际，戒面金黄，露出的手镯内外均为蜜糖金黄色。"),
    "帝王绿": ("绿织定场", "纯黑棚，两侧冷蓝光柱只照背景。",
             "正面向镜头走来，双手在腰前自然错开，左手和右手的满绿帝王绿戒指同时可见。"),
}


_STONE_NAMES = {
    "晴水": "浅青绿色晴水", "红翡": "正红色红翡", "白冰": "无色透明白冰", "墨翠": "漆黑墨翠",
    "紫罗兰": "粉紫色紫罗兰", "天空蓝": "通体天空蓝", "黄翡": "蜜糖金黄翡", "帝王绿": "满绿帝王绿",
}


def _jewelry_action(look: Look) -> str:
    # Keep location, object and colour together, independent of the outfit or its position.
    stone = look.stone
    if look.jade == "墨翠":
        return (
            "正面柔顶光扫过漆黑墨翠耳坠、锁骨下的漆黑墨翠吊坠和右手中指的漆黑墨翠戒指。"
            "右腕只戴一只漆黑墨翠手镯，一整圈纯黑素面圆条，无金属链节、无镶嵌主石。袖口可遮住手镯。"
            "本组只拍反射光，玉石背后遮光。四类墨翠迎光仍呈中性纯黑，只有表面一线冷白反光，全程不透绿、不泛绿。"
        )
    return (
        f"顶光扫过{stone}耳坠与{stone}吊坠，和{stone}戒指。"
        f"锁骨下的{stone}吊坠与左右两枚{stone}耳坠同框。{look.rings()}"
        f"右腕戴一只{stone}手镯，袖口自然垂落，手镯可以被遮住。露出的每一段镯身与戒面同色，均呈{look.color}。"
    )


def _inset_hand(look: Look) -> str:
    stone = look.stone
    rings = "左手和右手的两枚满绿帝王绿戒指" if look.jade == "帝王绿" else f"右手中指的{stone}戒指"
    return (
        f"右上格｜右腕只戴一只{stone}手镯，整料素面圆条，整圈镯身从内缘到外弧均呈{look.color}。"
        f"{rings}与这只{stone}手镯取自同一块玉料，戒面与镯身同框时颜色一致。"
    )


def _scene(look: Look, index: int, start: float, end: float, *, quick: bool, design: Design,
           written: dict | None = None) -> str:
    closing = end == 26
    classic = design.main in _CLASSIC and not written
    if written:
        scene = look.scene if look.hex else f"{look.costume}造型"
        styling = written["hair"]
        direction = written["camera"]
        design = Design(design.label, written["outfit"], design.main)
    elif classic or look.hex:
        scene, styling, direction = look.scene, look.styling, look.direction
    else:
        scene, backdrop, direction = _EDITORIAL[look.jade]
        styling = backdrop + _HAIR.get(design.main, "妆发匹配服装风格，双耳与锁骨露出。")
    parts = [
        f"{start:.2f}—{end:.2f}秒｜LOOK {index:02d}｜{look.costume} × {look.jade}｜{scene}",
        f"首帧即为完整的{look.jade}造型。本组直到末帧，四类玉石本体只呈{look.color}。",
        look.jewelry,
        f"服装主色｜{look.costume}的外层、内搭、衣袖和下装统一为{look.garment_color}。"
        "仅允许同色明暗变化，领缘低于吊坠两指。",
        f"服装设计｜{design.label}。{design.brief}",
        styling,
    ]
    if design.main == ORIGINAL_STYLE:
        parts[3] = f"服装主色｜{look.costume}取{look.garment_color}。领缘低于吊坠两指。"
    parts.append(_jewelry_action(look))
    if look.jade == "天空蓝":
        parts.append(
            "衣料保持明亮天蓝，玉石只比衣料浅一档，饱和度适中。天空蓝吊坠贴在锁骨下的裸肤上，"
            "整颗主石从中心到边缘都有清晰的天蓝底色。左右两枚天空蓝耳坠、天空蓝戒指与整圈天空蓝手镯取自同一块蓝料。"
            "高光只占弧顶一线，迎光和远景仍能一眼看出蓝色，不泛白、不偏紫、不偏绿。"
        )
    if look.jade == "帝王绿":
        parts.append(
            "满绿要求｜左右耳坠的两颗主石、锁骨吊坠整颗主石、左手戒指和右手戒指的两颗戒面，"
            "每一颗从中心到边缘均匀铺满浓正鲜亮的帝王绿。右腕满绿帝王绿手镯整圈内外弧通体满绿。"
            "白色钻光仅在镶边，玉石不留白底、不飘绿、不飘花。拉远至全身时，锁骨吊坠仍是饱满清晰的浓绿。"
        )
    if classic and look.jade not in ("晴水", "白冰", "墨翠"):
        parts.append("妆发雍容华贵，簪饰贴合单髻，耳垂与下颌之间留空。" if look.jade != "帝王绿"
                     else "凤冠霞帔雍容华贵，顶光只落在金凤冠、帝王绿和金绣上。")
    if quick:
        if written:
            parts.append(direction)
        parts.append("一个完整的半身秀场姿态，面向镜头，锁骨与耳侧清晰。组内不切景别。")
        if classic and look.jade == "墨翠":
            parts.append("右手反握剑柄，倒提长剑，剑尖低悬在裙摆外侧。")
        if closing:
            parts.append("25.00—26.00秒保持本套定格。")
        return "\n".join(parts)
    if index == 1:
        parts.append(
            "0.00—1.80秒｜竖版动态杂志封面。正面全身，人物占画高约八成，镜头与腰线齐平。"
            "垂眸起步，衣料随步伐舒展。1.80秒切彩色近景，从眉眼拍到领口，再回到台步。"
        )
    if not classic:
        parts.append(direction)
    elif look.jade == "黄翡":
        parts.append(look.direction)
    elif look.jade == "帝王绿" and start == FINALE_START:
        parts.append("21.20—22.70秒" + look.direction.replace("切到腰侧", "22.70—23.80秒切到腰侧")
                     .split("拉开全身")[0])
    elif look.jade == "晴水" and index == 1:
        parts.append(look.direction.split("她抬眼，")[-1].replace("晴水耳坠", "她抬眼，晴水耳坠"))
    else:
        parts.append(look.direction)
    if end - start > 5 and not closing:
        parts.append("余下台步用连续跟拍，交替全身与肩颈特写，视线随镜头转正，保持这套妆发与四类玉色。")
    if closing:
        parts.append(
            f"23.80—26.00秒｜压轴全景。保持{look.costume}与{look.jade}全套，"
            f"锁骨下的{look.stone}吊坠与两枚{look.stone}耳坠颜色一致，硬切绝对对称的竖幅全身，"
            "从发顶至鞋面完整入画。24.42秒重击站定，衣摆余势自然落下。25.00—26.00秒保持本套定格。"
            "不淡出、不黑屏、不回放。"
        )
    return "\n".join(parts)


def runway_prompt(
    order: list[int], *, duration: int = 26, ratio: str = "9:16", resolution: str = "480p",
    styles: tuple[str, ...] = DEFAULT_STYLES, style_revision: int = 0, native_audio: bool = False,
    model_titles: bool = False, verse_seed: int = 0, silent_audio: bool = False,
    palette: tuple[Look, ...] = PALETTE, drafts: dict[str, dict] | None = None,
) -> str:
    if not 1 <= len(order) <= 8 or len(set(order)) != len(order) or any(not 1 <= i <= len(palette) for i in order):
        raise ValueError("请从八套造型中选择，不能重复。")
    looks = [palette[i - 1] for i in order]
    count = len(looks)
    layout, composition = _layout(ratio)
    ratio_label = ratio if ratio != "adaptive" else "按素材自适应"
    quick = duration < 13
    number = "一二三四五六七八"[count - 1]
    starts = (*_STARTS[count], 26)
    parts = [
        f"【一、生成参数】\n一次生成一条完整的{duration:.2f}秒{layout}视频，"
        f"{ratio_label}，{resolution}，24fps，连续{duration * 24}帧。"
        "所有时间均为同一条片内的绝对时间。正常速度走秀，局部节拍慢步，多镜头精准卡点，"
        f"{number}套独立东方高定时装与翡翠四类配饰依次登场。一次完整播放，最后一帧停在第{number}套。",
        _STYLE, _PERSON,
        "【四、摄影棚与灯光】\n大型无缝摄影棚。每组布景与人物造型同时硬切，柔光从前侧上方塑造面部和绸缎褶线，"
        "独立白色窄光掠过玉石，背景色光不染肤色和玉色。主石保持本组颜色，光泽随角度自然变化。",
        "【五、核心动态杂志设计系统】\n全身镜头像一张会走动的时装杂志封面。"
        "首镜留出顶部刊头、左上品牌角标和两侧竖排字的位置。全身和半身画面左侧留大字区，右侧留小字区。"
        "时码、LOOK编号、衣名、玉名均为分镜说明。字版、莲花和品牌由本地后期统一叠加，生成的视频保持无字。"
        "墨迹、金箔、分屏格线绕开眼睛和四类珠宝。三格画面各自裁切，不跨格、不叠脸。",
        f"【六、{duration}秒完整分镜时间轴】",
    ]
    if 4 in order:
        parts[1] = parts[1].replace("玉石透光", "墨翠只拍纯黑表面反光，其余玉石保留透光感")
    if styles == (ORIGINAL_STYLE,):
        parts[0] = parts[0].replace("东方高定时装", "东方高定汉服")
        parts[1] = (parts[1]
                    .replace("服装按每组的主风格确定廓形与妆发，辅助风格只影响局部工艺。", "东方新中式高级时尚大片、")
                    .replace("内外层不拼撞色", "内搭、腰封及刺绣按各套原稿")
                    .replace("每组只用文字设计一套新款。根据本组风格自由设计裁片、面料层次、纹样细节和收边。",
                             "严格遵照每套指定的汉服廓形、材质和纹样。"))
    custom = [name for name in styles if name not in _FASHION and name != ORIGINAL_STYLE]
    if custom:
        parts[1] += (
            "\n全片服装补充关键词「" + "、".join(custom) + "」。同一部位的设计以关键词优先。"
            "仅提取款式、面料、工艺和气质，"
            "保留本组衣色、四类玉色、人物、时长和动作要求。"
        )
    if set(styles) <= _CLASSIC:
        parts[1] += f"\n主题为{NAME}。"
    if ratio != "9:16":
        parts[4] += composition
    if quick:
        parts[0] = parts[0].replace("正常速度走秀，局部节拍慢步，多镜头精准卡点", "每套保留一个姿态，卡点硬切")
        parts[4] = parts[4].split("墨迹、")[0] + "仅中场三格，其余使用单幅画面。"
    if model_titles:
        typography = selected_typography(verse_seed, order)
        labels = issue_labels(verse_seed)
        parts[4] = (
            "【五、原生动态杂志字版】\n每套首个全身或半身镜头像一页竖版高定时装杂志。先为大标题留出头顶与两肩外的空白。"
            "开场顶部居中黑色粗宋体「东方霓裳」，左右直角引号，朱红方印、细灰四角框。"
            f"左缘竖排「{COVER_VERSE}」，底边疏排 BEYOND ORDINARY。"
            "左上金莲花配小字「拾花集珠宝」，无框无底。\n"
            "每页只印本套指定文字。玉名最大，两字分列时左一右一，单字宽约画面短边四分之一。"
            "衣名约为玉名三分之一大，单独成列，绝不接在玉名下面。竖诗如毛笔题款，字间留半字空白，字号以短边1080为基准。"
            "LOOK 用 Didot 大写衬线，字母高度至少为短边的百分之五，编号更大，二者留空，独占一处留白。"
            "印刷实色，浅底用深墨，深底用象牙白。禁用渐变烫金、浮雕、投影、描边和半透明小字。"
            "字版避开脸、衣袖和珠宝，每套入点整页硬切，字形静止。切近景时整页撤字，三格仅中央圆印，压轴定格只留品牌角标。"
            "不印分镜序号、时间、乘号或排版说明。"
            + (composition if ratio != "9:16" else "")
        )
    for index, look in enumerate(looks):
        start, end = starts[index:index + 2]
        middle = end == INTERLUDE_END or count == 1
        design = dress_design(order[index], styles, style_revision)
        parts.append(_scene(look, index+1, start, INTERLUDE_START if middle else end, quick=quick, design=design,
                            written=(drafts or {}).get(str(order[index]))))
        if model_titles:
            parts[-1] += "\n" + _native_lettering(look, index, labels[index], typography[order[index]])
        if middle and quick:
            parts.append("11.60—13.10秒｜中场三格，同组的眼部、耳饰与半身独立裁切，不换装。")
            if count == 1:
                parts.append("13.10—26.00秒｜同一套造型保持到结尾，缓推至肩颈。25.00—26.00秒定格。")
        elif middle:
            parts.append(
                "11.60—13.10秒｜竖版中场三格动态分屏\n"
                f"沿用刚才的{look.costume}造型。三格均取自当前组，不换装。"
                f"左上为双耳与锁骨，{look.stone}耳坠、{look.stone}吊坠均呈{look.color}。"
                f"\n{_inset_hand(look)}\n"
                "下半幅为黑白眼部极近景，眼睛缓缓睁开。12.50秒格线收拢，12.71秒快门闪过。"
            )
            if count == 1:
                parts.append(
                    f"13.10—26.00秒｜同一套{look.costume}继续走秀，始终佩戴以下四类配饰。\n{look.jewelry}\n"
                    "全身侧影回转，金箔顺着衣摆擦过。18.50秒转至眼神和珠宝近景，21.20秒回正面半身。"
                    "23.80秒对称全身，24.42秒重击站定，25.00—26.00秒定格，不黑屏。"
                )
    parts.extend([
        "【七、连续性与物理细节】\n只在下一组LOOK的起始帧换色。上一组最后一帧保留原套，"
        "下一组第一帧衣料、发型、背景、双耳耳饰、锁骨吊坠、各手戒指和右腕手镯同时整套切换。"
        "四类首饰从未入镜处到入镜处都按当前组设定，绝不沿用上一组。"
        "同组切景别、转身、抬手、袖口遮挡再露出时绝不换色。肩线、视线、行进方向前后衔接。"
        "道具和头饰仅限对应造型，换装时一并切换。",
        "【八、音乐与声音设计】\n本条生成静音画面，不配音、不说话、不对口型。"
        "后期原速同步 look2_音轨.wav。按上述分镜入点换装，组内强拍只改变景别或动作。"
        "5.00秒落脚，12.50秒落印，12.71秒快门，13.10秒全幅硬切，"
        "22.70秒压轴重击，24.42秒定身，保留尾音至片尾。",
        _NEGATIVE,
    ])
    if silent_audio:
        parts[-2] = "【八、音乐与声音设计】\n只拍静音画面，按分镜入点换装。无音轨，无口播，无对白，不对口型。"
    elif native_audio:
        parts[-2] = (
            "【八、音乐与声音设计】\n由本次视频模型随画面同步生成完整音频，声音与全片等长。"
            "按分镜时间配合台步、转身、衣料摆动与快门。全程无人声、无口播、无对白、无歌词。"
            "片尾自然收束。"
        )
    elif duration != 26:
        parts[-2] = (
            "【八、音乐与声音设计】\n生成静音画面，无口播。后期使用 look2_音轨.wav。"
            "按上述时间轴切换造型，组内只变动作。25.00秒定格，保持至最后一帧。"
        )
    if duration != 26:
        parts[6:] = [_retime(section, duration) for section in parts[6:]]
    return _compose("\n\n".join(parts), layout)


def scoring_prompt(source: str, duration: int) -> str:
    # Use the user's supplied music brief and the take's actual visual cue sheet.
    # Keep silent-render instructions and @ reference tags in the read-only source pane.
    brief = (
        "国风电子Trap纯音乐风格，重低音Trap鼓点、电子贝斯、竹笛与古筝，无人声无歌词。"
        "0.00—3.50秒氛围铺底与竹笛引入。3.50—11.60秒重拍与古筝对应换装。"
        "11.60—13.10秒上升音效配快门，12.50秒卡点落印。"
        "13.10—21.20秒高速踩镲对应转身、金箔擦屏与眼部黑线。"
        "21.20秒压轴重击，余韵自然散尽，25.00—26.00秒静默定格。"
    )
    if duration < 13:
        brief = brief.split("0.00—")[0]
    cues = [line for line in source.splitlines() if re.match(r"^\d+\.\d+—\d+\.\d+秒｜", line)]
    return "\n".join([f"全片{duration}秒，无口播。", _retime(brief, duration), "画面时间轴", *cues])
