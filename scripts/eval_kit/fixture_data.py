"""合成 fixture 素材定义：不依赖真实素材库，覆盖图片、视频、音频（bgm/sfx/voice）。"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw

DEFAULT_DESCRIPTION = (
    "画面主体清晰，构图稳定，色调统一，光线柔和，适合作为短视频与剪辑素材使用；"
    "包含你描述的主体、场景、氛围与可用段落信息，便于检索后直接判断用途。"
)

ImageSpec = tuple[str, str, list[str], list[str], dict[str, str], tuple[int, int, int], str, str]
AudioSpec = tuple[str, str, str, list[str], list[str], dict[str, str], str, float]
VideoSpec = tuple[str, str, str, list[str], list[str], dict[str, str], str, tuple[int, int, int], str, float]

IMAGE_SPECS: list[ImageSpec] = [
    (
        "cat_window",
        "窗台上的橘猫午后晒太阳",
        ["橘猫", "窗台", "午后", "暖光"],
        ["猫咪", "喵星人", "晒太阳"],
        {"主体": "猫", "场景": "窗台", "光线": "午后暖光"},
        (230, 150, 70),
        "cat",
        "一只胖橘猫趴在木质窗台上闭眼打盹，窗外阳光斜射进来，画面温暖治愈，适合做生活类视频空镜。",
    ),
    (
        "cat_sofa",
        "灰猫慵懒躺在客厅沙发",
        ["猫", "沙发", "室内", "治愈"],
        ["灰猫", "猫咪", "慵懒"],
        {"主体": "猫", "场景": "客厅", "情绪": "慵懒"},
        (120, 130, 150),
        "cat",
        "灰色短毛猫蜷缩在布艺沙发上，室内柔光，客厅背景简洁，适合治愈系日常生活片段。",
    ),
    (
        "cat_play",
        "小猫在木地板玩毛线球",
        ["小猫", "玩耍", "室内", "可爱"],
        ["幼猫", "毛线球", "宠物"],
        {"主体": "小猫", "动作": "玩耍", "地面": "木地板"},
        (200, 160, 120),
        "cat",
        "幼猫伸出爪子拨弄红色毛线球，木地板纹理清楚，画面活泼可爱，适合宠物主题短片。",
    ),
    (
        "sea_sunset",
        "海边日落晚霞与金色海浪",
        ["海边", "日落", "晚霞", "空镜"],
        ["大海", "海滩", "夕阳"],
        {"场景": "海边", "时间": "日落", "色调": "金色"},
        (240, 140, 80),
        "waves",
        "夕阳西下时海面泛起金色波光，远处云层被晚霞染红，适合片尾情绪镜头与旅行视频空镜。",
    ),
    (
        "sea_night",
        "夜晚海岸月光洒在海面",
        ["海边", "夜晚", "月光", "海岸"],
        ["大海", "夜色", "浪潮"],
        {"场景": "海岸", "时间": "夜晚", "光线": "月光"},
        (30, 50, 100),
        "waves",
        "深蓝夜色下的海岸线，月光在水面拉出银色倒影，海浪轻拍礁石，氛围安静深邃。",
    ),
    (
        "sea_day",
        "晴天白色沙滩与碧蓝海水",
        ["海滩", "晴天", "海浪", "旅行"],
        ["海边", "沙滩", "度假"],
        {"场景": "沙滩", "天气": "晴天", "色调": "碧蓝"},
        (80, 180, 220),
        "waves",
        "正午阳光下的热带海滩，白色细沙与清澈碧蓝海水交界，适合旅行度假与夏日主题素材。",
    ),
    (
        "guitar",
        "木吉他弹唱暖色灯光",
        ["吉他", "音乐", "弹唱", "室内"],
        ["民谣", "乐器", "演出"],
        {"乐器": "木吉他", "场景": "室内", "灯光": "暖色"},
        (150, 90, 50),
        "music",
        "一把原木色民谣吉他靠在暖黄灯光下，琴弦细节清晰，适合音乐现场、弹唱与文艺短片。",
    ),
    (
        "piano",
        "舞台钢琴旋律演奏",
        ["钢琴", "音乐", "旋律", "舞台"],
        ["琴键", "演奏", "乐器"],
        {"乐器": "钢琴", "场景": "舞台", "情绪": "专注"},
        (60, 60, 70),
        "music",
        "黑色三角钢琴置于舞台中央，聚光灯照亮琴键，适合音乐会、纪录片与情绪铺垫镜头。",
    ),
    (
        "bgm_soft",
        "轻柔背景音乐钢琴与弦乐",
        ["背景音乐", "轻音乐", "舒缓"],
        ["BGM", "纯音乐", "配乐"],
        {"用途": "背景音乐", "乐器": "钢琴弦乐", "情绪": "舒缓"},
        (170, 200, 190),
        "music",
        "舒缓纯音乐，钢琴与弦乐铺底，节奏平稳，适合口播、教程与生活 vlog 的柔和背景配乐。",
    ),
    (
        "rain_street",
        "下雨的湿润街道与雨滴",
        ["下雨", "街道", "雨滴", "氛围"],
        ["雨天", "小巷", "湿润"],
        {"天气": "下雨", "场景": "街道", "氛围": "湿润"},
        (90, 110, 130),
        "rain",
        "细雨落在湿润的城市街道，路灯倒影在积水里，雨滴清晰，适合雨夜氛围与转场镜头。",
    ),
    (
        "thunder",
        "雷雨乌云压城",
        ["雷雨", "乌云", "天气"],
        ["闪电", "暴雨", "阴天"],
        {"天气": "雷雨", "天空": "乌云", "情绪": "压抑"},
        (50, 55, 70),
        "rain",
        "厚重乌云笼罩天空，闪电划破云层，暴雨将至的紧张氛围，适合剧情转折与天气素材。",
    ),
    (
        "yellow_umbrella",
        "黄色雨伞雨天街头",
        ["黄色", "雨伞", "雨天", "街头"],
        ["下雨", "行人", "街头"],
        {"主体": "雨伞", "颜色": "黄色", "天气": "雨天"},
        (230, 200, 40),
        "rain",
        "一把明黄色雨伞撑在多雨街头，行人匆匆走过，画面有鲜明色彩对比，适合城市雨天题材。",
    ),
    (
        "forest",
        "清晨森林阳光穿过树叶",
        ["森林", "清晨", "阳光", "自然"],
        ["树木", "林间", "晨雾"],
        {"场景": "森林", "时间": "清晨", "光线": "阳光"},
        (60, 140, 70),
        "nature",
        "清晨薄雾中的森林，阳光从高大树冠间洒下光柱，绿色植被茂密，适合自然风光与开场空镜。",
    ),
    (
        "mountain",
        "雪山云海自然风光",
        ["雪山", "云海", "自然", "风光"],
        ["山峰", "雪景", "云层"],
        {"场景": "雪山", "天气": "晴朗", "景观": "云海"},
        (220, 230, 240),
        "nature",
        "连绵雪山在云海之上露出山脊，天空湛蓝通透，适合旅行纪录片与壮阔风景开场。",
    ),
    (
        "city_night",
        "城市夜景霓虹灯街道",
        ["城市", "夜景", "霓虹", "街道"],
        ["高楼", "灯光", "都市"],
        {"场景": "城市", "时间": "夜景", "光线": "霓虹"},
        (40, 30, 90),
        "city",
        "夜幕下的城市高楼与街道霓虹灯交织，车流光轨明显，适合都市感片头与夜晚转场。",
    ),
    (
        "coffee",
        "咖啡杯木质桌面俯拍静物",
        ["咖啡", "桌面", "静物", "俯拍"],
        ["拿铁", "木质桌面", "杯子"],
        {"主体": "咖啡杯", "机位": "俯拍", "场景": "桌面"},
        (110, 70, 40),
        "still",
        "俯拍视角下的一杯热咖啡放在木质桌面上，旁边有少量装饰，适合生活方式与下午茶主题。",
    ),
    (
        "glass_bottle",
        "琥珀色玻璃瓶暖光静物",
        ["玻璃瓶", "静物", "琥珀色"],
        ["瓶子", "暖光", "产品"],
        {"主体": "玻璃瓶", "颜色": "琥珀色", "机位": "平拍"},
        (200, 130, 40),
        "still",
        "暖光照射下的琥珀色玻璃瓶，瓶身通透有反光，背景简洁，适合产品展示与静物摄影素材。",
    ),
    (
        "tech_ai",
        "蓝色科技背景电路纹理",
        ["科技", "蓝色", "抽象", "背景"],
        ["电路", "人工智能", "未来感"],
        {"风格": "科技", "颜色": "蓝色", "用途": "背景"},
        (30, 80, 200),
        "tech",
        "深蓝色抽象科技背景，电路板纹理与发光线条交错，具有未来感，适合科技发布会与片头背景。",
    ),
    (
        "red_silk",
        "红色丝绸飘动质感背景",
        ["红色", "丝绸", "背景", "质感"],
        ["布料", "红色背景", "纹理"],
        {"主体": "丝绸", "颜色": "红色", "质感": "柔滑"},
        (200, 30, 40),
        "abstract",
        "鲜红色丝绸在风中起伏飘动，布料光泽细腻，适合节日、喜庆与高质感背景镜头。",
    ),
    (
        "green_leaf",
        "绿色植物叶片特写",
        ["绿色", "植物", "叶子", "特写"],
        ["绿叶", "微距", "自然"],
        {"主体": "叶片", "颜色": "绿色", "机位": "特写"},
        (40, 180, 60),
        "nature",
        "微距特写下的绿色植物叶片，叶脉清晰可见，背景虚化自然，适合生态与清新风格素材。",
    ),
    (
        "robot",
        "工业机器人机械臂工厂",
        ["机器人", "机械臂", "工业", "科技"],
        ["自动化", "工厂", "机械"],
        {"主体": "机械臂", "场景": "工厂", "领域": "工业"},
        (150, 160, 170),
        "tech",
        "工厂车间里的工业机械臂正在作业，金属结构分明，适合智能制造、科技与工业主题素材。",
    ),
    (
        "children",
        "儿童在公园奔跑欢笑",
        ["儿童", "公园", "户外", "欢乐"],
        ["孩子", "奔跑", "童年"],
        {"主体": "儿童", "场景": "公园", "情绪": "欢乐"},
        (240, 200, 190),
        "people",
        "几个孩子在阳光下的公园草地奔跑欢笑，画面充满活力，适合家庭、成长与欢乐主题短片。",
    ),
]

AUDIO_SPECS: list[AudioSpec] = [
    (
        "bgm_sunny",
        "清晨阳光般轻快的钢琴与木吉他",
        "bgm",
        ["背景音乐", "轻快", "治愈", "纯音乐"],
        ["BGM", "钢琴", "木吉他", "vlog配乐"],
        {"用途": "背景音乐", "乐器": "钢琴木吉他", "情绪": "轻快"},
        "轻快温暖的纯音乐，钢琴与木吉他交织，适合旅行、日常记录与治愈系视频配乐。",
        12.5,
    ),
    (
        "bgm_city",
        "霓虹夜色里的氛围电子律动",
        "bgm",
        ["电子", "氛围", "都市", "配乐"],
        ["科技感", "城市夜景", "合成器"],
        {"用途": "背景音乐", "情绪": "氛围", "速度": "中速"},
        "霓虹都市夜晚氛围的电子律动，合成器铺底，适合科技感与城市夜景画面配乐。",
        18.0,
    ),
    (
        "sfx_keyboard",
        "笔记本电脑快速键盘敲击声",
        "sfx",
        ["键盘", "打字", "办公", "音效"],
        ["敲键盘", "打字声", "笔记本电脑"],
        {"声音来源": "键盘", "场景": "办公"},
        "笔记本电脑键盘快速敲击的音效，节奏清晰，适合办公、编程与文字工作场景。",
        6.0,
    ),
    (
        "sfx_wind",
        "微风中清脆的风铃声",
        "sfx",
        ["风铃", "清脆", "自然", "音效"],
        ["风铃声", "微风", "治愈"],
        {"声音来源": "风铃", "场景": "户外"},
        "微风拂过屋檐风铃的清脆声响，自然环境音，适合夏日、治愈与户外场景。",
        5.5,
    ),
    (
        "voice_coast",
        "海岸日出纪录片旁白男声",
        "voice",
        ["旁白", "纪录片", "男声", "普通话", "自然"],
        ["海岸", "日出", "解说", "男声旁白"],
        {"用途": "纪录片旁白", "语种": "中文普通话", "音色": "沉稳男声"},
        "纪录片风格旁白片段，沉稳清晰的男声，标准普通话，语速从容，带自然画面的叙述感。",
        8.0,
    ),
]

VIDEO_SPECS: list[VideoSpec] = [
    (
        "video_city_rain",
        "雨夜霓虹街道的车流与灯影",
        "clip",
        ["城市", "夜景", "车流", "雨夜", "霓虹"],
        ["街道", "灯光倒影", "都市", "电影感"],
        {"场景": "城市", "时间": "夜晚", "光线": "雨夜霓虹"},
        "雨夜城市街道空镜，湿润路面反射蓝橙霓虹灯光，车流穿梭形成流动光轨，适合都市与旅行转场。",
        (40, 30, 90),
        "city",
        7.0,
    ),
    (
        "video_sea_sunrise",
        "金色日出洒满海岸与层叠浪花",
        "clip",
        ["日出", "海边", "空镜", "风景", "旅行"],
        ["海岸线", "金色海面", "浪花", "日出空镜"],
        {"场景": "海边", "时间": "日出", "景别": "远景"},
        "海边日出空镜，太阳从海平线升起，金色光线铺在微涌海面上，适合片头与旅行开场。",
        (240, 140, 80),
        "waves",
        7.0,
    ),
    (
        "video_forest_stream",
        "薄雾森林中缓缓流动的溪水",
        "clip",
        ["森林", "溪流", "薄雾", "自然"],
        ["青苔", "溪水", "清晨", "生态"],
        {"场景": "森林", "时间": "清晨", "氛围": "清凉安静"},
        "清晨薄雾森林里的溪流空镜，清澈水流漫过长满青苔的石头，适合自然纪录与冥想放松。",
        (60, 140, 70),
        "nature",
        7.0,
    ),
    (
        "video_oldtown_alley",
        "江南古镇清晨巷弄长镜头素材",
        "raw",
        ["原始素材", "古镇", "江南", "清晨", "长镜头"],
        ["青石板", "白墙黛瓦", "巷弄", "炊烟"],
        {"场景": "古镇", "时间": "清晨", "景别": "全景"},
        "江南古镇清晨原始长镜头素材，青石板巷弄两侧白墙黛瓦，晨光斜照，方便二次剪辑与调色。",
        (180, 160, 130),
        "city",
        7.0,
    ),
]

_ShapeDrawer = Any
_RGB = tuple[int, int, int]


def _draw_cat(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    draw.ellipse((90, 70, 230, 190), fill=(min(255, color[0] + 40), min(255, color[1] + 30), color[2]))
    draw.polygon([(110, 85), (130, 40), (150, 85)], fill=color)
    draw.polygon([(170, 85), (190, 40), (210, 85)], fill=color)
    draw.ellipse((125, 110, 135, 120), fill=(20, 20, 20))
    draw.ellipse((185, 110, 195, 120), fill=(20, 20, 20))


def _draw_waves(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    for offset in range(0, height, 30):
        draw.rectangle(
            (0, offset + 12, width, offset + 24), fill=(min(255, color[0] + 30), min(255, color[1] + 30), 255)
        )
    draw.ellipse((210, 20, 280, 90), fill=(255, 240, 180))


def _draw_music(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    del color
    draw.rectangle((100, 50, 220, 190), outline=(240, 230, 210), width=6)
    draw.ellipse((125, 85, 155, 115), fill=(250, 250, 250))
    draw.ellipse((165, 125, 195, 155), fill=(250, 250, 250))


def _draw_rain(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    del color
    for index in range(18):
        x = 25 + (index * 37) % 300
        y = 20 + (index * 53) % 200
        draw.line((x, y, x + 6, y + 18), fill=(210, 225, 240), width=2)


def _draw_nature(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    draw.polygon([(40, 200), (110, 60), (180, 200)], fill=(35, 110, 55))
    draw.polygon([(150, 200), (230, 40), (310, 200)], fill=(45, 130, 65))
    draw.rectangle((0, 200, width, height), fill=(min(255, color[0]), min(255, color[1] + 20), color[2]))


def _draw_city(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    for index in range(6):
        left = 20 + index * 50
        top = 60 + (index * 37) % 100
        draw.rectangle(
            (left, top, left + 35, 230), fill=(min(255, color[0] + 40), color[1] + 20, min(255, color[2] + 80))
        )
    draw.rectangle((0, 200, width, height), fill=(25, 25, 35))


def _draw_still(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    draw.ellipse((110, 70, 210, 180), fill=(min(255, color[0] + 50), min(255, color[1] + 40), color[2]))
    draw.rectangle((0, 180, width, height), fill=(80, 55, 35))


def _draw_tech(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    del color
    for index in range(12):
        x = 15 + (index * 47) % 300
        draw.line((x, 0, (x + 120) % width, height), fill=(100, 180, 255), width=2)
    draw.rectangle((130, 90, 190, 150), outline=(180, 230, 255), width=3)


def _draw_abstract(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    del width, height, color
    for index in range(8):
        draw.arc((index * 30, 20 + index * 15, 340, 260), 180, 350, fill=(255, 170, 170), width=4)


def _draw_default(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    del width, height
    draw.rectangle((90, 90, 230, 190), fill=(min(255, color[0] + 30), min(255, color[1] - 20), color[2]))
    draw.ellipse((120, 80, 200, 160), fill=(min(255, color[0] + 50), color[1], color[2]))


_SHAPE_DRAWERS: dict[str, _ShapeDrawer] = {
    "cat": _draw_cat,
    "waves": _draw_waves,
    "music": _draw_music,
    "rain": _draw_rain,
    "nature": _draw_nature,
    "city": _draw_city,
    "still": _draw_still,
    "tech": _draw_tech,
    "abstract": _draw_abstract,
}


def render_image_png(shape: str, color: tuple[int, int, int]) -> bytes:
    image = Image.new("RGB", (320, 240), color)
    draw = ImageDraw.Draw(image)
    width, height = image.size
    _SHAPE_DRAWERS.get(shape, _draw_default)(draw, width, height, color)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def asset_count() -> int:
    return len(IMAGE_SPECS) + len(AUDIO_SPECS) + len(VIDEO_SPECS)


def fixture_media_types() -> set[str]:
    result: set[str] = set()
    if IMAGE_SPECS:
        result.add("image")
    if AUDIO_SPECS:
        result.add("audio")
    if VIDEO_SPECS:
        result.add("video")
    return result
