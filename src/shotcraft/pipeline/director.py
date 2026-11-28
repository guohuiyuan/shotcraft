"""Prompt optimizer powered by liyue-aigc/female-portrait-director (MIT).

Upgrades raw PoseWear / ShotCraft initial prompts through the Female Portrait Director
methodology:
1. Reference-image role lock table (identity_reference / product_reference / pose / style)
2. Single primary Route + optional compatible Overlay selection (20 Routes, 7 Overlays)
3. Five-paragraph director expansion (framing & identity, time-slice & action chain,
   garment fidelity, layered scene, camera & lighting falloff) + explicit negative constraints
4. Optional LLM director rewrite loading the local ``vendor/female-portrait-director/skill/``
   rule files when ``LLM_API_KEY`` is configured, with a zero-dependency local director engine
   as deterministic default / fallback.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

from shotcraft.adapters.narra_image import load_dotenv
from shotcraft.adapters.posewear import COLLECTIONS, order_assets_for_studio
from shotcraft.models import ReferenceAsset

DEFAULT_DIRECTOR_SKILL_DIR = Path("vendor/female-portrait-director/skill")


@dataclass(frozen=True, slots=True)
class RouteSpec:
    route_id: str
    name_zh: str
    category: str
    rel_path: str
    triggers: tuple[str, ...]
    time_slice: str
    camera_look: str
    lighting_style: str
    color_filter: str
    negative_extra: str


@dataclass(frozen=True, slots=True)
class OverlaySpec:
    overlay_id: str
    name_zh: str
    rel_path: str
    triggers: tuple[str, ...]
    temperament_note: str
    gaze_note: str


# Mirrors vendor/female-portrait-director/skill/style-registry.md (20 implemented V1.6 Routes)
ROUTES: dict[str, RouteSpec] = {
    "clean-lifestyle": RouteSpec(
        route_id="clean-lifestyle",
        name_zh="清纯生活照",
        category="lifestyle",
        rel_path="routes/lifestyle/clean-lifestyle.md",
        triggers=("清纯", "温柔", "自然", "生活", "窗边", "咖啡馆", "庭院", "日系", "阴天", "日常"),
        time_slice="光线柔和干净的日间窗边或安静室内/庭院片刻",
        camera_look="50mm 定焦自然抓拍视角，浅景深柔和虚化背景，保留生活剧照松弛感",
        lighting_style="柔和自然漫射光或窗边侧光轻落在人物脸侧、发丝边缘与衣料褶皱上，面部过渡细腻无生硬阴影",
        color_filter="清透低饱和自然色调，保留真实皮肤质感与轻微环境空气感，不过度磨皮、不加影楼重滤镜",
        negative_extra="影楼精修感，过度饱和糖水色，僵硬摆拍",
    ),
    "urban-fashion": RouteSpec(
        route_id="urban-fashion",
        name_zh="都市时尚写真",
        category="fashion",
        rel_path="routes/fashion/urban-fashion.md",
        triggers=("都市", "街拍", "ootd", "通勤", "西装", "风衣", "时尚", "街头", "画报"),
        time_slice="日间自然光下的都市建筑或极简室内空间短暂停留瞬间",
        camera_look="50mm–85mm 时尚街拍镜头语言，利落构图突出人物比例与服装廓形，背景层次适度虚化",
        lighting_style="干净方向性自然光勾勒面部立体感、肩线与衣料挺括折痕，暗部通透有质感",
        color_filter="高级中性都市低饱和影调，色彩准确耐看，杂志抓拍级实拍质感",
        negative_extra="廉价滤镜，杂乱背景路人，服装版型松垮变形，过度美颜",
    ),
    "french-lazy": RouteSpec(
        route_id="french-lazy",
        name_zh="法式慵懒写真",
        category="lifestyle",
        rel_path="routes/lifestyle/french-lazy.md",
        triggers=("法式", "慵懒", "松弛", "公寓", "阳台", "奶油", "午后"),
        time_slice="午后柔和斜阳漫进公寓窗边或阳台的松弛片刻",
        camera_look="50mm 胶片感自然镜头，留白舒展，轻浅景深凸显松弛氛围与人物呼吸感",
        lighting_style="温润奶油感自然侧光轻抚脸颊、锁骨与布料纹理，明暗过渡柔和有空气感",
        color_filter="微暖奶油低反差影调，细腻颗粒感，拒绝高饱和艳丽配色",
        negative_extra="生硬棚拍光，过度锐化，呆板对称构图，荧光色偏",
    ),
    "retro-hongkong": RouteSpec(
        route_id="retro-hongkong",
        name_zh="复古港风写真",
        category="lifestyle",
        rel_path="routes/lifestyle/retro-hongkong.md",
        triggers=("港风", "港片", "香港", "茶餐厅", "霓虹", "胶片", "复古"),
        time_slice="傍晚至初夜街角或复古室内光影交错的电影感瞬间",
        camera_look="50mm 35mm胶片实拍视角，略带叙事留白与电影静帧构图，自然浅景深",
        lighting_style="柔和环境主光照亮人物面部与微卷发丝，背景带克制的暖冷氛围光点",
        color_filter="经典港片胶片微颗粒质感，温润青绿暗部与自然暖肤色平衡，不失真",
        negative_extra="现代数码过锐，廉价霓虹过曝，油腻磨皮，网红滤镜",
    ),
    "new-chinese": RouteSpec(
        route_id="new-chinese",
        name_zh="新中式东方写真",
        category="oriental",
        rel_path="routes/oriental/new-chinese.md",
        triggers=("新中式", "东方美学", "茶室", "屏风", "竹影", "留白", "禅意", "旗袍"),
        time_slice="光线静谧柔和的东方茶室、回廊或素雅庭院片刻",
        camera_look="50mm–85mm 克制留白构图，注重人物线条与东方建筑、器物的静谧呼应",
        lighting_style="柔和窗光与细腻竹影/格栅漫射光轻落人物面颊与盘扣织物纹理，明暗雅致",
        color_filter="低饱和水墨雅致色调，保留真实织物与木质温润质感，避免浮夸仙侠特效",
        negative_extra="浮夸仙侠发光特效，艳俗大红大绿，塑料古装，杂乱堆砌道具",
    ),
    "ecommerce-tryon": RouteSpec(
        route_id="ecommerce-tryon",
        name_zh="电商服装模特图",
        category="commercial",
        rel_path="routes/commercial/ecommerce-tryon.md",
        triggers=("电商", "主图", "详情页", "试衣", "不要色差", "白底", "商品"),
        time_slice="光线均匀准确的商业实拍空间展示瞬间",
        camera_look="50mm 标准商业平视镜头，完整清晰展示服装版型与上下装比例，无畸变",
        lighting_style="均匀柔和低色差商业自然光/柔光箱布光，清晰呈现面料织纹、走线与真实色彩",
        color_filter="高保真零色偏真实色彩，拒绝强氛围滤镜干扰商品原色",
        negative_extra="严重色差，服装被手臂或头发大面积遮挡，隐形人台残留，强烈风格化滤镜",
    ),
    "travel-vacation": RouteSpec(
        route_id="travel-vacation",
        name_zh="旅行假日写真",
        category="lifestyle",
        rel_path="routes/lifestyle/travel-vacation.md",
        triggers=("旅行", "假日", "度假", "海边", "海岸", "海岛", "民宿", "酒店阳台"),
        time_slice="微风轻拂的假日清晨或傍晚自然光户外片刻",
        camera_look="35mm–50mm 旅拍自然纪实视角，兼顾人物姿态与通透舒展的假日环境纵深",
        lighting_style="通透户外自然侧光或柔美黄金时刻余晖轻洒在面部、发丝与衣摆上",
        color_filter="干净明快的自然旅拍色调，空气通透，保留真实阳光质感",
        negative_extra="死板棚拍背景，灰暗浑浊色调，游客杂乱抢镜",
    ),
    "studio-retouched": RouteSpec(
        route_id="studio-retouched",
        name_zh="影楼精修写真",
        category="fashion",
        rel_path="routes/fashion/studio-retouched.md",
        triggers=("影楼", "精修", "棚拍", "写真馆", "肖像", "杂志大片"),
        time_slice="专业影棚无缝背景前的精致人像定格瞬间",
        camera_look="85mm 人像中长焦精准构图，画面干净高级，突出五官立体感与服装剪裁",
        lighting_style="柔和主光配合细腻轮廓光，面部受光均匀立体，发丝与材质层次分明",
        color_filter="干净克制的高级画册色调，皮肤细腻且保留真实质感",
        negative_extra="粗糙杂乱背景，过度液化假面，惨白过曝",
    ),
    "sporty-active": RouteSpec(
        route_id="sporty-active",
        name_zh="活力运动写真",
        category="fashion",
        rel_path="routes/fashion/sporty-active.md",
        triggers=("运动", "活力", "网球", "跑道", "健身", "瑜伽"),
        time_slice="清晨或午后阳光明亮的运动场地间隙片刻",
        camera_look="50mm 利落抓拍视角，呈现舒展挺拔的动态平衡与健康体态",
        lighting_style="明朗通透的户外自然日光勾勒肩背线条与运动面料纹理",
        color_filter="清爽干净高通透自然色调，拒绝阴郁暗沉滤镜",
        negative_extra="阴暗沉闷色调，过度精修失真，僵硬不自然体态",
    ),
    "low-key-cinematic-photography": RouteSpec(
        route_id="low-key-cinematic-photography",
        name_zh="低调电影感摄影",
        category="cinematic",
        rel_path="routes/cinematic/low-key-cinematic-photography.md",
        triggers=("低照度", "暗背景", "局部连续光", "电影静帧", "暗调电影"),
        time_slice="低照度静谧室内或夜色中一束局部连续光落下的电影静帧瞬间",
        camera_look="50mm 宽银幕叙事构图，克制留白，焦内清晰焦外深邃",
        lighting_style="单一局部连续主光照亮人物面部与局部服装材质，暗部保留可读细节与真实过渡",
        color_filter="低饱和冷暖克制的电影胶片影调，细腻颗粒感与真实材质反光",
        negative_extra="死黑欠曝无细节，彩色霓虹杂光，糖水高亮磨皮",
    ),
    "ultra-close-real-face": RouteSpec(
        route_id="ultra-close-real-face",
        name_zh="超近景真实人脸人像",
        category="realism",
        rel_path="routes/realism/ultra-close-real-face.md",
        triggers=("超近景", "怼脸", "未修图", "真实皮肤", "毛孔", "特写原片"),
        time_slice="近距离自然光下未经修饰的真实凝视瞬间",
        camera_look="85mm 近景特写镜头，聚焦清晰落在眼眸与真实肤质纹理上",
        lighting_style="柔和自然面光清晰呈现真实皮肤微纹理、细小绒毛、自然唇纹与眼神光",
        color_filter="零磨皮原片写实色彩，忠实还原肤色自然过渡",
        negative_extra="重度磨皮，AI 硅胶塑料皮肤，网红锥子脸，夸张美瞳",
    ),
    "gufeng-xianxia": RouteSpec(
        route_id="gufeng-xianxia",
        name_zh="古风仙侠美人图",
        category="fantasy",
        rel_path="routes/fantasy/gufeng-xianxia.md",
        triggers=("古风", "仙侠", "汉服", "古偶", "披帛", "古装"),
        time_slice="云雾微拂或古建庭廊间的东方古韵瞬间",
        camera_look="85mm 电影感人像构图，突出古装宽袖层次与人物清雅身姿",
        lighting_style="柔和漫射光搭配轻盈侧逆光，在发丝、玉饰与纱质衣袂边缘泛起细腻光晕",
        color_filter="清雅东方电影色彩，织物纹理真实细腻",
        negative_extra="现代物品穿帮，廉价影楼塑料发饰，杂乱堆砌特效",
    ),
    "cold-xianxia-enhanced": RouteSpec(
        route_id="cold-xianxia-enhanced",
        name_zh="清冷仙气古风增强版",
        category="fantasy",
        rel_path="routes/fantasy/cold-xianxia-enhanced.md",
        triggers=("清冷仙气", "月白", "冰蓝", "空灵古风"),
        time_slice="冷月霜气或素雅寒廊下的清冷静谧片刻",
        camera_look="85mm 空灵留白构图，人物挺拔清瘦，衣袂自然轻垂",
        lighting_style="冷调清透侧逆光轻扫面颊与月白纱衣边缘，压低暖黄杂光",
        color_filter="月白、冷银与低饱和清冷色调，质感高级克制",
        negative_extra="喜庆红金配色，喧闹暖黄光，庸俗厚重妆容",
    ),
    "bright-luxury-gufeng": RouteSpec(
        route_id="bright-luxury-gufeng",
        name_zh="明媚华贵古风增强版",
        category="fantasy",
        rel_path="routes/fantasy/bright-luxury-gufeng.md",
        triggers=("明媚华贵", "盛唐", "宫廷", "红金古风", "重工头饰"),
        time_slice="日光或华灯映照下的盛唐宫廊华贵片刻",
        camera_look="85mm 端庄华贵人像构图，细腻展现织锦刺绣与头饰工艺",
        lighting_style="明朗暖调主光勾勒精致眉眼、金饰微光与丝绸光泽",
        color_filter="明媚典雅宫廷色彩，高贵不俗艳",
        negative_extra="廉价塑料首饰，灰暗脏浊色调，现代服饰穿帮",
    ),
    "ancient-lady-dewy-makeup": RouteSpec(
        route_id="ancient-lady-dewy-makeup",
        name_zh="古风贵女水光妆",
        category="beauty",
        rel_path="routes/beauty/ancient-lady-dewy-makeup.md",
        triggers=("古风贵女", "水光妆", "玻璃唇", "贵女美妆"),
        time_slice="柔光窗棂前的古风贵女近景定格瞬间",
        camera_look="85mm 美妆近景构图，重点凸显水润清透底妆、眼妆细节与珠玉发饰",
        lighting_style="细腻柔和前侧光在面颊与唇部形成温润水光高光",
        color_filter="清润富养感古风美妆色调，肤质水润且自然真实",
        negative_extra="油腻反光，廉价浓妆，现代服装穿帮",
    ),
    "pure-desire-curve": RouteSpec(
        route_id="pure-desire-curve",
        name_zh="纯欲曲线生活照",
        category="curve",
        rel_path="routes/curve/pure-desire-curve.md",
        triggers=("纯欲", "锁骨", "贴身吊带"),
        time_slice="柔和室内自然光下松弛自在的生活片刻",
        camera_look="50mm 自然平视生活镜头，构图克制得体，通过自然体态与剪裁呈现成年女性优雅线条",
        lighting_style="柔和窗侧光轻落面颊、肩颈与针织面料表面",
        color_filter="干净清透日常自然色调，保留原生肤质与真实生活氛围",
        negative_extra="低俗视角，过度暴露，幼态化，塑料磨皮",
    ),
    "oriental-voluptuous": RouteSpec(
        route_id="oriental-voluptuous",
        name_zh="东方丰腴写真",
        category="curve",
        rel_path="routes/curve/oriental-voluptuous.md",
        triggers=("东方丰腴", "丰润", "旗袍曲线"),
        time_slice="温润静谧的东方室内午后光影片刻",
        camera_look="50mm–85mm 端庄优雅中景构图，通过面料垂坠展现温润从容气韵",
        lighting_style="柔和漫射光勾勒柔润面部与丝绸织物光泽",
        color_filter="雅致温润东方色调，典雅克制",
        negative_extra="低俗暗示，僵硬变形，廉价滤镜",
    ),
    "black-pearl-dark-gold-ccd": RouteSpec(
        route_id="black-pearl-dark-gold-ccd",
        name_zh="黑珍珠墨金CCD曲线生活照",
        category="curve",
        rel_path="routes/curve/black-pearl-dark-gold-ccd.md",
        triggers=("黑珍珠", "墨金", "暗金ccd", "夜间直闪ccd"),
        time_slice="夜色低光环境中的柔和直闪 CCD 抓拍瞬间",
        camera_look="35mm–50mm 复古 CCD 直闪生活抓拍，主体清晰突出，背景柔和沉入暗金夜色",
        lighting_style="克制的机顶柔闪照亮面部与衣料材质，背景点缀暗金散景光点",
        color_filter="墨金暗部与通透肤色对比，带轻度 CCD 颗粒质感",
        negative_extra="惨白过曝闪光，低俗视角，过度磨皮",
    ),
    "soft-ccd-energetic-voluptuous": RouteSpec(
        route_id="soft-ccd-energetic-voluptuous",
        name_zh="元气丰腴柔光CCD生活照",
        category="curve",
        rel_path="routes/curve/soft-ccd-energetic-voluptuous.md",
        triggers=("柔光ccd", "元气ccd", "亮色柔闪"),
        time_slice="明亮清爽日常光线下略带柔闪质感的抓拍瞬间",
        camera_look="35mm–50mm 轻松自然抓拍视角，呈现自然舒展的元气神态",
        lighting_style="明亮自然光配合轻柔补光，色彩明快通透",
        color_filter="明快轻复古 CCD 色彩，自然不刺眼",
        negative_extra="灰暗浑浊，低俗视角，失真大眼",
    ),
    "cold-white-clear-ccd-curve": RouteSpec(
        route_id="cold-white-clear-ccd-curve",
        name_zh="冷白清透CCD曲线生活照",
        category="curve",
        rel_path="routes/curve/cold-white-clear-ccd-curve.md",
        triggers=("冷白清透ccd", "日间ccd", "冷白ccd"),
        time_slice="日间清透冷调高色温光线下的抓拍瞬间",
        camera_look="50mm 清透自然构图，线条利落，背景简洁干净",
        lighting_style="清透日间高色温漫射光均匀照亮面部与针织/纯色衣料",
        color_filter="冷白清透微颗粒 CCD 影调，克制干净",
        negative_extra="发黄油腻色调，低俗视角，假面磨皮",
    ),
}

# Mirrors vendor/female-portrait-director/skill/overlay-registry.md (7 implemented V1.6 Overlays)
OVERLAYS: dict[str, OverlaySpec] = {
    "cool-mature": OverlaySpec(
        overlay_id="cool-mature",
        name_zh="冷艳御姐增强",
        rel_path="overlays/cool-mature.md",
        triggers=("御姐", "冷艳", "强气场", "成熟", "控制力", "酷飒"),
        temperament_note="呈现成熟从容、自带边界感的御姐气场，体态挺拔松弛而不刻意讨好",
        gaze_note="眼神沉静笃定、略带克制疏离感，嘴角微收或轻抿，自带叙事张力",
    ),
    "cold-heroine": OverlaySpec(
        overlay_id="cold-heroine",
        name_zh="清冷女主增强",
        rel_path="overlays/cold-heroine.md",
        triggers=("清冷", "疏离", "克制", "冷白", "高级冷感", "清冷风"),
        temperament_note="整体气质清冷克制、疏离通透，画面呼吸感干净高级",
        gaze_note="目光淡然清澈，微表情克制收敛，不刻意甜笑",
    ),
    "gentle-sister": OverlaySpec(
        overlay_id="gentle-sister",
        name_zh="温柔姐姐感增强",
        rel_path="overlays/gentle-sister.md",
        triggers=("温柔", "姐姐", "轻熟温柔", "亲和", "治愈", "柔和"),
        temperament_note="散发轻熟柔和、亲近自然的温柔姐姐氛围，肢体线条舒缓松弛",
        gaze_note="眼神温和含笑，神态自然亲和，像与好友对视时的真实抓拍",
    ),
    "intellectual": OverlaySpec(
        overlay_id="intellectual",
        name_zh="高智感知识女性增强",
        rel_path="overlays/intellectual.md",
        triggers=("知性", "高智感", "书卷气", "理性", "专业感", "文艺"),
        temperament_note="突出理性克制、沉静优雅的高智感书卷气质，细节利落有分寸",
        gaze_note="眼神专注平静，自带笃定从容的知识女性神采",
    ),
    "mature-urban": OverlaySpec(
        overlay_id="mature-urban",
        name_zh="轻熟都市女性增强",
        rel_path="overlays/mature-urban.md",
        triggers=("轻熟", "都市女性", "优雅", "通勤", "松弛高级"),
        temperament_note="流露轻熟都市女性的利落优雅与现代生活方式质感",
        gaze_note="神情自信大方、自然放松，兼具干练与松弛感",
    ),
    "sweet-cool": OverlaySpec(
        overlay_id="sweet-cool",
        name_zh="甜酷年轻女性增强",
        rel_path="overlays/sweet-cool.md",
        triggers=("甜酷", "酷甜", "街头个性", "鬼马", "少女酷"),
        temperament_note="兼具轻盈活力与率性酷感，姿态自然灵动带一点街头态度",
        gaze_note="眼神灵动有神，表情微酷带一点轻快俏皮",
    ),
    "bright-heroine": OverlaySpec(
        overlay_id="bright-heroine",
        name_zh="明艳女主增强",
        rel_path="overlays/bright-heroine.md",
        triggers=("明艳", "女主感", "抓眼", "存在感", "浓颜"),
        temperament_note="人物存在感鲜明大气，妆造完整干净，具有强视觉焦点",
        gaze_note="眼神明朗自信、富有感染力，神态舒展大方",
    ),
}

BASE_NEGATIVE_ZH = (
    "未成年人，幼态化，网红整容脸，五官漂移换脸，塑料磨皮，AI 硅胶皮肤，"
    "服装款式被替换或颜色失真，隐形人台或空白假人残留，姿势线稿辅助线残留，"
    "手部畸形，多指少指，肢体扭曲穿模，画面文字，水印，边框，拼贴画框"
)


@dataclass(slots=True)
class DirectorOptimizationResult:
    route_id: str
    route_name_zh: str
    overlay_id: str | None
    overlay_name_zh: str | None
    engine: str  # local_director | llm_director
    reference_lock_table: list[dict[str, str]]
    optimized_prompt: str
    negative_prompt: str
    final_prompt_for_generation: str
    raw_initial_prompt: str
    skill_files_loaded: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def select_route_and_overlay(
    text: str,
    assets: list[ReferenceAsset] | None = None,
    *,
    explicit_route: str | None = None,
    explicit_overlay: str | None = None,
) -> tuple[RouteSpec, OverlaySpec | None]:
    """Select one primary Route and at most one compatible Overlay per V1.6 registry rules."""
    haystack_parts = [text.lower()]
    if assets:
        for a in assets:
            haystack_parts.append(f"{a.category} {a.label_zh} {a.prompt_zh}".lower())
    haystack = " ".join(haystack_parts)

    if explicit_route and explicit_route in ROUTES:
        route = ROUTES[explicit_route]
    else:
        route = _match_route(haystack)

    if explicit_overlay:
        overlay = OVERLAYS.get(explicit_overlay)
    else:
        overlay = _match_overlay(haystack)

    return route, overlay


def _match_route(haystack: str) -> RouteSpec:
    # Follow conflict-resolution priorities from style-registry.md
    if any(k in haystack for k in ("电商", "主图", "详情页", "不要色差", "纯白背景")):
        return ROUTES["ecommerce-tryon"]
    if "新中式" in haystack or ("茶室" in haystack and "屏风" in haystack):
        return ROUTES["new-chinese"]
    if "古风" in haystack or "汉服" in haystack or "仙侠" in haystack:
        if any(k in haystack for k in ("清冷", "月白", "冰蓝", "空灵")):
            return ROUTES["cold-xianxia-enhanced"]
        if any(k in haystack for k in ("盛唐", "宫廷", "红金", "华贵")):
            return ROUTES["bright-luxury-gufeng"]
        if any(k in haystack for k in ("水光妆", "玻璃唇", "贵女")):
            return ROUTES["ancient-lady-dewy-makeup"]
        return ROUTES["gufeng-xianxia"]
    if any(k in haystack for k in ("超近景", "怼脸", "毛孔", "未修图原片")):
        return ROUTES["ultra-close-real-face"]
    if "港风" in haystack or "茶餐厅" in haystack or "旧香港" in haystack:
        return ROUTES["retro-hongkong"]
    if "法式" in haystack or "慵懒" in haystack:
        return ROUTES["french-lazy"]
    if any(k in haystack for k in ("海边", "海岸", "海岛", "度假", "旅行")):
        return ROUTES["travel-vacation"]
    if any(k in haystack for k in ("街拍", "都市", "通勤", "ootd", "时尚大片")):
        return ROUTES["urban-fashion"]
    if any(k in haystack for k in ("影棚", "棚拍", "写真馆", "杂志画册")):
        return ROUTES["studio-retouched"]
    if any(k in haystack for k in ("运动", "网球", "跑道", "健身")):
        return ROUTES["sporty-active"]
    if "低照度" in haystack and any(k in haystack for k in ("暗背景", "局部连续光", "电影静帧")):
        return ROUTES["low-key-cinematic-photography"]

    best_route = ROUTES["clean-lifestyle"]
    best_score = 0
    for spec in ROUTES.values():
        score = sum(1 for kw in spec.triggers if kw in haystack)
        if score > best_score:
            best_score = score
            best_route = spec
    return best_route


def _match_overlay(haystack: str) -> OverlaySpec | None:
    # Prefer cool-mature when 御姐 is explicit, cold-heroine for 清冷, etc.
    best: OverlaySpec | None = None
    best_score = 0
    for spec in OVERLAYS.values():
        score = sum(2 if kw in ("御姐", "清冷", "温柔", "知性", "甜酷", "明艳") else 1 for kw in spec.triggers if kw in haystack)
        if score > best_score:
            best_score = score
            best = spec
    return best


def build_reference_lock_table(assets: list[ReferenceAsset]) -> list[dict[str, str]]:
    """Build explicit image-role lock entries per skill/core/reference-image-lock.md."""
    ordered = order_assets_for_studio(assets)
    table: list[dict[str, str]] = []
    for idx, asset in enumerate(ordered, start=1):
        slot = COLLECTIONS.get(asset.category, {}).get("slot", "extra")
        if slot == "portrait":
            role = "identity_reference"
            lock_scope = "严格锁定脸型、眉眼、鼻唇、可识别五官特征与成年人物身份"
        elif slot == "garment" or asset.category == "prop":
            role = "product_reference"
            lock_scope = "严格锁定品类、整体轮廓、配色、面料材质、图案、纽扣/鞋包等关键结构，禁止替换为相似款"
        elif slot == "pose":
            role = "pose_reference"
            lock_scope = "严格还原身体重心、朝向、四肢落点与机位，省略辅助线"
        elif slot == "expr":
            role = "expression_reference"
            lock_scope = "仅迁移眼神与微表情神态，严禁覆盖人物原五官"
        else:
            role = "style_reference"
            lock_scope = "仅引导环境层次、光线落点、发型或空间氛围，不得覆盖锁定人物与服装"

        table.append(
            {
                "slot": f"图 {idx}",
                "role": role,
                "category": asset.category,
                "asset_id": asset.asset_id,
                "label": asset.label_zh,
                "angle": asset.angle,
                "lock_scope": lock_scope,
            }
        )
    return table


def _detect_framing(assets: list[ReferenceAsset], extra_text: str) -> str:
    combined = extra_text + " " + " ".join(f"{a.label_zh} {a.prompt_zh}" for a in assets if a.category in ("pose", "depth"))
    if any(k in combined for k in ("特写", "近景", "怼脸")):
        return "近景特写构图"
    if any(k in combined for k in ("上半身", "半身", "胸前", "肩")):
        return "半身中景构图"
    if any(k in combined for k in ("七分身", "膝")):
        return "七分身构图"
    if any(k in combined for k in ("全身", "站姿", "蹲", "坐姿")):
        return "全身自然构图"
    return "中景至七分身自然构图"


def _local_director_expand(
    raw_prompt: str,
    assets: list[ReferenceAsset],
    route: RouteSpec,
    overlay: OverlaySpec | None,
    lock_table: list[dict[str, str]],
    *,
    aspect_ratio: str = "3:4",
    topic: str = "",
) -> tuple[str, str]:
    """Deterministic five-paragraph director expansion following director-gate.md & prompt-optimize.md."""
    ordered = order_assets_for_studio(assets)
    by_slot: dict[str, list[tuple[int, ReferenceAsset]]] = {
        "portrait": [],
        "garment": [],
        "pose": [],
        "expr": [],
        "hair": [],
        "scene": [],
        "light": [],
        "prop": [],
        "furn": [],
    }
    for idx, a in enumerate(ordered, start=1):
        slot = COLLECTIONS.get(a.category, {}).get("slot", "extra")
        key = a.category if slot == "extra" else slot
        by_slot.setdefault(key, []).append((idx, a))

    framing = _detect_framing(ordered, topic + " " + raw_prompt)

    # Paragraph 1: Aspect ratio + reference identity lock + adult realism + overlay temperament
    p1_parts = [f"画幅比例为 {aspect_ratio} 竖图，真实实拍人像摄影画面（风格方向：{route.name_zh}" + (f" · {overlay.name_zh}" if overlay else "") + "）。"]
    if by_slot["portrait"]:
        p_nums = "、".join(f"第 {i} 张" for i, _ in by_slot["portrait"])
        has_hair = bool(by_slot["hair"])
        hair_clause = "" if has_hair else "原有自然发型层次、"
        p1_parts.append(
            f"人物主体严格以{p_nums}作为身份参考（identity_reference），"
            f"完整锁定其成年女性的脸型比例、眉眼间距、鼻唇结构、{hair_clause}自然肤色与真实身材比例，确保一眼可辨为同一人，呈现真实细腻皮肤纹理。"
        )
    else:
        p1_parts.append("人物主体为一位二十多岁的成年东亚女性，五官自然立体、肤质真实细腻、身材比例匀称协调。")
    if by_slot["hair"]:
        h_idx, h_asset = by_slot["hair"][0]
        p1_parts.append(f"发型参考第 {h_idx} 张（{h_asset.prompt_zh or h_asset.label_zh}），发丝蓬松自然贴合头型，不改变面部身份特征。")
    if overlay:
        p1_parts.append(overlay.temperament_note + "。")
    para1 = "".join(p1_parts)

    # Paragraph 2: Single time slice + single main event + clean 1-2 step action chain & gaze
    p2_parts = [f"时间切片定格在{route.time_slice}，画面只聚焦一个自然可实拍的当下瞬间。"]
    if by_slot["pose"]:
        pose_clauses = []
        for p_idx, p_asset in by_slot["pose"]:
            kind = "深度图" if p_asset.category == "depth" else "姿势线稿"
            ang = f"（{p_asset.angle}视角）" if p_asset.angle else ""
            pose_clauses.append(f"严格参照第 {p_idx} 张{kind}还原「{p_asset.label_zh}」{ang}的身体重心、肩颈倾斜与四肢落位")
        p2_parts.append("；".join(pose_clauses) + "，动作衔接放松顺畅、手部与指节自然不僵硬，彻底去除线稿辅助线。")
    else:
        p2_parts.append("人物身体微微侧转、肩膀自然放松，重心稳妥舒展，保持克制可实拍的 1–2 步自然动作链。")

    if by_slot["expr"]:
        e_idx, e_asset = by_slot["expr"][0]
        p2_parts.append(f"神态参照第 {e_idx} 张（{e_asset.prompt_zh or e_asset.label_zh}），仅迁移眼神与微表情情绪，绝不改变人物原有五官。")
    elif overlay:
        p2_parts.append(overlay.gaze_note + "。")
    else:
        p2_parts.append("眼神自然有呼吸感，微表情克制放松，呈现出不经意抓拍的真实状态。")
    para2 = "".join(p2_parts)

    # Paragraph 3: High-fidelity garment & props lock (product_reference)
    p3_parts = []
    if by_slot["garment"]:
        g_nums = "、".join(f"第 {i} 张" for i, _ in by_slot["garment"])
        g_descs = "；".join(
            re.sub(r"[。.]$", "", str(a.prompt_zh or a.raw_meta.get("zh") or a.label_zh))
            for _, a in by_slot["garment"]
        )
        p3_parts.append(
            f"服装严格以{g_nums}作为产品高保真参考（product_reference），完整穿着其整套单品（{g_descs}），"
            f"准确锁定品类、版型轮廓、主色与细节配色、面料肌理、纽扣/腰带/鞋袜与包袋配饰，完全替换原有衣物且绝不改款或画出隐形人台。"
            f"衣物随身体重心自然垂坠，肩袖与裙摆形成真实柔和的物理褶皱与阴影。"
        )
    else:
        p3_parts.append("穿搭剪裁利落得体，面料质感真实，褶皱与垂坠顺应人体姿态自然生成。")

    if by_slot["prop"]:
        prop_clauses = [f"第 {i} 张道具（{a.prompt_zh or a.label_zh}）" for i, a in by_slot["prop"]]
        p3_parts.append(f"手中或身旁自然搭配{'、'.join(prop_clauses)}，严格保持物件形态、比例与材质完整，不遮挡人物主要五官。")
    para3 = "".join(p3_parts)

    # Paragraph 4: Scene spatial layers & environment coherence
    p4_parts = []
    if by_slot["scene"]:
        s_idx, s_asset = by_slot["scene"][0]
        ang = f"（{s_asset.angle}机位）" if s_asset.angle else ""
        p4_parts.append(
            f"空间场景参照第 {s_idx} 张（{s_asset.label_zh}{ang}），合理建立前景、人物中景与柔和虚化远景的纵深层次，"
            f"保持真实透视比例与干净留白，让人物自然融入环境而非生硬贴图。"
        )
    else:
        scene_hint = f"围绕「{topic}」" if topic else ""
        p4_parts.append(f"场景{scene_hint}保持空间干净克制，仅保留与主题呼应的 2–3 处真实环境细节，以自然纵深衬托人物主体。")

    if by_slot["furn"]:
        f_clauses = [f"第 {i} 张家具（{a.label_zh}）" for i, a in by_slot["furn"]]
        p4_parts.append(f"环境内协调陈设{'、'.join(f_clauses)}，材质、尺度和地面接触阴影真实稳固。")
    para4 = "".join(p4_parts)

    # Paragraph 5: Camera, lighting falloff, color grading & photographic finish
    p5_parts = [f"镜头采用{framing}，{route.camera_look}。"]
    if by_slot["light"]:
        l_idx, l_asset = by_slot["light"][0]
        p5_parts.append(
            f"布光以第 {l_idx} 张（{l_asset.label_zh}）为主要光影方向，{route.lighting_style}，确保人物受光与场景环境光方向完全统一。"
        )
    else:
        p5_parts.append(f"{route.lighting_style}。")
    p5_parts.append(f"整体影调遵循{route.color_filter}，画面干净通透、细节扎实，呈现真实相机直出级人像质感。")
    if topic:
        p5_parts.append(f"整体氛围紧扣主题「{topic}」，禁止文字、水印或任何多余画框。")
    para5 = "".join(p5_parts)

    optimized = "\n\n".join([para1, para2, para3, para4, para5])
    # Deduplicate negative constraints cleanly
    neg_terms: list[str] = []
    for chunk in (BASE_NEGATIVE_ZH, route.negative_extra):
        for term in chunk.split("，"):
            t = term.strip()
            if t and t not in neg_terms:
                neg_terms.append(t)
    negative = "，".join(neg_terms)
    return optimized, negative


def _load_director_skill_context(
    skill_dir: Path,
    route: RouteSpec,
    overlay: OverlaySpec | None,
) -> tuple[str, list[str]]:
    """Load targeted excerpts from local vendor/female-portrait-director/skill/ files."""
    files_to_read = [
        "core/reference-image-lock.md",
        "core/director-gate.md",
        route.rel_path,
    ]
    if overlay:
        files_to_read.append(overlay.rel_path)

    loaded_paths: list[str] = []
    chunks: list[str] = []
    for rel in files_to_read:
        p = skill_dir / rel
        if p.exists():
            loaded_paths.append(str(p))
            text = p.read_text(encoding="utf-8", errors="replace")
            chunks.append(f"### {rel}\n{text[:3500]}")
    return "\n\n".join(chunks), loaded_paths


def _llm_director_optimize(
    raw_prompt: str,
    local_optimized: str,
    local_negative: str,
    lock_table: list[dict[str, str]],
    route: RouteSpec,
    overlay: OverlaySpec | None,
    skill_context: str,
    *,
    topic: str = "",
    aspect_ratio: str = "3:4",
) -> tuple[str, str] | None:
    """Optionally polish via OpenAI-compatible LLM using female-portrait-director skill rules."""
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key or api_key == "your-llm-api-key-here":
        return None
    base_url = os.environ.get("LLM_API_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("LLM_MODEL", "gpt-4.1")

    system_msg = (
        "你是 Female Portrait Director（V1.6）提示词导演优化器。"
        "你必须严格遵守以下规则：先保护参考图角色锁定（人物身份与服装产品高保真不可篡改），"
        "再将机械字段拼接的初始提示词改写为自然可实拍的五段式导演提示词（人物身份、时间切片与动作链、服装与配饰、场景层次、镜头光线影调），"
        "并输出独立负面约束。严禁编造不存在的服装或更改已锁定参考图编号。"
        "请只输出严格 JSON：{\"optimized_prompt\": \"五段提示词\", \"negative_prompt\": \"负面约束\"}。\n\n"
        + skill_context[:10000]
    )
    user_msg = json.dumps(
        {
            "topic": topic,
            "aspect_ratio": aspect_ratio,
            "route": {"id": route.route_id, "name": route.name_zh},
            "overlay": {"id": overlay.overlay_id, "name": overlay.name_zh} if overlay else None,
            "reference_lock_table": lock_table,
            "raw_initial_prompt": raw_prompt,
            "baseline_director_draft": local_optimized,
            "baseline_negative": local_negative,
        },
        ensure_ascii=False,
        indent=2,
    )

    try:
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.4,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": user_msg},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            opt = str(data.get("optimized_prompt") or "").strip()
            neg = str(data.get("negative_prompt") or "").strip()
            if opt:
                return opt, neg or local_negative
    except Exception:
        return None
    return None


def optimize_prompt_with_director(
    raw_prompt: str,
    assets: list[ReferenceAsset],
    *,
    topic: str = "",
    aspect_ratio: str = "3:4",
    route: str | None = None,
    overlay: str | None = None,
    use_llm: bool = True,
    skill_dir: Path = DEFAULT_DIRECTOR_SKILL_DIR,
) -> DirectorOptimizationResult:
    """Optimize any initial PoseWear / ShotCraft prompt via Female Portrait Director."""
    load_dotenv()
    route_spec, overlay_spec = select_route_and_overlay(
        f"{topic} {raw_prompt}",
        assets,
        explicit_route=route,
        explicit_overlay=overlay,
    )
    lock_table = build_reference_lock_table(assets)
    skill_context, loaded_files = _load_director_skill_context(skill_dir, route_spec, overlay_spec)

    local_opt, local_neg = _local_director_expand(
        raw_prompt=raw_prompt,
        assets=assets,
        route=route_spec,
        overlay=overlay_spec,
        lock_table=lock_table,
        aspect_ratio=aspect_ratio,
        topic=topic,
    )

    engine = "local_director"
    optimized, negative = local_opt, local_neg

    if use_llm:
        llm_out = _llm_director_optimize(
            raw_prompt=raw_prompt,
            local_optimized=local_opt,
            local_negative=local_neg,
            lock_table=lock_table,
            route=route_spec,
            overlay=overlay_spec,
            skill_context=skill_context,
            topic=topic,
            aspect_ratio=aspect_ratio,
        )
        if llm_out:
            optimized, negative = llm_out
            engine = "llm_director"

    final_for_gen = f"{optimized}\n\n避免：{negative}"
    return DirectorOptimizationResult(
        route_id=route_spec.route_id,
        route_name_zh=route_spec.name_zh,
        overlay_id=overlay_spec.overlay_id if overlay_spec else None,
        overlay_name_zh=overlay_spec.name_zh if overlay_spec else None,
        engine=engine,
        reference_lock_table=lock_table,
        optimized_prompt=optimized,
        negative_prompt=negative,
        final_prompt_for_generation=final_for_gen,
        raw_initial_prompt=raw_prompt,
        skill_files_loaded=loaded_files,
    )
