"""Stage 1: Topic planning and shot list scaffolding."""

from __future__ import annotations

import hashlib
import random
import re
from datetime import date

from shotcraft.models import PoseShot, PrepGuide, ShotBrief

DEFAULT_SHOT_COUNT_MIN = 6
DEFAULT_SHOT_COUNT_MAX = 9

DEFAULT_FRAMINGS = [
    "中景/七分身",
    "半身/坐姿",
    "近景/道具互动",
    "半身/窗边侧影",
    "正面/自然微笑",
    "全身/氛围收尾",
    "近景/回眸特写",
    "坐姿/放松倚靠",
    "全身/行走抓拍",
]


def _make_slug(topic: str) -> str:
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", topic).strip("-").lower()
    digest = hashlib.sha1(topic.encode("utf-8")).hexdigest()[:6]
    prefix = date.today().strftime("%Y%m%d")
    return f"{prefix}-{ascii_part[:24]}-{digest}" if ascii_part else f"{prefix}-shoot-{digest}"


FLIRTY_LINE_TEMPLATES = [
    "本来只是想拍{scene}的光影，结果快门一按，全偏心给了你。",
    "{scene}的风和光线都刚好，但我最想留住的，是你看镜头的那一秒。",
    "别问怎么拍出氛围感了，你在{scene}站着，连光都会忍不住往你身上靠。",
    "听说{scene}很出片，其实不是地方好看，是你站在那里，我就移不开眼。",
    "相机很诚实，在{scene}按了一百次快门，偏心对焦的永远只有你。",
    "今天的{scene}有柔光、有微风，还有让人一眼心动、根本藏不住喜欢的你。",
]


def generate_flirty_line(scene_short: str, mood_phrase: str = "") -> str:
    """Generate one tasteful, scene-matched flirty headline/caption line."""
    scene = scene_short.strip() or "窗边"
    template = random.choice(FLIRTY_LINE_TEMPLATES)
    return template.format(scene=scene, mood=mood_phrase)


def create_placeholder_brief(topic: str, shot_count: int | None = None) -> ShotBrief:
    """Build a structured ShotBrief skeleton (defaults to random 6–9 shots)."""
    resolved_count = shot_count if shot_count is not None else random.randint(DEFAULT_SHOT_COUNT_MIN, DEFAULT_SHOT_COUNT_MAX)
    parts = [p.strip() for p in re.split(r"[｜|]", topic) if p.strip()]
    scene_short = parts[0] if parts else topic
    mood_phrase = parts[1] if len(parts) > 1 else "自然有情绪的氛围感人像"
    flirty_line = generate_flirty_line(scene_short, mood_phrase)

    shots = [
        PoseShot(
            index=i + 1,
            title=f"动作 {i + 1}（待 PoseWear 选材填充）",
            framing=DEFAULT_FRAMINGS[i % len(DEFAULT_FRAMINGS)],
            pose_action="待根据 PoseWear 姿势参考填充身体姿态",
            hand_placement="待填充手部借力点或道具动作",
            gaze_and_mood="待填充视线方向与情绪表达",
            camera_note="50mm–85mm 大光圈虚化背景，注意主体留白",
            image_path=f"images/shot_{i + 1:02d}.png",
        )
        for i in range(max(1, resolved_count))
    ]

    return ShotBrief(
        slug=_make_slug(topic),
        title=topic,
        scene_short=scene_short,
        mood_phrase=mood_phrase,
        flirty_line=flirty_line,
        intro_hook=f"太爱{scene_short}独有的氛围感，光线柔和干净，普通人也能轻松拍出故事感。",
        prep=PrepGuide(
            location=f"围绕「{scene_short}」选择背景干净、有自然前景或纵深层次的普通场地。",
            styling="待根据主题风格与 PoseWear 穿搭参考细化版型、配色与妆发。",
            props="准备 1~2 件轻便随手道具（水杯、书本、小包）化解手脚僵硬。",
            lighting="自然柔和侧光 / 漫射光，避免生硬顶光阴影。",
            color_style="保留皮肤原生质感，背景柔和虚化，统一整组色温。",
        ),
        shots=shots,
        shooting_tips="优先选择光线柔和时段拍摄，全身与半身特写交替出片，多抓拍放松自然的神态。",
    )
