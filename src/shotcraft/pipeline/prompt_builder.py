"""Stage 3: Compile consistent multi-reference prompts & optimize via Female Portrait Director."""

from __future__ import annotations

from shotcraft.models import PoseShot, ReferenceAsset, ShotBrief
from shotcraft.pipeline.director import optimize_prompt_with_director


def compile_shot_prompt(
    brief: ShotBrief,
    shot: PoseShot,
    *,
    use_director: bool = True,
    route: str | None = None,
    overlay: str | None = None,
) -> str:
    """Assemble an initial prompt and refine it through Female Portrait Director by default."""
    assets: list[ReferenceAsset] = list(brief.locked_assets)
    if shot.pose_ref:
        assets.append(shot.pose_ref)
    if shot.expression_ref:
        assets.append(shot.expression_ref)
    if shot.prop_ref:
        assets.append(shot.prop_ref)

    ref_lines: list[str] = []
    for idx, asset in enumerate(assets, start=1):
        ref_lines.append(f"图 {idx}: {asset.category} ({asset.prompt_zh or asset.prompt_en or asset.label_zh})")

    ref_block = "；".join(ref_lines) if ref_lines else "保持整组图人物、穿搭与场景高度一致"
    raw_prompt = (
        f"实拍感人像摄影，主题：{brief.title}。"
        f"景别：{shot.framing}。姿势动作：{shot.pose_action}；{shot.hand_placement}；{shot.gaze_and_mood}。"
        f"光线：{brief.prep.lighting}。色彩质感：{brief.prep.color_style}。"
        f"镜头：{shot.camera_note}。参考图：{ref_block}。"
    )

    if not use_director:
        return raw_prompt

    directed = optimize_prompt_with_director(
        raw_prompt=raw_prompt,
        assets=assets,
        topic=brief.title,
        aspect_ratio=brief.aspect_ratio,
        route=route,
        overlay=overlay,
    )
    return directed.final_prompt_for_generation


def compile_all_prompts(
    brief: ShotBrief,
    *,
    use_director: bool = True,
    route: str | None = None,
    overlay: str | None = None,
) -> ShotBrief:
    for shot in brief.shots:
        shot.compiled_prompt = compile_shot_prompt(
            brief,
            shot,
            use_director=use_director,
            route=route,
            overlay=overlay,
        )
    return brief
