"""Command-line interface for ShotCraft."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from shotcraft import __version__
from shotcraft.adapters.narra_image import ImageGenConfig, NarraImageAdapter
from shotcraft.adapters.posewear import (
    PoseWearAdapter,
    PoseWearConfig,
    compose_posewear_prompt,
    format_posewear_brief,
    order_assets_for_studio,
)
from shotcraft.models import PrepGuide
from shotcraft.pipeline.board import render_reference_board
from shotcraft.pipeline.director import OVERLAYS, ROUTES, optimize_prompt_with_director
from shotcraft.pipeline.planner import create_placeholder_brief
from shotcraft.pipeline.prompt_builder import compile_all_prompts
from shotcraft.pipeline.publisher import export_bundle
from shotcraft.pipeline.runner import SeriesRecipe, ShotSpec, run_series

DEMO_WB_SEL = {
    "r": ["r:fd7ef8a491f"],
    "g": ["c:SUM-0192"],
    "p": [["p:full_single_P065", 0]],
    "e": [["e:flirty-062", 0]],
    "x": [
        ["h:H002", 0],
        ["s:E002", 0],
        ["l:L009", 0],
        ["t:T003", 0],
        ["f:F009", 0],
    ],
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shotcraft",
        description="Automated portrait & photography technique article generator (PoseWear + Narra-Image).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    plan_cmd = subparsers.add_parser("plan", help="Create an initial shoot brief and manifest scaffold.")
    plan_cmd.add_argument("--topic", required=True, help="Article topic/title, e.g. '阴天窗边庭院｜御姐清冷风 人像拍照姿势'")
    plan_cmd.add_argument("--shots", type=int, default=None, help="Number of pose shots to plan (default: random 6–9)")
    plan_cmd.add_argument("--output-dir", type=Path, default=Path("outputs"), help="Base output directory")

    run_cmd = subparsers.add_parser("run", help="Run the full automated pipeline (plan -> curate -> generate -> write).")
    run_cmd.add_argument("--topic", required=True, help="Article topic/title")
    run_cmd.add_argument("--shots", type=int, default=None, help="Number of pose shots (default: random 6–9)")
    run_cmd.add_argument("--dry-run", action="store_true", help="Skip real image API calls and emit scaffold outputs")
    run_cmd.add_argument("--output-dir", type=Path, default=Path("outputs"), help="Base output directory")

    pw_cmd = subparsers.add_parser(
        "posewear",
        help="Resolve PoseWear references, render a stitched reference board PNG, and output compiled prompts.",
    )
    pw_cmd.add_argument("--topic", help="Auto-curate PoseWear assets for a photography topic")
    pw_cmd.add_argument("--wb-sel", help="PoseWear wbSel JSON string or path to a JSON file")
    pw_cmd.add_argument("--demo-wbsel", action="store_true", help="Use the sample wbSel combo (portrait+outfit+pose+expr+extras)")
    pw_cmd.add_argument("--shots", type=int, default=1, help="Number of pose variants when using --topic (default: 1)")
    pw_cmd.add_argument("--mode", choices=["remote_catalog", "local_index", "mcp"], default="remote_catalog")
    pw_cmd.add_argument("--repo-path", type=Path, help="Local path to cloned atuizz/posewear repo (for mcp / local_index)")
    pw_cmd.add_argument("--index-dir", type=Path, help="Local directory containing PoseWear JSON catalogs & images")
    pw_cmd.add_argument("--lang", choices=["zh", "en", "both"], default="both")
    pw_cmd.add_argument("--style", choices=["keep", "studio", "street", "ecom", "film", "anime"], default="keep")
    pw_cmd.add_argument("--theme", choices=["light", "dark"], default="light")
    pw_cmd.add_argument("--layout", choices=["board", "grid"], default="board")
    pw_cmd.add_argument("--extra", default="", help="Optional extra prompt instructions")
    pw_cmd.add_argument("--aspect-ratio", default="3:4", help="Target aspect ratio for director prompt (default: 3:4)")
    pw_cmd.add_argument("--route", choices=sorted(ROUTES), help="Override female-portrait-director primary Route")
    pw_cmd.add_argument("--overlay", choices=sorted(OVERLAYS), help="Override female-portrait-director temperament Overlay")
    pw_cmd.add_argument("--no-director", action="store_true", help="Skip female-portrait-director prompt optimization")
    pw_cmd.add_argument("--output-dir", type=Path, default=Path("outputs/posewear-test"), help="Output directory")
    pw_cmd.add_argument("--generate", action="store_true", help="Also call Narra-Image API to generate a real image")
    pw_cmd.add_argument("--narra-url", default="", help="Narra-Image base URL (defaults to NARRA_BASE_URL in .env)")
    pw_cmd.add_argument("--model", default="", help="Image generation model name (defaults to NARRA_MODEL in .env)")
    pw_cmd.add_argument("--size", default="auto", help="Image size (e.g. auto, 1024x1536)")
    pw_cmd.add_argument("--quality", default="auto", help="Image quality (auto | low | medium | high)")

    series_cmd = subparsers.add_parser(
        "series",
        help="Run a complete multi-shot coherent series from a recipe JSON (boards + director prompts + Narra-Image + 3-platform copy).",
    )
    series_cmd.add_argument("--recipe", type=Path, required=True, help="Path to series recipe JSON file")
    series_cmd.add_argument("--output-dir", type=Path, default=Path("outputs"), help="Base output directory")
    series_cmd.add_argument("--mode", choices=["local_index", "remote_catalog", "mcp"], default="local_index")
    series_cmd.add_argument("--dry-run", action="store_true", help="Compile boards, director prompts, and drafts without calling image API")
    series_cmd.add_argument("--only", default="", help="Comma-separated 1-based shot indices to generate/retry (e.g. '2,5')")
    series_cmd.add_argument("--concurrency", type=int, default=1, help="Max concurrent image jobs (default: 1 to respect rate limits)")

    return parser


def _run_posewear_cmd(args: argparse.Namespace) -> int:
    cfg = PoseWearConfig(
        mode=args.mode,
        repo_path=args.repo_path,
        index_dir=args.index_dir,
    )
    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    with PoseWearAdapter(cfg) as pw:
        if args.wb_sel or args.demo_wbsel:
            if args.wb_sel:
                p = Path(args.wb_sel)
                wb_sel = json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else json.loads(args.wb_sel)
            else:
                wb_sel = DEMO_WB_SEL
            assets = pw.resolve_wb_sel(wb_sel)
            board_title = "参考画板 · wbSel"
            extra = args.extra
        elif args.topic:
            locked, poses = pw.curate_shoot_pack(topic=args.topic, shot_count=max(1, args.shots))
            assets = [*locked, *poses[:1]] if args.shots == 1 else [*locked, *poses]
            board_title = args.topic
            extra = args.extra or f"自然实拍人像摄影风格，主题：{args.topic}"
        else:
            raise SystemExit("Please specify --topic, --wb-sel, or --demo-wbsel")

    assets = order_assets_for_studio(assets)
    prompt_zh = compose_posewear_prompt(assets, lang="zh", style=args.style, extra=extra)
    prompt_en = compose_posewear_prompt(assets, lang="en", style=args.style, extra=extra)

    director_result = None
    if not args.no_director:
        director_result = optimize_prompt_with_director(
            raw_prompt=prompt_zh,
            assets=assets,
            topic=args.topic or args.extra or "",
            aspect_ratio=args.aspect_ratio,
            route=args.route,
            overlay=args.overlay,
        )

    active_prompt_zh = director_result.final_prompt_for_generation if director_result else prompt_zh
    brief_zh = format_posewear_brief(assets, active_prompt_zh, lang="zh")
    brief_raw_zh = format_posewear_brief(assets, prompt_zh, lang="zh")
    brief_en = format_posewear_brief(assets, prompt_en, lang="en")

    board_path = render_reference_board(
        assets,
        out_dir / f"reference_{args.layout}.png",
        title=board_title,
        prompt_text=active_prompt_zh.splitlines()[0] if active_prompt_zh else "",
        aspect_ratio=args.aspect_ratio,
        theme=args.theme,
        layout=args.layout,
        cache_dir=cfg.cache_dir,
    )

    if args.lang in ("zh", "both"):
        (out_dir / "prompt_raw_zh.txt").write_text(brief_raw_zh, encoding="utf-8")
        (out_dir / "prompt_zh.txt").write_text(brief_zh, encoding="utf-8")
    if args.lang in ("en", "both"):
        (out_dir / "prompt_en.txt").write_text(brief_en, encoding="utf-8")
    if director_result:
        (out_dir / "director_report.json").write_text(
            json.dumps(director_result.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    summary = {
        "status": "ok",
        "mode": args.mode,
        "asset_count": len(assets),
        "board_image": str(board_path),
        "assets": [
            {
                "index": i + 1,
                "category": a.category,
                "id": a.asset_id,
                "label_zh": a.label_zh,
                "angle": a.angle,
                "image_url": a.image_url,
            }
            for i, a in enumerate(assets)
        ],
        "prompt_raw_zh": prompt_zh,
        "prompt_zh": active_prompt_zh,
        "prompt_en": prompt_en,
    }
    if director_result:
        summary["director"] = {
            "engine": director_result.engine,
            "route": f"{director_result.route_id} ({director_result.route_name_zh})",
            "overlay": (
                f"{director_result.overlay_id} ({director_result.overlay_name_zh})"
                if director_result.overlay_id
                else None
            ),
            "skill_files_loaded": director_result.skill_files_loaded,
            "negative_prompt": director_result.negative_prompt,
        }

    if args.generate:
        gen_cfg = ImageGenConfig(
            backend="narra_web",
            base_url=args.narra_url or "https://draw.aliya.moe",
            model=args.model or "gpt-image-2.5-sunburst",
            size=args.size,
            quality=args.quality,
        )
        gen_adapter = NarraImageAdapter(gen_cfg)
        ref_inputs = [a.local_path or a.image_url or a.thumb_url for a in assets if (a.local_path or a.image_url or a.thumb_url)]
        gen_prompt = prompt_en if args.lang == "en" else active_prompt_zh
        gen_result = gen_adapter.generate_shot(
            prompt=gen_prompt,
            reference_images=ref_inputs,
            output_path=out_dir / "generated.png",
        )
        summary["generation"] = {
            "job_id": gen_result.job_id,
            "status": gen_result.status,
            "model": gen_result.model,
            "output_path": str(gen_result.output_path),
            "actual_size": gen_result.actual_size,
            "duration_ms": gen_result.duration_ms,
            "credits_spent": gen_result.credits_spent,
        }

    (out_dir / "selection.json").write_text(
        json.dumps([asdict(a) for a in assets], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _run_series_cmd(args: argparse.Namespace) -> int:
    raw = json.loads(args.recipe.read_text(encoding="utf-8-sig"))
    prep = PrepGuide(**raw["prep"])
    shots = [
        ShotSpec(
            title=s["title"],
            framing=s["framing"],
            pose_key=s["pose_key"],
            pose_angle=int(s.get("pose_angle", 0)),
            expr_key=s.get("expr_key", ""),
            expr_angle=int(s.get("expr_angle", 0)),
            extra_keys=[(k, int(ang)) for k, ang in s.get("extra_keys", [])],
            pose_action=s.get("pose_action", ""),
            hand_placement=s.get("hand_placement", ""),
            gaze_and_mood=s.get("gaze_and_mood", ""),
            camera_note=s.get("camera_note", ""),
            scene_detail=s.get("scene_detail", ""),
        )
        for s in raw["shots"]
    ]
    recipe = SeriesRecipe(
        slug=raw["slug"],
        title=raw["title"],
        scene_short=raw["scene_short"],
        mood_phrase=raw["mood_phrase"],
        flirty_line=raw.get("flirty_line", ""),
        intro_hook=raw["intro_hook"],
        prep=prep,
        shooting_tips=raw["shooting_tips"],
        tags=list(raw.get("tags", [])),
        portrait_local_path=raw.get("portrait_local_path", ""),
        portrait_key=raw.get("portrait_key", ""),
        portrait_label=raw.get("portrait_label", "上传人像参考"),
        costume_key=raw.get("costume_key", ""),
        costume_override_zh=raw.get("costume_override_zh", ""),
        scene_key=raw.get("scene_key", ""),
        scene_angle=int(raw.get("scene_angle", 0)),
        light_key=raw.get("light_key", ""),
        light_angle=int(raw.get("light_angle", 0)),
        route=raw.get("route"),
        overlay=raw.get("overlay"),
        aspect_ratio=raw.get("aspect_ratio", "3:4"),
        shots=shots,
    )
    only_shots = [int(x.strip()) for x in args.only.split(",") if x.strip()] if args.only else None
    out_dir, results = run_series(
        recipe,
        base_output_dir=args.output_dir,
        posewear_mode=args.mode,
        generate_images=not args.dry_run,
        max_concurrency=max(1, min(args.concurrency, 2)),
        only_shots=only_shots,
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "output_dir": str(out_dir),
                "shot_count": len(shots),
                "generated": len([r for r in results if r.get("status") == "succeeded"]),
                "failed": len([r for r in results if r.get("status") != "succeeded"]),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "series":
        return _run_series_cmd(args)

    if args.command == "posewear":
        return _run_posewear_cmd(args)

    if args.command == "plan":
        brief = create_placeholder_brief(topic=args.topic, shot_count=args.shots)
        compile_all_prompts(brief)
        out_dir = export_bundle(brief, base_dir=args.output_dir)
        print(json.dumps({"status": "planned", "slug": brief.slug, "output_dir": str(out_dir)}, ensure_ascii=False))
        return 0

    if args.command == "run":
        brief = create_placeholder_brief(topic=args.topic, shot_count=args.shots)
        compile_all_prompts(brief)
        if not args.dry_run:
            print(
                "[shotcraft] Live Narra-Image generation adapter is not wired yet.\n"
                "Use `shotcraft posewear` to test PoseWear curation + board stitching + prompts, "
                "or re-run with --dry-run."
            )
            return 2
        out_dir = export_bundle(brief, base_dir=args.output_dir)
        print(json.dumps({"status": "dry_run_ok", "slug": brief.slug, "output_dir": str(out_dir)}, ensure_ascii=False))
        return 0

    return 1
