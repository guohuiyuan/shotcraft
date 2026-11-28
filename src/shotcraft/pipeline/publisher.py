"""Stage 6: Export generated assets, manifest, and multi-platform drafts."""

from __future__ import annotations

import json
from pathlib import Path

from shotcraft.models import ShotBrief
from shotcraft.pipeline.writer import (
    render_wechat_album_markdown,
    render_wechat_article_markdown,
    render_xiaohongshu_markdown,
)


def export_bundle(brief: ShotBrief, base_dir: Path = Path("outputs")) -> Path:
    """Write manifest.json and all three platform drafts into outputs/<slug>/."""
    out_dir = base_dir / brief.slug
    (out_dir / "images").mkdir(parents=True, exist_ok=True)

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(brief.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    (out_dir / "wechat-album.md").write_text(render_wechat_album_markdown(brief), encoding="utf-8")
    (out_dir / "wechat-article.md").write_text(render_wechat_article_markdown(brief), encoding="utf-8")
    (out_dir / "xiaohongshu.md").write_text(render_xiaohongshu_markdown(brief), encoding="utf-8")

    return out_dir
