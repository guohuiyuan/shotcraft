"""Core domain models shared across the ShotCraft pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class ReferenceAsset:
    """A single reference item selected from PoseWear (or a custom catalog)."""

    category: str  # portrait | pose | depth | costume | anime | expr | hair | dyn | scene | light | prop | furn
    asset_id: str
    label_zh: str
    prompt_en: str = ""
    prompt_zh: str = ""
    angle: str = ""
    angle_en: str = ""
    angle_index: int = 0
    image_url: str = ""
    thumb_url: str = ""
    local_path: str = ""
    source: str = "posewear"
    raw_meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PrepGuide:
    """Structured pre-shoot guide matching the benchmark photography article format."""

    location: str
    styling: str
    props: str
    lighting: str
    color_style: str


@dataclass(slots=True)
class PoseShot:
    """One individual shot in a multi-pose photography guide."""

    index: int
    title: str
    framing: str  # 全身照 / 七分身 / 半身中景 / 近景特写
    pose_action: str
    hand_placement: str
    gaze_and_mood: str
    camera_note: str
    pose_ref: ReferenceAsset | None = None
    expression_ref: ReferenceAsset | None = None
    prop_ref: ReferenceAsset | None = None
    compiled_prompt: str = ""
    image_path: str = ""

    @property
    def summary(self) -> str:
        return f"{self.pose_action}，{self.hand_placement}，{self.gaze_and_mood}"


@dataclass(slots=True)
class ShotBrief:
    """End-to-end shoot plan and manifest for one photography tutorial article."""

    slug: str
    title: str
    scene_short: str
    mood_phrase: str
    aspect_ratio: str = "3:4"
    flirty_line: str = ""
    intro_hook: str = ""
    prep: PrepGuide = field(
        default_factory=lambda: PrepGuide(
            location="",
            styling="",
            props="",
            lighting="",
            color_style="",
        )
    )
    locked_assets: list[ReferenceAsset] = field(default_factory=list)
    shots: list[PoseShot] = field(default_factory=list)
    shooting_tips: str = ""
    outro_cta: str = "这期内容你最喜欢哪张？下期还想看什么拍摄主题？"
    tags: list[str] = field(default_factory=lambda: ["人像拍照", "拍照姿势", "氛围感人像"])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
