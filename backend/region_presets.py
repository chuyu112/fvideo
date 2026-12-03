"""Preset region profiles and localization matrix aligned with 拾花集珠宝 2.1 SOP."""

from __future__ import annotations

from dataclasses import asdict, dataclass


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

    def to_dict(self) -> dict:
        data = asdict(self)
        data["region_markers"] = list(self.region_markers)
        return data


PRESET_REGIONS: list[RegionProfile] = [
    RegionProfile(
        id="tw",
        name="台湾",
        flag="🇹🇼",
        script_type="繁體中文",
        currency="新台幣（口播用「幾千塊 / 幾萬塊新台幣」，嚴禁阿拉伯數字）",
        tone_guide="台灣親切自然生活口語，像真正愛翡翠的台灣姊妹私下推坑分享，有情緒起伏、反問與口語連接詞（如『喔、呢、啦、真的、超誇張、居然』），絕不喊「台灣愛玉姊妹」（台灣人會聽成甜品愛玉冰，一律說「台灣愛翡翠的朋友／台灣的姊妹們／懂翡翠的姊妹」），徹底去大陸播音腔與電報式賣點堆砌。",
        local_cues="台北/新北/桃園/台中/台南/高雄生活圈，怕買處理貨、嫌百貨專櫃貴；可依本條主題挑選 1–2 個切入點（如專櫃一件這裡買好幾件、開車兩小時也要來逛、超過三百坪逛不完、自然光看水頭超美）。",
        default_selected=True,
        landmarks="台北101晴空或璀璨夜景、台灣單向林蔭騎樓步道、小黃計程車遠景（周邊招牌自然虛化無亂碼）",
        area_unit="坪（超過三百坪源頭大展廳，按需提及、不必每條硬塞）",
        cities="台北、新北、桃園、台中、台南、高雄、基隆",
        pain_points_and_angle="怕買到處理假貨、嫌百貨專櫃中間差價高；【素材池·每條只需挑 1 個核心爽點講透，嚴禁全部硬塞成說明書】：專櫃買一件這裡能挑好幾件 / 超過三百坪展廳逛兩小時逛不完 / 幾千塊新台幣就能入手天然真翡翠 / 現場自由試戴+專家免費鑑定。",
        cta_style="底下留言「六六六 / 八八八 / 加一 / 翡翠」或私訊我，免費發最新款式畫冊與報價目錄",
        region_markers=("台湾", "台灣", "台北", "臺北", "新北", "桃园", "桃園", "台中", "臺中", "台南", "臺南", "高雄", "基隆", "台币", "台幣", "宝岛", "寶島"),
        is_overseas_direct_ship=False,
    ),
    RegionProfile(
        id="sg",
        name="新加坡",
        flag="🇸🇬",
        script_type="简体中文",
        currency="新币（口播用「几百新币 / 五百新币起」，严禁阿拉伯数字）",
        tone_guide="新加坡华语自然亲切口吻，干脆利落、真诚实在，像闺蜜分享真货源，绝不夸大叫卖。",
        local_cues="乌节路/武吉知马/实龙岗/裕廊/淡滨尼/榜鹅华人圈，嫌乌节路商场铺租贵、看重效率与天然真货。",
        default_selected=True,
        landmarks="滨海湾金沙天际线、鱼尾狮晴空或夜景、乌节路繁华绿荫街景（周边店招自然虚化无乱码）",
        area_unit="平方尺（几千尺源头实体大展厅）",
        cities="新加坡、狮城、乌节路、武吉知马、实龙岗、裕廊、淡滨尼、榜鹅",
        pain_points_and_angle="新加坡店租人工贵导致乌节路专柜价格翻倍、怕买假货；【严禁硬编新加坡本地实体店】，必须讲「广东源头几千尺实体大展厅实景直连新加坡，自然光实拍所见即所得、比乌节路专柜省一半以上、带权威证书、包邮包清关送到新加坡家里」。",
        cta_style="底下留言「六六六 / 加一 / 翡翠」或直接私信（PM），免费发最新款式画册和报价目录",
        region_markers=("新加坡", "狮城", "獅城", "乌节路", "烏節路", "滨海湾", "濱海灣", "武吉知马", "实龙岗", "裕廊", "淡滨尼", "榜鹅", "新币"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="hk",
        name="香港",
        flag="🇭🇰",
        script_type="繁體中文",
        currency="港幣（口播用「幾千港幣起 / 平過金行一半」，嚴禁阿拉伯數字）",
        tone_guide="香港自然親切書面口語（普通話配音但貼近港人精煉俐落審美），注重質感、種水與性價比。",
        local_cues="港島/九龍/新界/中環/尖沙咀/銅鑼灣/沙田，商場金行舖租天價致差價翻倍，與廣東源頭一關之隔。",
        default_selected=True,
        landmarks="維多利亞港天際線、中環或尖沙咀現代街景、雙層紅的士與叮叮車遠景（招牌自然虛化無亂碼）",
        area_unit="平方呎（幾千呎源頭實體大展廳）",
        cities="香港、港島、九龍、新界、中環、尖沙咀、銅鑼灣、沙田",
        pain_points_and_angle="香港舖租天價導致金行珠寶行價高；主打「與廣東源頭一關之隔，拾花集珠寶幾千呎源頭實體大展廳直發香港極速直達，比香港珠寶行省一半以上、自然光實拍、帶權威證書」。",
        cta_style="底下留言「加一 / 六六六」或私訊我，免費發最新款式畫冊與一手報價",
        region_markers=("香港", "港岛", "港島", "九龙", "九龍", "新界", "中环", "中環", "尖沙咀", "铜锣湾", "銅鑼灣", "沙田", "维港", "維港", "港币", "港幣"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="my",
        name="马来西亚",
        flag="🇲🇾",
        script_type="简体中文",
        currency="马币/令吉（口播用「几百马币起」，严禁阿拉伯数字）",
        tone_guide="马来西亚华人亲切热情口吻，真诚接地气、重人情味与翡翠护身送礼寓意（严禁混称「玉/玉石/爱玉」，统一称「翡翠/天然翡翠」）。",
        local_cues="吉隆坡/槟城/新山/怡保/马六甲/沙巴华人圈，极爱戴翡翠与贺寿送礼，但本地高水头少且贵。",
        default_selected=False,
        landmarks="吉隆坡双峰塔（KLCC）晴空或夜景、武吉免登街景、槟城南洋骑楼步道",
        area_unit="方尺（几千方尺源头实体大展厅）",
        cities="马来西亚、大马、吉隆坡、槟城、新山、怡保、马六甲、沙巴",
        pain_points_and_angle="大马本地高冰好料稀缺且贵；【不硬编本地实体店】，主打「广东源头几千方尺实体大展厅一手直发全马，几百马币起就能挑高冰飘花手镯、光滑平安扣、观音佛公，自然光实拍、带权威证书、全马包邮包清关送上门」。",
        cta_style="底下留言「六六六 / 加一」或私信我，发最新款式画册和报价目录",
        region_markers=("马来西亚", "馬來西亞", "大马", "大馬", "吉隆坡", "槟城", "檳城", "新山", "怡保", "马六甲", "沙巴", "马币", "令吉"),
        is_overseas_direct_ship=True,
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
        area_unit="平米（三千平米源头实体大展厅）",
        cities="越南、胡志明市、西贡、河内、海防、岘港、平阳",
        pain_points_and_angle="越南当地酸洗注胶染色假货泛滥；【不硬编本地店】，直击痛点：「在越南怕买到处理假货？广东源头三千平米实体大展厅天然真翡翠，自然光实拍、件件带权威证书、不到当地商场一半价、包邮包清关送到越南家里」。",
        cta_style="底下留言「六六六 / 翡翠」，发最新款式画册和详细报价",
        region_markers=("越南", "胡志明", "西贡", "西貢", "河内", "河內", "海防", "岘港", "峴港", "平阳"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="th",
        name="泰国",
        flag="🇹🇭",
        script_type="简体中文",
        currency="泰铢（口播用「几千泰铢起 / 不到专柜一半」，严禁阿拉伯数字）",
        tone_guide="面向在泰华人的温和真诚口吻，重翡翠护身、观音笑佛吉祥寓意与源头安心品质（严禁混称「玉/玉石」，统一称「翡翠」）。",
        local_cues="曼谷/清迈/芭提雅/普吉/合艾华人圈，当地盛产彩宝但优质天然翡翠稀缺偏贵，看重佛公观音寓意。",
        default_selected=False,
        landmarks="曼谷暹罗商圈与湄南河璀璨夜景、现代都会天际线（近景招牌自然虚化）",
        area_unit="平米（三千平米源头实体大展厅）",
        cities="泰国、曼谷、清迈、芭提雅、普吉、合艾",
        pain_points_and_angle="泰国彩宝多但优质天然翡翠稀缺偏贵、极看重护身寓意；【不硬编本地店】，主打「广东源头实体大展厅直发泰国，正宗净瓶观音、大肚笑佛、冰透飘花手镯，一件批发价、带权威证书、包清关送全泰」。",
        cta_style="底下留言「六六六 / 翡翠」，免费发最新款式画册和报价目录",
        region_markers=("泰国", "泰國", "曼谷", "清迈", "清邁", "芭提雅", "普吉", "合艾", "泰铢"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="ca",
        name="加拿大",
        flag="🇨🇦",
        script_type="简体中文",
        currency="加币（口播用「几百加币起 / 不到商场三分之一价」，严禁阿拉伯数字）",
        tone_guide="北美华人轻松真诚分享口吻，温暖坦率，像跟温哥华/多伦多闺蜜分享省心直邮源头。",
        local_cues="温哥华/列治文/本拿比/多伦多/万锦/卡加利/蒙特利尔，本地好翡翠极少且翻倍贵、怕被税难退换。",
        default_selected=False,
        landmarks="温哥华雪山海景、多伦多 CN Tower 天际线、北美秋日枫叶林荫街景",
        area_unit="几千尺（源头几千尺实体大展厅）",
        cities="加拿大、温哥华、列治文、本拿比、多伦多、万锦、卡加利、蒙特利尔",
        pain_points_and_angle="加拿大本地好翡翠极少且贵、最怕买假被税；【不硬编加拿大本地独栋店】，主打「广东源头几千尺实体大展厅开通加拿大直发专线，自然光视频现挑、件件权威证书、全加拿大包邮包清关送到家门口」。",
        cta_style="底下留言「加一 / 六六六」或留城市名，发最新款式画册与报价目录",
        region_markers=("加拿大", "温哥华", "溫哥華", "列治文", "本拿比", "多伦多", "多倫多", "万锦", "萬錦", "卡加利", "蒙特利尔", "北美", "加币"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="au",
        name="澳大利亚",
        flag="🇦🇺",
        script_type="简体中文",
        currency="澳币（口播用「几百澳币起 / 比本地专柜省一半」，严禁阿拉伯数字）",
        tone_guide="澳洲华人轻松阳光口吻，随和真实、节奏明快，戳中不用等回国才能买好翡翠的痛点。",
        local_cues="悉尼/墨尔本/布里斯班/珀斯/阿德莱德/堪培拉，南半球难买到正宗高冰翡翠、等回国带太麻烦。",
        default_selected=False,
        landmarks="悉尼歌剧院与海港大桥晴空航拍、墨尔本现代林荫街景与电车远景",
        area_unit="平米（三千平米源头实体大展厅）",
        cities="澳大利亚、澳洲、悉尼、墨尔本、布里斯班、珀斯、阿德莱德、堪培拉",
        pain_points_and_angle="南半球极难买到正宗好翡翠、不用再等回国带；【不硬编澳洲本地实体店】，主打「不用等回国才能挑翡翠！广东源头实体大展厅直连澳洲，几百澳币起挑高冰飘花好料，自然光实拍带权威证书，全澳包邮包清关直达悉尼墨尔本」。",
        cta_style="底下留言「六六六 / 加一」，免费领最新款式画册和报价目录",
        region_markers=("澳大利亚", "澳大利亞", "澳洲", "悉尼", "墨尔本", "墨爾本", "布里斯班", "珀斯", "阿德莱德", "堪培拉", "澳币"),
        is_overseas_direct_ship=True,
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
        area_unit="几千尺（源头几千尺实体大展厅）",
        cities="美国、北美、纽约、洛杉矶、旧金山、湾区、西雅图、休斯顿、波士顿",
        pain_points_and_angle="美国商场少好翡翠、唐人街老店款式老且价高；【不硬编美国本地店】，主打「在美国买天然翡翠不用再飞回国！广东源头几千尺实体大展厅自然光视频选货，不到当地珠宝店三分之一价，带权威证书、全美包邮包清关直送家门」。",
        cta_style="底下留言「加一 / 六六六」或留城市，免费发最新款式画册与报价目录",
        region_markers=("美国", "美國", "北美", "纽约", "紐約", "洛杉矶", "洛杉磯", "旧金山", "舊金山", "湾区", "灣區", "西雅图", "休斯顿", "波士顿", "美金", "美元"),
        is_overseas_direct_ship=True,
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
        area_unit="几千尺（源头几千尺实体大展厅）",
        cities="英国、伦敦、曼城、伯明翰、爱丁堡、剑桥",
        pain_points_and_angle="英国几乎找不到正宗高冰翡翠、怕被税；【不硬编伦敦实体店】，主打「在英国爱翡翠的姐妹不用再等回国！广东源头实体大展厅自然光实拍现挑，不到当地专柜三分之一价，带权威证书、全英包邮包清关送到家」。",
        cta_style="底下留言「六六六 / 加一」，发最新款式画册与报价目录",
        region_markers=("英国", "英國", "伦敦", "倫敦", "曼城", "伯明翰", "爱丁堡", "剑桥", "英镑"),
        is_overseas_direct_ship=True,
    ),
    RegionProfile(
        id="global",
        name="全球华人",
        flag="🌍",
        script_type="简体中文",
        currency="不报单一外币，统一讲「不到当地专柜一半 / 三分之一、源头一手批发价」",
        tone_guide="面向全球海外华人的温润共鸣口吻，唤起东方天然翡翠文化情结，直击海外买翡翠难、怕买假怕被税痛点（严禁混称「玉/买玉/玉文化」，统一称「翡翠」）。",
        local_cues="海外各地华人生活圈，评论区引导用户「留下你的国家或城市」，天然筛出高意向地区线索。",
        default_selected=False,
        landmarks="国际大都市璀璨航拍夜景或国际航班云海窗景，干脆切入拾花集源头大展厅",
        area_unit="三千平米（源头实体大展厅）",
        cities="海外华人、全球华人、世界各地",
        pain_points_and_angle="海外各地买翡翠难、怕假货怕被税；主打「无论你在全球哪座城市，广东源头实体大展厅全球直发，自然光所见即所得，带权威证书、包邮包清关送到家门口」。",
        cta_style="底下留下你的国家或城市，免费发你最新款式画册和源头报价",
        region_markers=("海外", "全球", "华人", "華人", "国外", "國外", "世界各地"),
        is_overseas_direct_ship=True,
    ),
]


def get_region_profile(region_id_or_name: str) -> RegionProfile:
    key = region_id_or_name.strip()
    lowered = key.lower()
    for profile in PRESET_REGIONS:
        if profile.id == lowered or profile.name == key:
            return profile
    return RegionProfile(
        id=f"custom_{abs(hash(key)) % 100000}",
        name=key,
        flag="🌏",
        script_type="简体中文",
        currency="当地货币（口播不用阿拉伯数字，强调比当地专柜省一半以上）",
        tone_guide=f"面向{key}当地华人的自然亲切口播语气，像爱翡翠的姐妹真诚分享，杜绝大陆播音腔、电报式报菜名以及把翡翠混称为玉/和田玉。",
        local_cues=f"结合{key}本地华人生活圈，直击海外难买正宗天然翡翠、怕买假货痛点，强调广东源头直发包邮包清关。",
        default_selected=False,
        landmarks=f"{key}标志性都市地标天际线或林荫街景（周边店招自然虚化无乱码）",
        area_unit="三千平米（源头实体大展厅）",
        cities=key,
        pain_points_and_angle=f"【不硬编{key}本地实体店】，主打「广东源头实体大展厅直发{key}，自然光实拍现挑、带权威证书、一件批发价包邮包清关送到家」。",
        cta_style="底下留言「六六六 / 加一」，免费发最新款式画册与报价目录",
        region_markers=(key,),
        is_overseas_direct_ship=True,
    )


def list_preset_regions() -> list[dict]:
    return [r.to_dict() for r in PRESET_REGIONS]
