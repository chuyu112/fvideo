"""Shared content rules for showroom drafts. Keep source cases and asset names intact."""

from __future__ import annotations

import re

if __package__:
    from .pacing import spoken_limit
else:
    # Jade Lab loads this file via runpy on macOS Python 3.9, outside the Studio package.
    from pathlib import Path
    from runpy import run_path

    spoken_limit = run_path(str(Path(__file__).with_name("pacing.py")))["spoken_limit"]

SPEECH_SCRIPT = (
    "台湾用自然国语，香港用地道粤语。仅这两地的口播文案、对白、旁白和画外音直接用繁体中文写，其他市场用简体中文。"
    "标题、画面描述、镜头指示、声音指示和其他说明用简体中文。已有口播定稿和手动修改的台词逐字引用，保留原字形、措辞和语气。"
)
_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
_SPEECH_CUE = re.compile(
    r"(?:花花|富婆)?(?:同步[对對]白|[画畫]外音|旁白|口播|[台臺][词詞]|[对對]白|[声聲]音|配音|[声聲][线線])"
    r"|(?:花花|富婆|主播|主[讲講]人|[说說讲講](?:到|完)?)[ \t]*[：:「『“\"]"
    r"|^\s*\d+(?:\.\d+)?\s*(?:秒|s)?\s*[-–—至~～]\s*\d+(?:\.\d+)?\s*(?:秒|s)\s*[｜|:：]?\s*(?=[「『“\"])"
    r"|(?:[粤粵][语語]|[广廣][东東][话話]|普通[话話]|[国國][语語])"
)
_SPOKEN_CUE_WORDS = re.compile(r"「([^」\n]+)」(?=落在|[对對][应應]口型|[这這]句[台臺][词詞])")
_VOICE_SCRIPT = re.compile(
    r"繁体(?=(?:中文|字)?(?:书写|写|记录|口播|台词|对白|旁白|画外音|配音|发声))"
    r"|(?<=台词用)繁体|(?<=对白用)繁体|(?<=旁白用)繁体|(?<=画外音用)繁体"
)


def simplified_speech(text: str) -> str:
    """Convert Han text only. Keep Cantonese wording, quote marks, punctuation and asset tags."""
    from zhconv import convert

    return _HAN.sub(lambda match: convert(match[0], "zh-hans"), text)


def simplify_prompt_speech(prompt: str) -> str:
    """Handle modern voice lines and legacy inline speech without rewriting signs or the source copy."""
    result = []
    for line in prompt.splitlines(keepends=True):
        line = _SPOKEN_CUE_WORDS.sub(lambda m: simplified_speech(m[0]), line)
        cue = _SPEECH_CUE.search(line)
        if cue:
            start = cue.start()
            if prefix := re.search(r"繁[體体](?:中文|字)?$", line[:start]):
                start = prefix.start()
            speech = simplified_speech(line[start:])
            # A recorded sentence can itself mention a writing system. Only adjust instructions.
            instruction, quote, rest = re.split(r'([「『“"])', speech, maxsplit=1) if re.search(
                r'[「『“"]', speech
            ) else (speech, "", "")
            instruction = re.sub(r"繁体(?=粤语|广东话)", "", instruction)
            instruction = _VOICE_SCRIPT.sub("简体", instruction)
            speech = instruction + quote + rest
            line = line[:start] + speech
        result.append(line)
    return "".join(result)


BANGLE_COPY_GUIDE = (
    "比较两只手镯时，先说试戴后能看出的差别，动作留给画面。"
    "只有同一只镯子换个角度能看见具体色带变化时，才口头解释这个变化。"
)
BANGLE_FORM = (
    "每只手镯都是一整块翡翠磨成的独立素面闭环，通体纯玉无金属、无钻圈、无戒托或蛋面附着，"
    "内圈和外圈各自连续一周，镯身圆润，条宽均匀。"
)
BANGLE_SEPARATION = (
    "手镯与蛋面戒指、吊坠、耳饰等镶嵌件始终独立分开陈列，绝不紧贴、重叠或融合。"
    "微距或检视托盘特写一次只拍单一品类（手镯只拍纯玉手镯，蛋面戒指只拍蛋面戒指）；"
    "不同品类绝不放进同一微距托盘贴放，避免戒托、钻圈或蛋面嵌入手镯镯身。"
)
BANGLE_TRAY = (
    "整盘手镯占据画面主体，镜头从托盘正上方俯拍，四周留出窄边，最外排的镯圈也完整入画。"
    "每只镯子的中心都能看到盘底，相邻镯子之间露出一线绒面，内外轮廓清晰可辨。"
    "托盘和手镯静止，镜头保持高度和焦距，沿盘面缓慢平移一小段。"
    "从第一帧到最后一帧，每只镯子的形状、位置、色带和彼此间距保持不变。"
)
BANGLE_WRISTS = (
    "左右以佩戴者本人为准。每人最多一只纯玉手镯，戴镯的手腕只戴手镯。"
    "花花和配角都不能把手表和手镯戴在同一只手腕上，即使两者有间隔也不行。"
    "表带、表盘、表扣与镯身始终独立，绝不连接或融合。街景中手臂自然放松。"
)
_LEFT_BANGLE = "花花右腕保留手表，左腕只戴一只完整的纯玉手镯。"
_RIGHT_BANGLE = "花花已在镜外摘下右腕的手表，右腕只戴一只完整的纯玉手镯，左腕光腕。手表不再入镜。"
_BANGLE_ACTION = (
    "连续镜头保持同一只手镯、同一侧手腕。"
    "人物图只参考长相和穿搭，手势按分镜。花花展示时只抬戴镯的一侧，手腕停在同侧锁骨下方，"
    "手指自然舒展，脸和下巴完整露出。另一臂自然垂落，另一手和腕表始终在画外。"
    "腕部微距只拍戴镯的一腕，收尾双臂分开放松。"
    "顾客试戴由花花画外音讲述。"
)
_BANGLE_SIDE = re.compile(
    r"(?:[镯鐲]|我|花花)[^表錶]{0,12}(?:戴|套|换|換)(?:在|到|上)?([左右])(?:手|腕)"
    r"|([左右])(?:手腕?|腕)(?:上|已[经經]?|只|正|[试試]){0,3}(?:佩?戴|套|[换換][上成]?)[^表錶]{0,12}[镯鐲]"
)
_REPLACE_WATCH = re.compile(
    r"(?:摘|取|拿)[下掉走去]?(?:右手腕?|右腕)?的?(?:手|腕)?[表錶]"
    r"|[表錶](?:摘|取|拿)[下掉走去了]"
)


def bangle_wrist(*sources: str) -> str:
    """A stated wearing side takes precedence over an incidental watch or hand gesture."""
    for text in sources:
        removed = False
        for clause in re.split(r"[，,。；;！？!?\n]", text):
            if re.search(r"[顾顧]客|客人|女客|她的?[左右]|[给給]她", clause):
                continue
            if side := _BANGLE_SIDE.search(clause):
                return side[1] or side[2]
            removed |= bool(_REPLACE_WATCH.search(clause))
        if removed:
            return "右"
    return "左"


def bangle_demo_for(hand: str) -> str:
    """Send a single consistent layout to the video model."""
    return BANGLE_WRISTS + (_RIGHT_BANGLE if hand == "右" else _LEFT_BANGLE) + _BANGLE_ACTION


BANGLE_DEMO = bangle_demo_for("左")
WATCH_GESTURE = re.compile(
    r"(?:低[头頭])?(?:[抬举舉]起?|伸出)(?:戴[着著]?(?:手|腕)?[表錶]的)?[左右]?(?:手腕?|腕)"
    r"(?:低[头頭])?(?:看了看|查看|看|瞄)(?:一眼)?(?:手[表錶]|腕[表錶]|[表錶](?![情面現现])|[时時][间間])"
    r"|低[头頭](?:看了看|查看|看|瞄)(?:一眼)?(?:手|腕)?[表錶](?![情面現现])"
)
CATALOG_SPREAD = (
    "翡翠摄影图册已摊平，俯拍停稳。左页一张完整翡翠实物照，右页也一张完整翡翠实物照。"
    "每张照片独占一页，整件翡翠轮廓清晰，彩照铺满到四边。两页都无文字、无留白、无乱码。"
)

SHOWROOM_CAST = (
    "所有地区的翡翠买家和卖家都设定为华人。柜前挑货、试戴、陪选的顾客及背景看货人群都是华人，"
    "递盘、介绍、接待的销售和顾问也都是华人。人物初次出场时在画面里写清角色，如华人顾客、华人销售。"
    "当地特色通过街景、建筑和展厅环境表现，街头路人和店内交易角色分开安排。"
)

HUAHUA_INTERACTION = (
    "配角可以与花花同框、正面露脸。顾客和顾问可以自然微笑、点头、递盘或试戴，全程不说话、不跟读。"
    "花花和顾问同框讲解时，镜头对焦花花正脸，花花看向镜头同步说话。顾问在侧边闭唇递盘。"
    "同步对白只有花花开口，口型只跟随花花。画外音也由花花说，画面中所有人都不对口型。"
)

# Instructions for the storyboard writer only. Never append these to a finished video prompt.
STORYBOARD_GUIDELINES = (
    "- 花花的穿搭由任务绑定的人物参考图确定。全片设定和逐镜画面都不写服装名称、款式、颜色或材质，也不编排依赖特定衣物的动作。\n"
    "- 门头只拍室外，展厅只拍室内。两处都出现时，分别编号、分镜拍摄。每镜只引用本镜的场景图，切镜指令写在新镜开头。\n"
    f"- {SHOWROOM_CAST}\n"
    f"- 全片只有花花说话。{HUAHUA_INTERACTION}\n"
    f"- 凡画面有手镯，{BANGLE_WRISTS}默认{_LEFT_BANGLE}若指定右腕戴镯或摘表换镯，{_RIGHT_BANGLE}"
    f"全片只写选定的一种戴法，不在镜头里变换腕饰。{BANGLE_FORM}{BANGLE_SEPARATION}\n"
    f"- 近景可以拍整盘手镯，数量按实物陈列。{BANGLE_TRAY}拿起试戴另切一镜，避免断圈、粘连或扭曲。\n"
    "- 口播明确介绍某件为高冰时，同步拍该件近景。用柔和侧光和正常曝光交代厚处的透光层次，"
    "手镯让内外弧和镯身厚处同时清晰，轻转后仍能看清底子。表面亮斑、绿色浓淡都不能代替通透感。"
    "不靠过曝、磨皮、光晕或自发光夸大种水，不凭模板或图库标题给实物定级。\n"
    "- 口播提到一物一证时照读原话，画面只拍鉴定师检查同一件翡翠或展示实物细节。"
    "生成镜头不拍证书正面，不生成证书照片、编号、印章或鉴定结论。证面仅限后期插入已核对的同件实拍素材。\n"
    "- 口播说领画册时，可以继续拍实物。若拍实体画册，直接从打开的跨页开始，保持静止，不翻页，不拍封面、封底、空白页或正文页。"
    f"{CATALOG_SPREAD}"
    "画册、礼盒和手提袋不生成品牌字、标题、英文或小字。门头和展厅已有的招牌按绑定的场景图保留。"
)

# Old saved templates and reference notes may still ask for a document close-up.
# Use this only on visual suggestions, never on dialogue or saved job text.
CERTIFICATE_REF = re.compile(r"[证證][书書]|(?<!保)[证證]面|[鉴鑑鑒]定[卡书書]|[检檢][测測][报報]告|[凭憑][证證]|一物一[证證]")
PRODUCT_INSPECTION = "近拍同一件翡翠的正反面，清楚交代器型、底色和色带分布"
_CATALOGUE = re.compile(r"[画畫图圖][册冊]|[册冊]子")
_CATALOGUE_CUE = re.compile(r"封[面底]|品牌字|[书書]名|印[着著有]|拾花集|[题題]字|翻|合上|[无無]字|空白|正文|[细細][节節]|局部")
_VISUAL_CUE = re.compile(
    r"([ \t]*(?:\d+(?:\.\d+)?\s*[–—~至-]\s*\d+(?:\.\d+)?[ \t]*(?:s|秒)[ \t]*)?)([^→\n；;]+)"
)


def visual_guidance(direction: str) -> str:
    """Adapt only the affected cues in a saved visual blueprint, never the dialogue."""
    direction = re.sub(
        r"(?:本地|[当當]地)(?:素人)?(?=买家|買家|卖家|賣家|顾客|顧客|客人|销售|銷售|顾问|顧問|导购|導購)",
        "华人", direction,
    )
    direction = direction.replace("本地素人挑货", "华人顾客挑货").replace("本地素人选货", "华人顾客选货")
    direction = WATCH_GESTURE.sub("手臂自然放松", direction)
    # Old scene presets may still contain the former camera restriction.
    direction = direction.replace("顾问下半张脸始终在画外", "顾问微笑示意，不说话")
    direction = direction.replace("配角嘴部在画外", "配角自然互动，不说话")

    def replace_cue(match: re.Match[str]) -> str:
        timing, cue = match.groups()
        if CERTIFICATE_REF.search(cue):
            action = PRODUCT_INSPECTION
        elif (
            _CATALOGUE.search(cue) and _CATALOGUE_CUE.search(cue)
            and not re.search(r"[电電]子|平板|手[机機]|右页也一张完整翡翠实物照", cue)
        ):
            action = CATALOG_SPREAD
        else:
            return match[0]
        return timing + action

    return _VISUAL_CUE.sub(replace_cue, direction)


STOREFRONT_SPACE = (
    "门头外景只取建筑外立面、招牌和门前通道，玻璃弱反光，门内虚化。"
    "花花若在门外出镜则空手，原有佩饰照旧。硬切到独立的展厅内景后，才出现展柜、工作台、货盘和挑货试戴。"
)

SHOWROOM_WORDING = (
    "拾花集珠宝可以在全球各地开展厅，主理人和访客都可以介绍当地展厅。具体开业时间和地址以本批资料为准。"
    "标题、口播和分镜都围绕展厅内选货、试戴或展示。不要提互联网或远程购买渠道。"
    "如需说光线，用“自然光下看底子和通透”，不指定站位。"
)
_FORBIDDEN = re.compile(
    r"(?<!锁骨)(?<!鎖骨)[线線綫]上|[网網][络絡路上购購]"
    r"|窗[边邊邉旁畔前光棂櫺]|[靠临臨近挨][着著]?窗|窗[户戶][边邊]|落地窗"
    r"|(?:微信|私[信訊]|[远遠]程|[线線]上|[网網]店)(?:[里裡上]|直接|就能|即可|也能|可以){0,3}"
    r"(?:下[单單]|[购購][买買]|[订訂][货貨]|付款|[买買]到)"
)
_SPACING = re.compile(r"[\s\u200b-\u200d\ufeff]+")


def wording_issue(text):
    if m := _FORBIDDEN.search(_SPACING.sub("", text)):
        return f"出现禁用词「{m.group(0)}」，请改写。" + SHOWROOM_WORDING
    return None


def check_wording(text):
    issue = wording_issue(text)
    if issue:
        raise ValueError(issue)
    return text


def role_issue(text, role):
    """Only flag explicit speaker claims. A visitor can still report what the shop does."""
    flat = _SPACING.sub("", text)
    if role == "visitor" and re.search(
        r"我[們们](?:店|拾花集|的?展[厅廳]|家的?[翡店]|的?鑲嵌師傅|的?镶嵌师傅)|[來来]我店|我哋(?:[間间]舖|拾花集)"
        r"|我(?:就)?[是係](?:[这這][家间間][^，。！？、]{0,10})?(?:拾花集(?:珠[宝寶])?|店|展[厅廳])?"
        r"(?:的|嘅)?(?:主理人|店主|店[长長]|老[板闆])", flat
    ):
        return "访客误用店方身份，请以到店挑选者的口吻转述。"
    if role == "host" and re.search(r"我第一次[来來]逛|我也是第一次[来來]|我[剛刚]逛到", flat):
        return "主理人误用访客身份，请从店方接待与帮挑的角度讲。"
    return None


def pronunciation_issue(text: str) -> str | None:
    """Give the writer feedback before approval. Never rewrite a user's confirmed words."""
    if re.search(r"件件[缅緬]甸天然翡翠[，,、 ]*[附配]", text):
        return "产地和证书分开说，例如「这是缅甸天然翡翠。每件都附有权威鉴定证书。」"
    if re.search(r"[没沒]法比", text):
        return "比较款式时避免连读误音，请用完整短句，例如「柜台只摆了几只，很难放在一起比较」。"
    return None


def check_capacity(text, seconds):
    # The last second is reserved for the silent closing frame.
    if sum(ch.isalnum() for ch in text) > spoken_limit(seconds):
        raise ValueError(f"口播超出 {seconds} 秒容量，请精简内容或延长时长。")


_JADE_TEXTURE_FORBIDDEN = re.compile(
    r"(?<!木)(?<!大理石)(?<!石材)(?<!台面)(?<!地面)(?<!地板)(?<!绒面)(?<!布料)(?<!织物)(?<!皮质)(?<!金属)(?<!墙面)(?<!墙壁)"
    r"(?:[纹紋]理|[纹紋]路|[纹紋]裂|裂[纹紋])"
    r"|(?<!大理)石[纹紋]"
    r"|[丝絲][状狀]|[丝絲][络絡]|[脉脈][络絡]"
)


def jade_texture_issue(prompt: str) -> str | None:
    """Block jade texture/vein wording in video prompts so video models do not render cracks."""
    flat = _SPACING.sub("", str(prompt or ""))
    if m := _JADE_TEXTURE_FORBIDDEN.search(flat):
        return f"视频提示词含「{m.group(0)}」，翡翠不能写纹理/纹路/丝状/脉络（易生成纹裂），请改为水头清透、玉质纯净细腻、底子干净匀净、色韵如云雾柔和晕开。"
    return None


def draft_wording_issue(item):
    # Inspect deliverables, not old skeleton snapshots, attachment paths or usage history.
    for key in ("title", "hook", "cta_keyword", "copywriting", "english_copywriting", "video_prompt"):
        issue = wording_issue(str(item.get(key) or ""))
        if issue:
            return issue
    if issue := jade_texture_issue(str(item.get("video_prompt") or "")):
        return issue
    parts = ("guest_copy", "pivot_line", "spokesperson_copy")
    return wording_issue("".join(str(item.get(key) or "") for key in parts))


MIN_OPENING_CHARS = 20
OPENING_LINE_RULE = (
    "首句先抓住注意力。前三秒就让顾客听到与自己选翡翠有关的反差、难得的选择或具体好处。"
    "前半句先给最想听的消息，后半句把为什么值得听下去讲明白，后面用实物兑现。国家或地区自然融进这一个长句，"
    f"建议 20 到 24 个发声字，至少 {MIN_OPENING_CHARS} 字。在语意转折处自然换气，避免连续堆叠修饰词。"
    "有人物就让她的需求影响选款。用一个有因果或反差的完整长句，"
    "不把称呼、笼统痛点、找人帮忙拼成几截，不靠逗号堆字数。"
    "只写出门、赶路、佩戴小麻烦或看货动作留不住人。去掉这些铺垫，直接讲选什么、为什么。"
    "可以直接讲结果，不必每条都问问题。"
    "提到几件事就要在全文逐件兑现。展厅开业可接顾客能挑到什么，不虚构日期、活动、价格。"
)

SHOWROOM_VALUE_GUIDE = (
    "拾花集可用的品牌事实有大展厅、几万件翡翠现货、近千款可选、缅甸源头直营、价格划算。"
    "选与本条顾客需求最有关的一项讲透，让人听懂能多挑什么、同样预算能怎么选，别逐项报数。"
    "数量指整体货品，不推成某家门店或某个品类、圈口的数量。本批另有限定时以本批为准。"
)

PRIVATE_SHOW_GUIDE = (
    "私享压场借鉴第077条的思路：先挑战一个常见的珠宝选择，再揭开翡翠的独特之处。不要照抄原话、价格或促销承诺。"
    "开头让人想知道正式场合哪件珠宝更出彩，紧接着用私享展厅的现货对比、按预算帮挑或源头优势回答。"
    "让当地习惯改变选款的理由。去掉国家名还能原封不动套用，就换个更具体的场合或需求。"
    "删掉品牌和片尾后，听众仍应知道为什么值得来选。讲完只有穿戴技巧就重写。"
)

_STOP = re.compile(r"[。！？!?…；;\n\r]|(?<![0-9])\.(?![0-9])")
_GREETING = re.compile(
    r"^(?:[\u3400-\u9fff]{0,8}的?)?(?:姐[姐妹]|姊妹|姐妹|朋友|翠友|家人|各位|大家|老[板闆])"
    r"(?:[們们]|仔|呀|啊|好|早|[你妳您]好|大家好|早[安晨])*"
    r"(?:快?看[过過][来來]|先?[别別][滑划]走|注意[了啦]?)?[，,、：:！!。\s]*$"
)
_GENERIC = re.compile(
    r"^(?:各位|大家|嗨|哈[囉啰喽]|[你妳您]好|姐[姐妹](?:[你妳您]好|早安)|[\w]{1,7}的?姐[姐妹][們们]?大家好)"
    r"(?:[，,、：:！!。\s]|$)|^姐[姐妹][你妳您]好"
)
_DETAIL = re.compile(
    r"翡翠|拾花集|展[厅廳]|手[镯鐲串链鏈鍊]|玉[镯鐲]|吊[坠墜]|[项項][链鏈鍊]|戒[指面]|耳[环環饰飾釘钉]|胸[針针]|"
    r"平安扣|[观觀]音|佛公|[镯鐲]子|[预預]算|[顏颜]色|[飘飄]花|通透|圈口|底子|[显顯]白|[試试]戴|上[身手]|"
    r"[揀挑選选买買]到|[戴襯衬配]上|[省差]了|[價价]差|[开開][幕業业]|[專专][櫃柜]|[顯显]得"
)


def first_sentence(text):
    """Keep the entire connected sentence, including commas and its closing punctuation."""
    text = text.strip()
    stop = _STOP.search(text)
    return text[:stop.end()].strip() if stop else text


_PRIVATE_OCCASION = re.compile(
    r"宴|酒会|舞会|庆典|婚礼|婚庆|结婚|典礼|颁奖|红毯|筹款|慈善|年会|商会|晚会|"
    r"派对|聚会|见客户|商务|正式场合|重要场合|盛装|礼服|压场|私享|私展|gala|black.?tie", re.I
)
_PRIVATE_CHOICE = re.compile(
    r"哪[个种款件只一颗样对]|选谁|挑谁|怎么[选挑]|[选挑]什么|值不值|预算|同价|划算|不必|不一定|谁说|非得|"
    r"别[只急忙戴选]|更[衬适抢显亮有出]|抢眼|出彩|出挑|压[得住场]|辨识度|撞款|抢镜|"
    r"比.{1,8}更|反而|却|都戴|为什么|凭什么|源头|[万千][件款]|一[桌排盘柜]|最[贵小亮大]|记住|被问|不靠"
)
_PRIVATE_PROOF = re.compile(
    r"源头|直营|直供|少[了去掉].{0,5}加价|[万千][件款]|一[排盘柜].{0,6}(?:挑|选|比|试)|"
    r"一对一|专人|按.{1,8}(?:挑|选|配)|并排|摆在一起|放在一起|摆开|排开|横比|对比|比一比|"
    r"同(?:一|样的?|等)?(?:预算|价|圈口).{0,10}(?:选|挑|比|试)|现货.{0,10}(?:选|挑|比|试)|"
    r"(?:选|挑|比|试).{0,10}现货|[两三几数多][款件只颗种].{0,8}(?:选|挑|比|试)"
)
_PRIVATE_FINISH = re.compile(r"满绿|阳绿|帝王绿|高冰|冰种|玻璃种|白冰|紫罗兰|飘花|墨翠|起光")
_GENERIC_US_EVENT = re.compile(
    r"^(?:在|去)?美国(?:的|参加|赴|赶|出席|去参加)?(?:一场)?(?:高端|高级|顶级)?(?:晚宴|宴会)[上时，,。]"
)
_GENERIC_ALBUM = re.compile(
    r"留言[「『“\"]?(?:翡翠|图册|画册|加一|六六六|八八八)[」』”\"]?[，,]?"
    r"(?:我|就)?(?:发|给|传|送|领|拿)(?:你|妳|您)?(?:最新)?[画图]册[。！!，,]?$"
)


def private_show_issues(copy: str, *, market: str, duration: int | None) -> list[str]:
    """S10 only. Inspect the spoken pitch, not the title, cached hook, visual notes or slogan."""
    if duration and duration < 12:
        return []  # The shortest formats cannot fit a full pitch and invitation.
    text = simplified_speech(copy).strip()
    text = re.split(r"拾花集珠宝[，,]?拾花集里", text, maxsplit=1)[0].strip()
    pitch = re.split(r"留言|评论区|底下打", text, maxsplit=1)[0]
    opening = first_sentence(pitch)
    body = pitch[len(opening):]
    issues = []
    if not _PRIVATE_CHOICE.search(opening) and len(set(_PRIVATE_FINISH.findall(opening))) < 2:
        issues.append("S10 首句要让人想知道正式场合该选哪件翡翠。直接给选款反差或好处，去掉无关的动作。")
    if market == "us" and _GENERIC_US_EVENT.search(opening):
        issues.append("S10 美国开头只有地名和泛泛的宴会。写清当地场合带来什么选款需求，例如筹款晚宴上怎样戴得出彩。")
    elif not _PRIVATE_OCCASION.search(pitch):
        issues.append("S10 私享压场缺少具体场合。用当地正式社交或私享选款的需求解释为什么挑这件翡翠。")
    if not _PRIVATE_PROOF.search(pitch) and len(set(_PRIVATE_FINISH.findall(body))) < 2:
        issues.append("S10 还没说清为什么来拾花集挑。用实物对比、按预算帮挑或源头直营优势回答首句。")
    if _GENERIC_ALBUM.search(_SPACING.sub("", text)):
        issues.append("S10 画册要接住首句，讲明可以继续看哪些场合、预算或款式的实物。")
    return issues


TAIWAN_VOICE_RULE = (
    "台湾版称呼人物用「台灣」，可以让台灣的姐姐或哥哥直接做故事主角，不用具体城市名限定人群。"
    "讲事情发生在哪里时，可自然带出商圈、街区、夜市、建筑等真实地点，保留完整专名里的城市名。"
    "按本条故事选地方，避开近期用过的地点和句式。"
)
# Only flag a city modifying an audience label. Locations and venue names are unrestricted.
_TW_CITY_AUDIENCE = re.compile(
    r"(?:台[北中南東东]|新北|高雄|桃[园園]|新竹|基隆|苗栗|彰化|南投|[雲云]林|"
    r"嘉[义義]|屏[东東]|宜[兰蘭]|花[莲蓮]|澎湖|金[门門]|[连連]江)(?:市|[县縣])?"
    r"的?(?:一位|那位|這位|这位)?(?:姐姐|姊姊|哥哥|大哥|大姐|姐妹|姊妹|兄弟|朋友|翠友|客人|[顾顧]客)"
)


def taiwan_voice_issue(text):
    """Apply only to spoken copy. Storyboards can name the places they depict."""
    if _TW_CITY_AUDIENCE.search(_SPACING.sub("", text).replace("臺", "台")):
        return TAIWAN_VOICE_RULE
    return None


def opening_issue(text):
    opening = first_sentence(text)
    clauses = [part.strip(" 「」“”『』") for part in re.split(r"[，,：:]", opening)]
    lead = clauses[0]
    if _GREETING.fullmatch(lead) or _GENERIC.search(opening) or re.search(
        r"^(?:先?[别別][滑划]走|(?:今天|今日)我?[来來]?(?:跟|[给給]|向)大家(?:分享|介[绍紹]|聊聊))", lead
    ):
        return "首句请把人物、动作和具体看点连成一句，不单独喊人、问候或预告。"
    if sum(ch.isalnum() for ch in opening) < MIN_OPENING_CHARS:
        return f"第一句太短，请把看点和结果连起来说成至少 {MIN_OPENING_CHARS} 个发声字的完整长句。"
    if any(sum(ch.isalnum() for ch in part) < 4 for part in clauses):
        return "第一句切得太碎，请把地区、看点和结果连起来说。"
    if not _DETAIL.search(opening) or re.search(r"(?:大事|消息|秘密|事情|好事|惊喜|驚喜|一件事|告[訴诉]大家|一定要看|千[万萬][别別]错过)[了啦啊呀！!。]*$", opening):
        return "第一句缺少具体看点，请直接讲清展厅发生了什么、选款的反差或实惠。"
    return None
