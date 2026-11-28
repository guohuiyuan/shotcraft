"""Reference board / asset collage compositor (Python Pillow port of PoseWear board-export.js)."""

from __future__ import annotations

import hashlib
import math
from datetime import date
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from shotcraft.adapters.posewear import COLLECTIONS, DEFAULT_BASE_URL
from shotcraft.models import ReferenceAsset

FONT_CANDIDATES_BOLD = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]

FONT_CANDIDATES_REGULAR = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _clip_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    if draw.textlength(clean, font=font) <= max_w:
        return clean
    lo, hi = 0, len(clean)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(clean[:mid] + "…", font=font) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return clean[:lo] + "…"


def _fetch_asset_image(
    asset: ReferenceAsset,
    *,
    cache_dir: Path,
    client: httpx.Client,
) -> Image.Image | None:
    if asset.local_path and Path(asset.local_path).exists():
        try:
            return Image.open(asset.local_path).convert("RGBA")
        except OSError:
            pass

    urls = [u for u in (asset.image_url, asset.thumb_url) if u]
    if not urls:
        return None

    img_cache_dir = cache_dir / "images"
    img_cache_dir.mkdir(parents=True, exist_ok=True)

    for url in urls:
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        ext = Path(url.split("?")[0]).suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp"):
            ext = ".img"
        cached = img_cache_dir / f"{asset.category}_{asset.asset_id}_{asset.angle_index}_{key}{ext}"
        if cached.exists() and cached.stat().st_size > 0:
            try:
                return Image.open(cached).convert("RGBA")
            except OSError:
                cached.unlink(missing_ok=True)

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ShotCraft/0.1"}
        if "posewear.pages.dev" in url or "pwimg.0vo.pro" in url:
            headers["Referer"] = f"{DEFAULT_BASE_URL}/"
        try:
            resp = client.get(url, headers=headers)
            if resp.status_code == 200 and resp.content:
                cached.write_bytes(resp.content)
                return Image.open(BytesIO(resp.content)).convert("RGBA")
        except Exception:
            continue

    return None


def _rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    return mask


def render_reference_board(
    assets: list[ReferenceAsset],
    output_path: Path,
    *,
    title: str = "参考画板",
    prompt_text: str = "",
    aspect_ratio: str = "auto",
    theme: str = "light",
    layout: str = "board",  # board | grid
    cache_dir: Path = Path(".cache/posewear"),
) -> Path:
    """Download/load reference images and render a crisp stitched board PNG."""
    if not assets:
        raise ValueError("Cannot render reference board with zero assets.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        loaded: list[tuple[ReferenceAsset, Image.Image | None]] = [
            (asset, _fetch_asset_image(asset, cache_dir=cache_dir, client=client)) for asset in assets
        ]

    n = len(loaded)
    cols = n if n <= 3 else (2 if n == 4 else (3 if n <= 6 else (3 if n <= 9 else 4)))
    rows = math.ceil(n / cols)

    if layout == "grid":
        return _render_compact_grid(loaded, output_path, cols=cols, rows=rows)

    dark = theme == "dark"
    card_w = 360
    pad_img = 12
    img_w = card_w - pad_img * 2
    img_h = 448
    cap_h = 68
    card_h = pad_img + img_h + cap_h
    gap = 28
    pad_x = 56
    head_h = 96
    foot_h = 68
    width = max(840, pad_x * 2 + cols * card_w + (cols - 1) * gap)
    height = head_h + rows * card_h + (rows - 1) * gap + foot_h

    bg_col = (20, 20, 22) if dark else (247, 247, 248)
    dot_col = (36, 36, 40) if dark else (228, 228, 232)
    ac_col = (255, 59, 87) if dark else (255, 36, 66)
    ink_col = (242, 242, 242) if dark else (17, 17, 17)
    mu_col = (154, 154, 158) if dark else (102, 102, 102)
    card_bg = (30, 30, 34) if dark else (255, 255, 255)
    line_col = (50, 50, 54) if dark else (228, 228, 231)

    canvas = Image.new("RGBA", (width, height), bg_col + (255,))
    draw = ImageDraw.Draw(canvas, "RGBA")

    # Studio dot-grid background
    for y in range(24, height, 24):
        for x in range(24, width, 24):
            draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=dot_col + (255,))

    font_brand = _load_font(22, bold=True)
    font_sub = _load_font(16, bold=False)
    font_meta = _load_font(14, bold=False)
    font_badge = _load_font(14, bold=True)
    font_pill = _load_font(12, bold=True)
    font_cat = _load_font(13, bold=True)
    font_title = _load_font(15, bold=True)
    font_foot = _load_font(13, bold=False)
    font_foot_b = _load_font(13, bold=True)

    # Header brand mark + title
    draw.ellipse((pad_x + 10, 31, pad_x + 18, 39), fill=ac_col)
    draw.polygon([(pad_x + 14, 42), (pad_x + 3, 55), (pad_x + 25, 55)], outline=ac_col, width=3)
    draw.text((pad_x + 36, 33), "PoseWear", font=font_brand, fill=ink_col)
    brand_w = int(draw.textlength("PoseWear", font=font_brand))
    draw.text((pad_x + 48 + brand_w, 37), f"·  {title}", font=font_sub, fill=mu_col)

    date_stamp = date.today().strftime("%Y.%m.%d")
    meta_parts = [f"{n} 张", aspect_ratio if aspect_ratio != "auto" else "", date_stamp]
    meta_text = "  ·  ".join(p for p in meta_parts if p)
    meta_w = draw.textlength(meta_text, font=font_meta)
    draw.text((width - pad_x - meta_w, 39), meta_text, font=font_meta, fill=mu_col)

    # Cards
    for idx, (asset, pic) in enumerate(loaded):
        row = idx // cols
        col = idx % cols
        row_count = n - row * cols if row == rows - 1 else cols
        row_w = row_count * card_w + (row_count - 1) * gap
        start_x = (width - row_w) // 2
        x = start_x + col * (card_w + gap)
        y = head_h + row * (card_h + gap)

        col_meta = COLLECTIONS.get(asset.category, {})
        edge_rgb = _hex_to_rgb(col_meta.get("accent", "#849dbb"))
        cat_label = col_meta.get("board_label_zh") or col_meta.get("label_zh") or asset.category

        # Subtle soft drop shadow composited cleanly via alpha layer
        shadow_layer = Image.new("RGBA", (card_w + 36, card_h + 36), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow_layer)
        sdraw.rounded_rectangle(
            (18, 18, 18 + card_w, 18 + card_h),
            radius=18,
            fill=(0, 0, 0, 110 if dark else 26),
        )
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=9))
        canvas.alpha_composite(shadow_layer, (x - 18, y - 10))
        # Card body + soft blended accent border
        border_rgb = tuple(int(edge_rgb[c] * 0.55 + card_bg[c] * 0.45) for c in range(3))
        draw.rounded_rectangle(
            (x, y, x + card_w, y + card_h),
            radius=18,
            fill=card_bg + (255,),
            outline=border_rgb + (255,),
            width=2,
        )

        # Image box
        ix = x + pad_img
        iy = y + pad_img
        if asset.category == "depth":
            tile_bg = (20, 20, 20)
        elif asset.category == "pose":
            tile_bg = (244, 244, 244)
        else:
            tile_bg = (38, 38, 42) if dark else (243, 243, 245)

        tile = Image.new("RGBA", (img_w, img_h), tile_bg + (255,))
        if pic is not None:
            pad = 16 if asset.category == "pose" else 0
            aw, ah = img_w - pad * 2, img_h - pad * 2
            scale = min(aw / pic.width, ah / pic.height)
            dw, dh = max(1, int(pic.width * scale)), max(1, int(pic.height * scale))
            resized = pic.resize((dw, dh), Image.Resampling.LANCZOS)
            px = pad + (aw - dw) // 2
            py = pad + (ah - dh) // 2

            if asset.category == "pose":
                # Multiply pose sketch onto light canvas so white background blends seamlessly
                base_crop = tile.crop((px, py, px + dw, py + dh)).convert("RGB")
                white_fg = Image.new("RGB", (dw, dh), (255, 255, 255))
                white_fg.paste(resized.convert("RGB"), mask=resized.split()[3])
                multiplied = ImageChops.multiply(base_crop, white_fg).convert("RGBA")
                tile.paste(multiplied, (px, py))
            else:
                tile.alpha_composite(resized, (px, py))
        else:
            tdraw = ImageDraw.Draw(tile)
            tdraw.text((img_w // 2 - 20, img_h // 2 - 12), cat_label, font=font_title, fill=mu_col)

        canvas.paste(tile, (ix, iy), mask=_rounded_mask(img_w, img_h, 12))

        # Send-order badge (top-left) via alpha composite
        badge_layer = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(badge_layer)
        bdraw.rounded_rectangle((0, 0, 28, 28), radius=8, fill=(17, 17, 17, 215))
        num_str = str(idx + 1)
        nw = bdraw.textlength(num_str, font=font_badge)
        bdraw.text((14 - nw / 2, 5), num_str, font=font_badge, fill=(255, 255, 255, 255))
        canvas.alpha_composite(badge_layer, (ix + 10, iy + 10))

        # Camera angle pill (bottom-right) via alpha composite
        if asset.angle:
            pill_w = int(draw.textlength(asset.angle, font=font_pill)) + 18
            px0 = ix + img_w - pill_w - 10
            py0 = iy + img_h - 32
            pill_layer = Image.new("RGBA", (pill_w + 2, 24), (0, 0, 0, 0))
            pdraw = ImageDraw.Draw(pill_layer)
            pdraw.rounded_rectangle((0, 0, pill_w, 22), radius=11, fill=(17, 17, 17, 205))
            pdraw.text((9, 3), asset.angle, font=font_pill, fill=(255, 255, 255, 255))
            canvas.alpha_composite(pill_layer, (px0, py0))

        # Caption footer
        cy = iy + img_h + 15
        draw.ellipse((x + 16, cy + 4, x + 25, cy + 13), fill=edge_rgb + (255,))
        draw.text((x + 32, cy), f"{cat_label} · {asset.asset_id}", font=font_cat, fill=mu_col)
        clipped = _clip_text(draw, asset.label_zh, font_title, card_w - 36)
        draw.text((x + 18, cy + 22), clipped, font=font_title, fill=ink_col)

    # Footer separator & prompt snippet
    fy = height - foot_h + 24
    draw.line((pad_x, fy - 14, width - pad_x, fy - 14), fill=line_col, width=1)
    snippet = _clip_text(draw, prompt_text, font_foot, width - pad_x * 2 - 210)
    if snippet:
        draw.text((pad_x, fy + 2), snippet, font=font_foot, fill=mu_col)
    brand_url = "ShotCraft × PoseWear"
    bw = draw.textlength(brand_url, font=font_foot_b)
    draw.text((width - pad_x - bw, fy + 2), brand_url, font=font_foot_b, fill=mu_col)

    canvas.convert("RGB").save(output_path, format="PNG", optimize=True)
    return output_path


def _render_compact_grid(
    loaded: list[tuple[ReferenceAsset, Image.Image | None]],
    output_path: Path,
    *,
    cols: int,
    rows: int,
) -> Path:
    """Compact labeled grid collage optimized for direct multimodal reference input."""
    cell_w, cell_h = 384, 512
    gap = 12
    pad = 16
    width = pad * 2 + cols * cell_w + (cols - 1) * gap
    height = pad * 2 + rows * cell_h + (rows - 1) * gap

    canvas = Image.new("RGBA", (width, height), (255, 255, 255, 255))
    draw = ImageDraw.Draw(canvas, "RGBA")
    font = _load_font(18, bold=True)

    for idx, (asset, pic) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x = pad + c * (cell_w + gap)
        y = pad + r * (cell_h + gap)
        tile_bg = (20, 20, 20, 255) if asset.category == "depth" else (245, 245, 247, 255)
        draw.rectangle((x, y, x + cell_w, y + cell_h), fill=tile_bg)

        if pic is not None:
            scale = min(cell_w / pic.width, cell_h / pic.height)
            dw, dh = max(1, int(pic.width * scale)), max(1, int(pic.height * scale))
            resized = pic.resize((dw, dh), Image.Resampling.LANCZOS)
            canvas.alpha_composite(resized, (x + (cell_w - dw) // 2, y + (cell_h - dh) // 2))

        col_meta = COLLECTIONS.get(asset.category, {})
        cat_label = col_meta.get("board_label_zh") or col_meta.get("label_zh") or asset.category
        tag = f"图{idx + 1} · {cat_label}" + (f" ({asset.angle})" if asset.angle else "")
        tw = int(draw.textlength(tag, font=font)) + 18
        draw.rounded_rectangle((x + 10, y + 10, x + 10 + tw, y + 40), radius=8, fill=(17, 17, 17, 205))
        draw.text((x + 19, y + 13), tag, font=font, fill=(255, 255, 255, 255))

    canvas.convert("RGB").save(output_path, format="PNG", optimize=True)
    return output_path
