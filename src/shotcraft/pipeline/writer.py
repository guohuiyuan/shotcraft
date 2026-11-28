"""Stage 5: Render structured multi-platform photography technique copy from a ShotBrief."""

from __future__ import annotations

import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from shotcraft.models import ShotBrief
from shotcraft.pipeline.planner import generate_flirty_line

DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates"
XIAOHONGSHU_HARD_LIMIT = 950  # Safe margin under Xiaohongshu's 1000-char body cap


def _jinja_env(templates_dir: Path = DEFAULT_TEMPLATES_DIR) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=False,
        trim_blocks=False,
        lstrip_blocks=False,
    )


def _trim_sentence(text: str, max_chars: int) -> str:
    """Condense Chinese/English text cleanly to <= max_chars without awkward mid-clause cuts."""
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) <= max_chars:
        return clean
    window = clean[:max_chars]
    for sep in ("。", "；", "！", "，", "、"):
        pos = window.rfind(sep)
        if pos >= max(10, int(max_chars * 0.55)):
            return window[:pos].rstrip("，、；")
    return window.rstrip("，、；。") + "…"


def _brief_context(brief: ShotBrief) -> dict[str, object]:
    walkthrough = "；".join(f"图{shot.index}（{shot.framing}）{shot.summary}" for shot in brief.shots)
    flirty_line = brief.flirty_line.strip() or generate_flirty_line(brief.scene_short, brief.mood_phrase)
    return {
        "title": brief.title,
        "flirty_line": flirty_line,
        "scene_short": brief.scene_short,
        "mood_phrase": brief.mood_phrase,
        "intro_hook": brief.intro_hook,
        "prep": brief.prep,
        "shots": brief.shots,
        "pose_walkthrough_paragraph": (
            f"{walkthrough}。"
            "动作不用刻意紧绷，肩膀放松，身体微微倾斜，眼神在看镜头、看窗外和低头互动之间自然切换，轻松拍出故事感。"
        ),
        "shooting_tips": brief.shooting_tips,
        "outro_cta": brief.outro_cta,
        "tags": brief.tags,
    }


def _xhs_context(brief: ShotBrief, *, shot_limit: int = 38, prep_limit: int = 44, tips_limit: int = 90) -> dict[str, object]:
    flirty_line = brief.flirty_line.strip() or generate_flirty_line(brief.scene_short, brief.mood_phrase)
    compact_shots = []
    for shot in brief.shots:
        # Keep key action + hand cue concise for fast Xiaohongshu scanning
        raw_tip = f"{shot.pose_action}，{shot.hand_placement}" if shot.hand_placement else shot.pose_action
        raw_tip = re.sub(r"[。；]+", "，", raw_tip)
        compact_shots.append(
            {
                "index": shot.index,
                "title": shot.title,
                "framing": shot.framing,
                "short_tip": _trim_sentence(raw_tip, shot_limit),
            }
        )
    return {
        "title": brief.title,
        "flirty_line": flirty_line,
        "intro_short": _trim_sentence(brief.intro_hook, 60),
        "prep_location": _trim_sentence(brief.prep.location, prep_limit),
        "prep_styling": _trim_sentence(brief.prep.styling, prep_limit + 12),
        "prep_props": _trim_sentence(brief.prep.props, prep_limit),
        "prep_lighting": _trim_sentence(brief.prep.lighting, 34),
        "shots": compact_shots,
        "tips_short": _trim_sentence(brief.shooting_tips, tips_limit),
        "outro_cta": brief.outro_cta,
        "tags": brief.tags[:6],
    }


def render_wechat_album_markdown(brief: ShotBrief, templates_dir: Path = DEFAULT_TEMPLATES_DIR) -> str:
    """Render benchmark WeChat album (小绿书) copy."""
    tpl_path = templates_dir / "wechat-album.md.j2"
    if tpl_path.exists():
        return _jinja_env(templates_dir).get_template("wechat-album.md.j2").render(**_brief_context(brief))
    walkthrough = "、".join(shot.summary for shot in brief.shots)
    tags_line = " ".join(f"#{tag}" for tag in brief.tags)
    image_list = "\n".join(
        f"- **图 {shot.index}（{shot.framing}）**：`{shot.image_path}` — {shot.summary}"
        for shot in brief.shots
    )
    return (
        f"# {brief.title}\n\n"
        f"{brief.intro_hook}\n\n"
        f"整理 {len(brief.shots)} 组超好复刻的{brief.scene_short}实拍姿势，直接转发给你的拍照搭子，"
        f"普通人也能拍出{brief.mood_phrase}🤍\n\n"
        "一、前期简单准备📝\n"
        f"1⃣️场地\n{brief.prep.location}\n"
        f"2⃣️穿搭与妆容发型\n{brief.prep.styling}\n"
        f"3⃣️道具\n{brief.prep.props}\n"
        f"4⃣️设备参数参考\n光线：{brief.prep.lighting}\n风格：{brief.prep.color_style}\n\n"
        f"二、拍照小心得📸\n{walkthrough}。动作不用刻意紧绷，肩膀放松，身体微微倾斜，轻松出片。\n\n"
        f"三、拍照小tips💡\n{brief.shooting_tips}\n\n"
        f"{brief.outro_cta}\n\n"
        f"{tags_line}\n\n"
        "---\n\n"
        f"<!-- 配图发布清单 -->\n{image_list}\n"
    )


def render_wechat_article_markdown(brief: ShotBrief, templates_dir: Path = DEFAULT_TEMPLATES_DIR) -> str:
    """Render full WeChat article (公众号长文) with per-shot images and breakdown."""
    return _jinja_env(templates_dir).get_template("wechat-article.md.j2").render(**_brief_context(brief))


def render_xiaohongshu_markdown(
    brief: ShotBrief,
    templates_dir: Path = DEFAULT_TEMPLATES_DIR,
    *,
    max_chars: int = XIAOHONGSHU_HARD_LIMIT,
) -> str:
    """Render concise Xiaohongshu (小红书) note strictly under 1000 characters."""
    tpl = _jinja_env(templates_dir).get_template("xiaohongshu.md.j2")
    # Progressively tighten per-section budgets if a 9-shot note ever approaches max_chars
    for shot_lim, prep_lim, tips_lim in ((38, 44, 88), (28, 34, 65), (22, 26, 48)):
        rendered = tpl.render(**_xhs_context(brief, shot_limit=shot_lim, prep_limit=prep_lim, tips_limit=tips_lim)).strip()
        if len(rendered) <= max_chars:
            return rendered + "\n"
    return rendered[: max_chars - 1].rstrip() + "…\n"
