"""Shared content rules for showroom drafts. Keep source cases and asset names intact."""

import re

SPEECH_SCRIPT = (
    "视频提示词中的对白、旁白、画外音及其他说话内容全部用简体字。只转换字形，保留原来的方言、措辞和语气。"
    "台湾和香港的标题、文案、画面描述和分镜提示词全文使用简体字，仅导出的中文字幕使用繁体字。"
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
BANGLE_DEMO = (
    "花花本人演示翡翠手镯时，展示腕只戴一只本镜所讲的翡翠手镯，镜前先摘掉该腕的手表和手链。"
    "以花花本人左右手为准。默认右腕戴镯，左手若戴表就自然放低在画外。明确展示左手时，先摘表再用左腕戴镯。"
    "说到显白、衬手或佩戴感时，花花已经戴好这只镯子，举起戴镯的手腕迎镜说话，脸、嘴和完整镯圈同时清楚可见。"
    "连续镜头保持同一只镯子、同一侧手腕。顾客试戴仍拍顾客的手，由花花画外音讲述。"
)

SHOWROOM_CAST = (
    "所有地区的翡翠买家和卖家都设定为华人。柜前挑货、试戴、陪选的顾客及背景看货人群都是华人，"
    "递盘、介绍、接待的销售和顾问也都是华人。人物初次出场时在画面里写清角色，如华人顾客、华人销售。"
    "当地特色通过街景、建筑和展厅环境表现，街头路人和店内交易角色分开安排。"
)

HUAHUA_INTERACTION = (
    "配角可以与花花同框、正面露脸。顾客和顾问可以自然微笑、点头、递盘或试戴，全程不说话、不跟读。"
    "同步对白只有花花开口，口型只跟随花花。画外音也由花花说，画面中所有人都不对口型。"
)

# Instructions for the storyboard writer only. Never append these to a finished video prompt.
STORYBOARD_GUIDELINES = (
    "- 花花的穿搭由任务绑定的人物参考图确定。全片设定和逐镜画面都不写服装名称、款式、颜色或材质，也不编排依赖特定衣物的动作。\n"
    "- 门头只拍室外，展厅只拍室内。两处都出现时，分别编号、分镜拍摄。每镜只引用本镜的场景图，切镜指令写在新镜开头。\n"
    f"- {SHOWROOM_CAST}\n"
    f"- 全片只有花花说话。{HUAHUA_INTERACTION}\n"
    "- 口播明确介绍某件为高冰时，同步拍该件近景。用柔和侧光和正常曝光交代厚处的透光层次，"
    "手镯让内外弧和镯身厚处同时清晰，轻转后仍能看清底子。表面亮斑、绿色浓淡都不能代替通透感。"
    "不靠过曝、磨皮、光晕或自发光夸大种水，不凭模板或图库标题给实物定级。\n"
    "- 口播提到一物一证时照读原话，画面只拍鉴定师检查同一件翡翠或展示实物细节。"
    "生成镜头不拍证书正面，不生成证书照片、编号、印章或鉴定结论。证面仅限后期插入已核对的同件实拍素材。\n"
    "- 领画册是口播内容。需要画册时，从侧后方拍翻页，内页只有满版翡翠照片，合上时只露纯色无字封底。"
    "画册、礼盒和手提袋不生成品牌字、标题、英文或小字。门头和展厅已有的招牌按绑定的场景图保留。"
)

# Old saved templates and reference notes may still ask for a document close-up.
# Use this only on visual suggestions, never on dialogue or saved job text.
CERTIFICATE_REF = re.compile(r"[证證][书書]|(?<!保)[证證]面|[鉴鑑鑒]定[卡书書]|[检檢][测測][报報]告|[凭憑][证證]|一物一[证證]")
PRODUCT_INSPECTION = "近拍同一件翡翠的正反面，清楚交代器型、底色和色带分布"
_CATALOGUE = re.compile(r"[画畫图圖][册冊]|[册冊]子")
_PRINTED_COVER = re.compile(r"封面|品牌字|[书書]名|印[着著有]|拾花集|[题題]字")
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
    # Old scene presets may still contain the former camera restriction.
    direction = direction.replace("顾问下半张脸始终在画外", "顾问微笑示意，不说话")
    direction = direction.replace("配角嘴部在画外", "配角自然互动，不说话")

    def replace_cue(match: re.Match[str]) -> str:
        timing, cue = match.groups()
        if CERTIFICATE_REF.search(cue):
            action = PRODUCT_INSPECTION
        elif _CATALOGUE.search(cue) and _PRINTED_COVER.search(cue):
            action = "侧后方拍花花翻过一页画册，只露无字的满版翡翠照片"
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
    if _FORBIDDEN.search(_SPACING.sub("", text)):
        return "出现禁用词，请改写。" + SHOWROOM_WORDING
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


def check_capacity(text, seconds):
    # The last second is reserved for the silent closing frame.
    if sum(ch.isalnum() for ch in text) > (seconds - 1) * 6:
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
    f"建议 24 到 36 个发声字，至少 {MIN_OPENING_CHARS} 字。一口气说完，不在前三秒断句。"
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
