"""End-to-end multi-shot series runner (PoseWear + Female Portrait Director + Narra-Image + Publisher)."""

from __future__ import annotations

import concurrent.futures as cf
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shotcraft.adapters.narra_image import GenerationResult, ImageGenConfig, NarraImageAdapter
from shotcraft.adapters.posewear import (
    PoseWearAdapter,
    PoseWearConfig,
    compose_posewear_prompt,
    format_posewear_brief,
    order_assets_for_studio,
)
from shotcraft.models import PoseShot, PrepGuide, ReferenceAsset, ShotBrief
from shotcraft.pipeline.board import render_reference_board
from shotcraft.pipeline.director import optimize_prompt_with_director
from shotcraft.pipeline.planner import generate_flirty_line
from shotcraft.pipeline.publisher import export_bundle


@dataclass(slots=True)
class ShotSpec:
    title: str
    framing: str
    pose_key: str  # e.g. "p:full_single_P015"
    pose_angle: int = 0
    expr_key: str = ""  # e.g. "e:happy-001"
    expr_angle: int = 0
    extra_keys: list[tuple[str, int]] = field(default_factory=list)  # per-shot furniture/props
    pose_action: str = ""
    hand_placement: str = ""
    gaze_and_mood: str = ""
    camera_note: str = ""
    scene_detail: str = ""


@dataclass(slots=True)
class SeriesRecipe:
    slug: str
    title: str
    scene_short: str
    mood_phrase: str
    intro_hook: str
    prep: PrepGuide
    shooting_tips: str
    tags: list[str]
    flirty_line: str = ""
    portrait_local_path: str = ""
    portrait_key: str = ""
    portrait_label: str = "上传人像参考"
    costume_key: str = ""
    costume_override_zh: str = ""
    scene_key: str = ""
    scene_angle: int = 0
    light_key: str = ""
    light_angle: int = 0
    route: str | None = None
    overlay: str | None = None
    aspect_ratio: str = "3:4"
    shots: list[ShotSpec] = field(default_factory=list)


def _build_locked_base(pw: PoseWearAdapter, recipe: SeriesRecipe) -> list[ReferenceAsset]:
    locked: list[ReferenceAsset] = []
    if recipe.portrait_local_path:
        p = Path(recipe.portrait_local_path)
        if not p.exists():
            raise FileNotFoundError(f"Portrait image not found: {p}")
        locked.append(
            ReferenceAsset(
                category="portrait",
                asset_id="local_portrait",
                label_zh=recipe.portrait_label,
                prompt_zh="用户上传的成年亚洲女性人像参考图，严格锁定脸型、眉眼、鼻唇、稳定五官与自然长黑发，完全替换原图背景与原有衣物。",
                local_path=str(p),
                source="local",
            )
        )
    elif recipe.portrait_key:
        locked.append(pw.resolve_key(recipe.portrait_key))

    if recipe.costume_key:
        costume = pw.resolve_key(recipe.costume_key)
        if recipe.costume_override_zh:
            costume.prompt_zh = recipe.costume_override_zh
            costume.label_zh = recipe.costume_override_zh.split("，")[0][:24]
        locked.append(costume)

    if recipe.scene_key:
        locked.append(pw.resolve_key(recipe.scene_key, angle=recipe.scene_angle))

    if recipe.light_key:
        locked.append(pw.resolve_key(recipe.light_key, angle=recipe.light_angle))

    return locked


def run_series(
    recipe: SeriesRecipe,
    *,
    base_output_dir: Path = Path("outputs"),
    posewear_mode: str = "local_index",
    generate_images: bool = True,
    max_concurrency: int = 1,
    stagger_seconds: float = 16.0,
    gen_config: ImageGenConfig | None = None,
    only_shots: list[int] | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    """Execute the complete ShotCraft pipeline for a multi-shot coherent photography guide."""
    out_dir = base_output_dir / recipe.slug
    (out_dir / "images").mkdir(parents=True, exist_ok=True)
    (out_dir / "boards").mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts").mkdir(parents=True, exist_ok=True)

    pw_cfg = PoseWearConfig(mode=posewear_mode)
    shot_jobs: list[dict[str, Any]] = []
    pose_shots: list[PoseShot] = []

    with PoseWearAdapter(pw_cfg) as pw:
        locked_assets = _build_locked_base(pw, recipe)

        for idx, spec in enumerate(recipe.shots, start=1):
            shot_assets: list[ReferenceAsset] = list(locked_assets)
            pose_ref = pw.resolve_key(spec.pose_key, angle=spec.pose_angle)
            shot_assets.append(pose_ref)

            expr_ref: ReferenceAsset | None = None
            if spec.expr_key:
                expr_ref = pw.resolve_key(spec.expr_key, angle=spec.expr_angle)
                shot_assets.append(expr_ref)

            prop_ref: ReferenceAsset | None = None
            for extra_key, extra_ang in spec.extra_keys:
                extra_asset = pw.resolve_key(extra_key, angle=extra_ang)
                shot_assets.append(extra_asset)
                if extra_asset.category == "prop" and prop_ref is None:
                    prop_ref = extra_asset

            ordered_assets = order_assets_for_studio(shot_assets)
            extra_note_parts = [
                f"本张景别严格控制在「{spec.framing}」",
                f"动作重点：{spec.pose_action}，{spec.hand_placement}，{spec.gaze_and_mood}" if spec.pose_action else "",
                f"场景内合理细节：{spec.scene_detail}" if spec.scene_detail else "",
                f"镜头建议：{spec.camera_note}" if spec.camera_note else "",
                "只保留第 1 张人物的脸部五官身份与长黑发，彻底替换第 1 张原图中的教室背景、水杯、桌椅与白T牛仔短裤，绝不出现教室元素。",
            ]
            extra_note = "；".join(p for p in extra_note_parts if p)

            raw_prompt = compose_posewear_prompt(ordered_assets, lang="zh", style="keep", extra=extra_note)
            directed = optimize_prompt_with_director(
                raw_prompt=raw_prompt,
                assets=ordered_assets,
                topic=f"{recipe.title}｜{spec.title}（{spec.framing}）",
                aspect_ratio=recipe.aspect_ratio,
                route=recipe.route,
                overlay=recipe.overlay,
            )
            # Inject explicit anti-source-background & per-shot scene nuance cleanly before negatives
            final_prompt = (
                f"{directed.optimized_prompt}\n\n"
                f"本张专项指令：{extra_note}\n\n"
                f"避免：{directed.negative_prompt}，教室课桌，白T恤，牛仔短裤，粉色水杯，原图背景残留"
            )

            board_path = out_dir / "boards" / f"shot_{idx:02d}_board.png"
            render_reference_board(
                ordered_assets,
                board_path,
                title=f"Shot {idx:02d} · {spec.title}",
                prompt_text=f"{spec.framing} · {spec.pose_action}",
                aspect_ratio=recipe.aspect_ratio,
                cache_dir=pw_cfg.cache_dir,
            )

            brief_txt = format_posewear_brief(ordered_assets, final_prompt, lang="zh")
            (out_dir / "prompts" / f"shot_{idx:02d}.txt").write_text(brief_txt, encoding="utf-8")
            (out_dir / "prompts" / f"shot_{idx:02d}_director.json").write_text(
                json.dumps(directed.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            rel_img_path = f"images/shot_{idx:02d}.png"
            pose_shots.append(
                PoseShot(
                    index=idx,
                    title=spec.title,
                    framing=spec.framing,
                    pose_action=spec.pose_action,
                    hand_placement=spec.hand_placement,
                    gaze_and_mood=spec.gaze_and_mood,
                    camera_note=spec.camera_note,
                    pose_ref=pose_ref,
                    expression_ref=expr_ref,
                    prop_ref=prop_ref,
                    compiled_prompt=final_prompt,
                    image_path=rel_img_path,
                )
            )
            shot_jobs.append(
                {
                    "index": idx,
                    "title": spec.title,
                    "framing": spec.framing,
                    "prompt": final_prompt,
                    "refs": [a.local_path or a.image_url or a.thumb_url for a in ordered_assets if (a.local_path or a.image_url or a.thumb_url)],
                    "output_path": out_dir / rel_img_path,
                    "board_path": board_path,
                    "route": directed.route_id,
                    "overlay": directed.overlay_id,
                }
            )

    brief = ShotBrief(
        slug=recipe.slug,
        title=recipe.title,
        scene_short=recipe.scene_short,
        mood_phrase=recipe.mood_phrase,
        aspect_ratio=recipe.aspect_ratio,
        flirty_line=recipe.flirty_line.strip() or generate_flirty_line(recipe.scene_short, recipe.mood_phrase),
        intro_hook=recipe.intro_hook,
        prep=recipe.prep,
        locked_assets=locked_assets,
        shots=pose_shots,
        shooting_tips=recipe.shooting_tips,
        tags=recipe.tags,
    )
    export_bundle(brief, base_dir=base_output_dir)

    results: list[dict[str, Any]] = []
    if generate_images:
        adapter = NarraImageAdapter(gen_config or ImageGenConfig())
        selected_jobs = [j for j in shot_jobs if (only_shots is None or j["index"] in only_shots)]

        def _exec_one(job: dict[str, Any], delay: float) -> dict[str, Any]:
            if delay > 0:
                time.sleep(delay)
            try:
                res: GenerationResult = adapter.generate_shot(
                    prompt=job["prompt"],
                    reference_images=job["refs"],
                    output_path=job["output_path"],
                )
                return {
                    "index": job["index"],
                    "title": job["title"],
                    "status": res.status,
                    "model": res.model,
                    "job_id": res.job_id,
                    "output_path": str(res.output_path),
                    "actual_size": res.actual_size,
                    "duration_ms": res.duration_ms,
                    "credits_spent": res.credits_spent,
                }
            except Exception as exc:
                return {
                    "index": job["index"],
                    "title": job["title"],
                    "status": "failed",
                    "error": str(exc),
                }

        # Run in rate-limit-safe batches (default sequential concurrency=1 respects Narra-Image 5 req/min limit)
        for batch_start in range(0, len(selected_jobs), max_concurrency):
            batch = selected_jobs[batch_start : batch_start + max_concurrency]
            with cf.ThreadPoolExecutor(max_workers=len(batch)) as pool:
                futs = [pool.submit(_exec_one, job, i * stagger_seconds) for i, job in enumerate(batch)]
                for fut in cf.as_completed(futs):
                    row = fut.result()
                    results.append(row)
                    print(json.dumps(row, ensure_ascii=False), flush=True)
            if batch_start + max_concurrency < len(selected_jobs):
                time.sleep(8)

        results.sort(key=lambda r: r["index"])
        (out_dir / "generation_results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return out_dir, results
