#!/usr/bin/env python3
"""检索质量评测脚本：用真实 ONNX 模型在临时库上跑 golden 集合，输出 Recall@10 与 MRR。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from cubby_library import runtime  # noqa: E402
from cubby_library.auth.principal import host_principal  # noqa: E402
from cubby_library.config import load_config  # noqa: E402
from cubby_library.embedding.model_cards import missing_files, resolve_card  # noqa: E402
from cubby_library.embedding.provider import (  # noqa: E402
    image_model_name,
    missing_runtime_dependencies,
    text_model_name,
)
from cubby_library.errors import CubbyError  # noqa: E402
from cubby_library.interfaces.context import build_context  # noqa: E402
from cubby_library.storage.db import connect  # noqa: E402
from cubby_library.storage.objects import ObjectStore  # noqa: E402

DEFAULT_DESCRIPTION = (
    "画面主体清晰，构图稳定，色调统一，光线柔和，适合作为短视频与剪辑素材使用；"
    "包含你描述的主体、场景、氛围与可用段落信息，便于检索后直接判断用途。"
)

# (key, caption, tags, extra_keywords, attributes, color, shape, extra_description)
_ASSET_SPECS: list[tuple[str, str, list[str], list[str], dict[str, str], tuple[int, int, int], str, str]] = [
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

# (key, caption, category, tags, extra_keywords, attributes, extra_description)
_AUDIO_SPECS: list[tuple[str, str, str, list[str], list[str], dict[str, str], str]] = [
    (
        "bgm_sunny",
        "清晨阳光般轻快的钢琴与木吉他",
        "bgm",
        ["背景音乐", "轻快", "治愈", "纯音乐"],
        ["BGM", "钢琴", "木吉他"],
        {"用途": "背景音乐", "乐器": "钢琴木吉他", "情绪": "轻快"},
        "轻快温暖的纯音乐，钢琴与木吉他交织，适合旅行、日常记录与治愈系视频配乐。",
    ),
    (
        "bgm_city",
        "霓虹夜色里的氛围电子律动",
        "bgm",
        ["电子", "氛围", "都市", "配乐"],
        ["科技感", "城市夜景"],
        {"用途": "背景音乐", "情绪": "氛围", "速度": "中速"},
        "霓虹都市夜晚氛围的电子律动，合成器铺底，适合科技感与城市夜景画面配乐。",
    ),
    (
        "sfx_keyboard",
        "笔记本电脑快速键盘敲击声",
        "sfx",
        ["键盘", "打字", "办公", "音效"],
        ["敲键盘", "打字声"],
        {"声音来源": "键盘", "场景": "办公"},
        "笔记本电脑键盘快速敲击的音效，节奏清晰，适合办公、编程与文字工作场景。",
    ),
    (
        "sfx_wind",
        "微风中清脆的风铃声",
        "sfx",
        ["风铃", "清脆", "自然", "音效"],
        ["风铃声", "微风"],
        {"声音来源": "风铃", "场景": "户外"},
        "微风拂过屋檐风铃的清脆声响，自然环境音，适合夏日、治愈与户外场景。",
    ),
]

# (query, relevant_asset_keys)
_GOLDEN_QUERIES: list[tuple[str, list[str]]] = [
    ("小猫趴在窗边晒太阳", ["cat_window", "cat_sofa"]),
    ("治愈系的猫咪在沙发上", ["cat_sofa", "cat_window", "cat_play"]),
    ("夕阳下的海滩和晚霞", ["sea_sunset", "sea_day"]),
    ("下雨的街头和雨滴", ["rain_street", "thunder", "yellow_umbrella"]),
    ("适合做背景音乐的舒缓旋律", ["bgm_soft", "piano", "guitar"]),
    ("木吉他弹唱", ["guitar"]),
    ("雪山和云海的自然风光", ["mountain"]),
    ("蓝色科技感的抽象背景", ["tech_ai", "robot"]),
    ("红色丝绸质感背景", ["red_silk"]),
    ("黄色雨伞", ["yellow_umbrella"]),
    ("清晨森林里的阳光", ["forest"]),
    ("城市夜晚霓虹灯", ["city_night"]),
    ("咖啡杯静物俯拍", ["coffee", "glass_bottle"]),
    ("工业机器人机械臂", ["robot"]),
    ("童年欢乐奔跑", ["children"]),
    ("琥珀色玻璃瓶静物", ["glass_bottle"]),
    ("清晨阳光般治愈的钢琴纯音乐", ["bgm_sunny"]),
    ("给城市夜景配的科技感电子配乐", ["bgm_city"]),
    ("笔记本电脑键盘快速敲击声", ["sfx_keyboard"]),
    ("微风里清脆的风铃声", ["sfx_wind"]),
]

_GOLDEN_NEGATIVE_QUERIES: list[str] = [
    "城市马拉松比赛",
    "火锅店排队",
    "火星恐龙宇航员",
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
    draw.rectangle((100, 50, 220, 190), outline=(240, 230, 210), width=6)
    draw.ellipse((125, 85, 155, 115), fill=(250, 250, 250))
    draw.ellipse((165, 125, 195, 155), fill=(250, 250, 250))


def _draw_rain(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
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
    for index in range(12):
        x = 15 + (index * 47) % 300
        draw.line((x, 0, (x + 120) % width, height), fill=(100, 180, 255), width=2)
    draw.rectangle((130, 90, 190, 150), outline=(180, 230, 255), width=3)


def _draw_abstract(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
    for index in range(8):
        draw.arc((index * 30, 20 + index * 15, 340, 260), 180, 350, fill=(255, 170, 170), width=4)


def _draw_default(draw: _ShapeDrawer, width: int, height: int, color: _RGB) -> None:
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


def _render_image(spec: tuple[str, str, list[str], list[str], dict[str, str], tuple[int, int, int], str, str]) -> bytes:
    color = spec[5]
    shape = spec[6]
    image = Image.new("RGB", (320, 240), color)
    draw = ImageDraw.Draw(image)
    width, height = image.size
    _SHAPE_DRAWERS.get(shape, _draw_default)(draw, width, height, color)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _resolve_source_model(kind: str, name: str, models_from: Path) -> None:
    source = models_from / name
    try:
        card = resolve_card(name, source)
    except CubbyError as exc:
        raise FileNotFoundError(f"模型目录不可用：{source}（{exc.message}）") from exc
    if card.modality != kind:
        raise FileNotFoundError(f"模型卡声明的模态（{card.modality}）与当前配置（{kind}）不一致：{source}")
    missing = missing_files(card, source)
    if missing:
        raise FileNotFoundError(f"缺少模型目录或文件：{source}（缺失 {', '.join(missing)}）")


def _prepare_home(
    temp_root: Path,
    models_from: Path,
    *,
    text_model: str | None = None,
    image_model: str | None = None,
) -> Path:
    home = temp_root / "home"
    (home / "config").mkdir(parents=True, exist_ok=True)
    vector: dict[str, object] = {"mode": "on"}
    if text_model:
        vector["text_model"] = text_model
    if image_model:
        vector["image_model"] = image_model
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"open_browser": False}, "vector": vector}, ensure_ascii=False),
        encoding="utf-8",
    )
    config_text = load_config(home, env={})
    names = {"text": text_model_name(config_text), "image": image_model_name(config_text)}
    models_root = home / "models"
    models_root.mkdir(parents=True, exist_ok=True)
    for kind, name in names.items():
        _resolve_source_model(kind, name, models_from)
        source = models_from / name
        destination = models_root / name
        try:
            os.symlink(source, destination, target_is_directory=True)
        except OSError:
            if destination.is_symlink() or destination.is_file():
                destination.unlink()
            elif destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            shutil.copytree(source, destination)
    return home


def _insert_golden_assets(ctx: Any) -> dict[str, str]:
    store = ObjectStore(ctx.objects_root)
    principal = host_principal()
    key_to_id: dict[str, str] = {}
    for index, spec in enumerate(_ASSET_SPECS):
        key, caption, tags, extra_keywords, attributes, _color, _shape, extra_description = spec
        data = _render_image(spec)
        object_key = f"images/2026/12/{index + 1:012x}.png"
        store.write_bytes(object_key, data)
        payload: dict[str, Any] = {
            "asset_key": object_key,
            "media_type": "image",
            "category": "",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_description}",
            "tags": tags,
            "extra_keywords": extra_keywords,
            "attributes": attributes,
            "transcript": "",
            "file_hash": hashlib.sha256(data).hexdigest(),
        }
        created = ctx.services.assets.create_asset(principal, payload)
        key_to_id[key] = str(created["asset"]["asset_id"])
    for index, spec in enumerate(_AUDIO_SPECS):
        key, caption, category, tags, extra_keywords, attributes, extra_description = spec
        data = b"ID3" + bytes(range(64)) + key.encode("utf-8")
        object_key = f"audios/2026/12/{index + 1:012x}.mp3"
        store.write_bytes(object_key, data)
        payload = {
            "asset_key": object_key,
            "media_type": "audio",
            "category": category,
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_description}",
            "tags": tags,
            "extra_keywords": extra_keywords,
            "attributes": attributes,
            "transcript": "",
            "technical": {"duration": 12.5},
            "file_hash": hashlib.sha256(data).hexdigest(),
        }
        created = ctx.services.assets.create_asset(principal, payload)
        key_to_id[key] = str(created["asset"]["asset_id"])
    return key_to_id


def run_eval(
    models_from: Path,
    *,
    limit: int = 10,
    verbose: bool = True,
    text_model: str | None = None,
    image_model: str | None = None,
) -> dict[str, Any]:
    if not models_from.is_dir():
        raise FileNotFoundError(f"模型目录不存在：{models_from}")
    missing_deps = missing_runtime_dependencies()
    if missing_deps:
        raise RuntimeError(
            f"缺少向量运行时依赖：{', '.join(missing_deps)}；请执行 pip install onnxruntime tokenizers numpy"
        )
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="cubby-eval-") as directory:
        temp_root = Path(directory)
        home = _prepare_home(temp_root, models_from, text_model=text_model, image_model=image_model)
        ctx = build_context(home)
        try:
            infos = ctx.services.vectors.provider.model_infos()
            unavailable = [kind for kind, info in infos.items() if not info.available]
            if unavailable:
                raise RuntimeError("模型不可用：" + "；".join(f"{kind}: {infos[kind].reason}" for kind in unavailable))
            key_to_id = _insert_golden_assets(ctx)
            if not ctx.services.vectors.wait_idle(900.0):
                raise TimeoutError("等待向量编码超时（900 秒）")
            connection = connect(ctx.db_path)
            try:
                ready_rows = connection.execute(
                    "SELECT modality, COUNT(*) AS c FROM asset_embeddings GROUP BY modality"
                ).fetchall()
                failed_rows = connection.execute(
                    "SELECT modality, COUNT(*) AS c FROM vector_failures GROUP BY modality"
                ).fetchall()
            finally:
                connection.close()
            ready = {str(row["modality"]): int(row["c"]) for row in ready_rows}
            failed = {str(row["modality"]): int(row["c"]) for row in failed_rows}
            if failed:
                raise RuntimeError(f"存在向量编码失败记录：{failed}")
            principal = host_principal()
            per_query: list[dict[str, Any]] = []
            for query, expected_keys in _GOLDEN_QUERIES:
                result = ctx.services.search.search(principal, {"query": query, "limit": limit})
                item_ids = [str(item["asset_id"]) for item in result["items"]]
                expected_ids = {key_to_id[key] for key in expected_keys}
                hit_ids = [item_id for item_id in item_ids[:limit] if item_id in expected_ids]
                first_rank = next(
                    (position for position, item_id in enumerate(item_ids[:limit], 1) if item_id in expected_ids),
                    None,
                )
                recall = len(set(hit_ids)) / len(expected_ids)
                reciprocal = 1.0 / first_rank if first_rank is not None else 0.0
                entry = {
                    "query": query,
                    "expected": expected_keys,
                    "recall_at_10": round(recall, 4),
                    "reciprocal_rank": round(reciprocal, 4),
                    "first_rank": first_rank,
                    "top_ids": item_ids[:3],
                    "notes": result.get("notes", []),
                    "hint": result.get("hint"),
                }
                per_query.append(entry)
                if verbose:
                    rank_text = str(first_rank) if first_rank is not None else "-"
                    print(
                        f"[查询] {query} → Recall@{limit}={recall:.2f} RR={reciprocal:.2f} 首个命中名次={rank_text}",
                        flush=True,
                    )
            recall_mean = sum(item["recall_at_10"] for item in per_query) / len(per_query)
            mrr = sum(item["reciprocal_rank"] for item in per_query) / len(per_query)
            negative_hits = 0
            for query in _GOLDEN_NEGATIVE_QUERIES:
                result = ctx.services.search.search(principal, {"query": query, "limit": limit})
                mismatched = result["total"] > 0
                negative_hits += int(mismatched)
                if verbose:
                    print(
                        f"[负例] {query} → {'误召回 ' + str(result['total']) + ' 条' if mismatched else '零命中'}",
                        flush=True,
                    )
            zero_hit_accuracy = 1.0 - negative_hits / len(_GOLDEN_NEGATIVE_QUERIES)
            elapsed = time.perf_counter() - started
            return {
                "assets": len(_ASSET_SPECS) + len(_AUDIO_SPECS),
                "queries": len(per_query),
                "negative_queries": len(_GOLDEN_NEGATIVE_QUERIES),
                "limit": limit,
                "recall_at_10": round(recall_mean, 4),
                "mrr": round(mrr, 4),
                "zero_hit_accuracy": round(zero_hit_accuracy, 4),
                "elapsed_seconds": round(elapsed, 2),
                "ready_vectors": ready,
                "failed_vectors": failed,
                "models": {kind: info.to_dict() for kind, info in infos.items()},
                "per_query": per_query,
            }
        finally:
            ctx.close()


def _default_models_from() -> Path | None:
    configured = os.environ.get("CUBBY_EVAL_MODELS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    try:
        return runtime.resolve_home() / "models"
    except CubbyError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cubby 真实模型检索质量评测（Recall@10 / MRR）")
    parser.add_argument(
        "--models-from",
        default=None,
        help="包含文本/图像模型子目录的 models 目录（默认 CUBBY_EVAL_MODELS_DIR，其次当前环境数据目录下 models）",
    )
    parser.add_argument("--limit", type=int, default=10, help="每个查询取前 K 条（默认 10）")
    parser.add_argument(
        "--text-model", dest="text_model", default=None, help="覆盖文本模型名（默认 bge-small-zh-v1.5）"
    )
    parser.add_argument(
        "--image-model", dest="image_model", default=None, help="覆盖图像模型名（默认 chinese-clip-vit-b16）"
    )
    parser.add_argument("--json", action="store_true", help="只输出 JSON 结果")
    args = parser.parse_args(argv)
    if args.limit <= 0:
        print("错误：--limit 必须为正整数", file=sys.stderr)
        return 2
    raw_models = args.models_from or _default_models_from()
    if raw_models is None:
        print(
            "错误：未解析到模型目录，请设置 CUBBY_EVAL_MODELS_DIR、先执行 cubby home set <目录>，"
            "或显式传入 --models-from <目录>",
            file=sys.stderr,
        )
        return 2
    try:
        report = run_eval(
            Path(raw_models),
            limit=args.limit,
            verbose=not args.json,
            text_model=args.text_model,
            image_model=args.image_model,
        )
    except (FileNotFoundError, RuntimeError, TimeoutError) as exc:
        print(f"评测失败：{exc}", file=sys.stderr)
        print("可先执行 cubby models pull all --from <本地模型目录> 或在线拉取模型后重试。", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"评测完成：资产 {report['assets']} 条，查询 {report['queries']} 条，"
            f"Recall@{report['limit']}={report['recall_at_10']:.4f}，MRR={report['mrr']:.4f}，"
            f"负例零命中率={report['zero_hit_accuracy']:.4f}，耗时 {report['elapsed_seconds']} 秒"
        )
        print(f"向量就绪：{report['ready_vectors']}；失败：{report['failed_vectors']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
