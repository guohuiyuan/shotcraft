"""Adapter for atuizz/posewear (12 reference libraries, local index, stdio MCP, and remote catalog).

Supports three modes:
- ``local_index``: Read locally built/cached PoseWear JSON catalogs & images with zero web requests.
- ``mcp``: Invoke a local clone of ``atuizz/posewear`` via ``node <repo>/mcp/server.mjs`` (stdio JSON-RPC).
- ``remote_catalog``: Mirror ``atuizz/posewear/scripts/catalog-source.mjs`` (discovering catalog manifests
  and SHA-256 verifying them, then caching them locally under ``cache_dir``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from shotcraft.models import ReferenceAsset

DEFAULT_BASE_URL = "https://posewear.pages.dev"
DEFAULT_ASSET_HOST = "https://pwimg.0vo.pro/"

# Single source of truth mirroring atuizz/posewear src/catalog.js & scripts/catalog-source.mjs
COLLECTIONS: dict[str, dict[str, Any]] = {
    "pose": {
        "prefix": "p:",
        "file": "poses",
        "label_zh": "姿势",
        "label_en": "Pose",
        "slot": "pose",
        "accent": "#849dbb",
        "names": ("姿势", "Poses", "ポーズ"),
    },
    "depth": {
        "prefix": "d:",
        "file": "depths",
        "label_zh": "深度姿势",
        "label_en": "Depth pose",
        "slot": "pose",
        "accent": "#9689ae",
        "names": ("深度姿势", "Depth poses", "深度ポーズ"),
    },
    "costume": {
        "prefix": "c:",
        "file": "costumes",
        "label_zh": "服装",
        "label_en": "Outfit",
        "slot": "garment",
        "accent": "#be929a",
        "names": ("服装", "Outfits", "衣装"),
    },
    "anime": {
        "prefix": "a:",
        "file": "anime",
        "label_zh": "动画服装",
        "label_en": "Anime outfit",
        "slot": "garment",
        "accent": "#b08fad",
        "names": ("动画服装", "Anime outfits", "アニメ衣装"),
    },
    "portrait": {
        "prefix": "r:",
        "file": "portraits",
        "label_zh": "人像",
        "label_en": "Portrait",
        "board_label_zh": "人物",
        "slot": "portrait",
        "accent": "#c49a82",
        "names": ("人像", "Portraits", "人物"),
    },
    "expr": {
        "prefix": "e:",
        "file": "expressions",
        "label_zh": "表情",
        "label_en": "Expression",
        "slot": "expr",
        "accent": "#a2778b",
        "names": ("表情", "Expressions", "表情"),
    },
    "hair": {
        "prefix": "h:",
        "file": "hair",
        "label_zh": "发型",
        "label_en": "Hairstyle",
        "role_en": "Hairstyle",
        "slot": "extra",
        "accent": "#968071",
        "names": ("发型", "Hairstyles", "髪型"),
    },
    "dyn": {
        "prefix": "y:",
        "file": "dynasties",
        "label_zh": "历代服饰",
        "label_en": "Historical dress",
        "slot": "garment",
        "accent": "#ab7870",
        "names": ("历代服饰", "Historical dress", "歴代衣装"),
    },
    "scene": {
        "prefix": "s:",
        "file": "scenes",
        "label_zh": "场景",
        "label_en": "Scene",
        "role_en": "Scene",
        "slot": "extra",
        "accent": "#88a48a",
        "names": ("场景", "Scenes", "背景"),
    },
    "light": {
        "prefix": "l:",
        "file": "lights",
        "label_zh": "光影",
        "label_en": "Lighting",
        "role_en": "Lighting",
        "slot": "extra",
        "accent": "#a2b6bf",
        "names": ("光影", "Lighting", "照明"),
    },
    "prop": {
        "prefix": "t:",
        "file": "props",
        "label_zh": "道具",
        "label_en": "Prop",
        "role_en": "Prop",
        "slot": "extra",
        "accent": "#739e9c",
        "names": ("道具", "Props", "小物"),
    },
    "furn": {
        "prefix": "f:",
        "file": "furniture",
        "label_zh": "家具",
        "label_en": "Furniture",
        "role_en": "Furniture",
        "slot": "extra",
        "accent": "#95928e",
        "names": ("家具", "Furniture", "家具"),
    },
}

CATEGORY_ALIASES: dict[str, str] = {
    "poses": "pose",
    "depth_pose": "depth",
    "depths": "depth",
    "costumes": "costume",
    "outfit": "costume",
    "portraits": "portrait",
    "expression": "expr",
    "expressions": "expr",
    "hairstyle": "hair",
    "dynasty": "dyn",
    "dynasties": "dyn",
    "scenes": "scene",
    "lighting": "light",
    "lights": "light",
    "props": "prop",
    "furniture": "furn",
}

PREFIX_TO_COLLECTION: dict[str, str] = {meta["prefix"][0]: cid for cid, meta in COLLECTIONS.items()}

STUDIO_STYLES: dict[str, tuple[str, str]] = {
    "keep": (
        "photorealistic, matching the original photo quality",
        "写实摄影质感，与原照片画质一致",
    ),
    "studio": (
        "clean high-end fashion studio, soft key light, seamless light-grey backdrop, editorial lookbook photo",
        "高端时尚影棚，柔和主光，浅灰无缝背景，杂志画册质感",
    ),
    "street": (
        "candid city street-style photo, natural daylight, shallow depth of field",
        "城市街拍抓拍，自然日光，浅景深",
    ),
    "ecom": (
        "e-commerce product-model photo, pure white background, even lighting, full body",
        "电商模特图，纯白背景，均匀布光，全身构图",
    ),
    "film": (
        "35mm film photograph, warm tones, subtle grain, golden hour light",
        "35mm 胶片摄影，暖色调，轻微颗粒，黄金时刻光线",
    ),
    "anime": (
        "high-quality anime illustration, clean line art, soft cel shading",
        "高质量动漫插画，干净线稿，柔和赛璐璐上色",
    ),
}

ANG_EN: dict[str, str] = {
    "正面": "front view",
    "斜侧": "three-quarter view",
    "侧面": "side profile",
    "俯拍": "high-angle shot looking down",
    "仰拍": "low-angle shot looking up",
    "背面": "back view",
    "下から": "low angle",
}


def normalize_collection(category: str) -> str:
    key = category.strip().lower()
    key = CATEGORY_ALIASES.get(key, key)
    if key not in COLLECTIONS:
        raise ValueError(f"Unknown PoseWear collection: {category!r}. Valid: {', '.join(COLLECTIONS)}")
    return key


@dataclass(slots=True)
class PoseWearConfig:
    mode: str = "remote_catalog"  # remote_catalog | local_index | mcp
    repo_path: Path | None = None
    index_dir: Path | None = None
    base_url: str = DEFAULT_BASE_URL
    asset_host: str = DEFAULT_ASSET_HOST
    cache_dir: Path = field(default_factory=lambda: Path(".cache/posewear"))
    allow_adult: bool = False
    timeout: float = 20.0


class _StdioMcpClient:
    """Minimal synchronous stdio JSON-RPC client for atuizz/posewear/mcp/server.mjs."""

    def __init__(self, repo_path: Path, catalog_url: str | None = None, allow_adult: bool = False) -> None:
        self.repo_path = repo_path
        self.server_script = repo_path / "mcp" / "server.mjs"
        if not self.server_script.exists():
            raise FileNotFoundError(f"PoseWear MCP server not found at {self.server_script}")
        env = os.environ.copy()
        if catalog_url:
            env["POSEWEAR_CATALOG_URL"] = catalog_url
        if allow_adult:
            env["POSEWEAR_ALLOW_ADULT"] = "1"
        self._proc = subprocess.Popen(
            ["node", str(self.server_script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(repo_path),
            env=env,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._req_id = 0
        self._initialize()

    def _send(self, payload: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._req_id += 1
        req_id = self._req_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        assert self._proc.stdout is not None
        while True:
            line = self._proc.stdout.readline()
            if not line:
                stderr = self._proc.stderr.read() if self._proc.stderr else ""
                raise RuntimeError(f"PoseWear MCP server terminated unexpectedly: {stderr.strip()}")
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"MCP error: {msg['error']}")
                return msg.get("result", {})

    def _initialize(self) -> None:
        self._call(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "shotcraft", "version": "0.1.0"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self._call("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            text = " ".join(c.get("text", "") for c in res.get("content", []))
            raise RuntimeError(f"MCP tool {name} failed: {text}")
        if "structuredContent" in res:
            return res["structuredContent"]
        text = "\n".join(c.get("text", "") for c in res.get("content", []))
        return json.loads(text)

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()


class PoseWearAdapter:
    """Retrieves PoseWear reference assets, resolves wbSel combos, and compiles Studio prompts."""

    def __init__(self, config: PoseWearConfig | None = None) -> None:
        self.config = config or PoseWearConfig()
        self._client = httpx.Client(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ShotCraft/0.1",
                "Referer": f"{self.config.base_url.rstrip('/')}/",
            },
            timeout=self.config.timeout,
            follow_redirects=True,
        )
        self._manifest: dict[str, Any] | None = None
        self._catalogs: dict[str, list[dict[str, Any]]] = {}
        self._mcp: _StdioMcpClient | None = None

    def close(self) -> None:
        self._client.close()
        if self._mcp is not None:
            self._mcp.close()
            self._mcp = None

    def __enter__(self) -> PoseWearAdapter:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Catalog loading (local_index / remote_catalog / mcp)
    # ------------------------------------------------------------------

    def _catalog_cache_dir(self) -> Path:
        path = self.config.cache_dir / "catalogs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _ensure_mcp(self) -> _StdioMcpClient:
        if self._mcp is None:
            if not self.config.repo_path:
                raise ValueError("repo_path is required when PoseWearConfig.mode == 'mcp'")
            catalog_url = self.config.base_url if self.config.base_url != DEFAULT_BASE_URL else None
            self._mcp = _StdioMcpClient(
                repo_path=Path(self.config.repo_path),
                catalog_url=catalog_url,
                allow_adult=self.config.allow_adult,
            )
        return self._mcp

    def _discover_remote_manifest(self) -> dict[str, Any]:
        if self._manifest is not None:
            return self._manifest

        manifest_cache = self._catalog_cache_dir() / "_manifest.json"
        if self.config.mode == "local_index" and manifest_cache.exists():
            self._manifest = json.loads(manifest_cache.read_text(encoding="utf-8"))
            return self._manifest

        base = self.config.base_url.rstrip("/") + "/"
        html = self._client.get(base).text
        app_match = re.search(r'<script\b[^>]*\bsrc=["\']((?:/assets/app\.[a-f0-9]+|/?app)\.js)["\']', html)
        if not app_match:
            raise RuntimeError(f"Could not find PoseWear app.js script on {base}")

        app_url = urljoin(base, app_match.group(1))
        app_js = self._client.get(app_url).text

        files: dict[str, dict[str, str | None]] = {}
        for match in re.finditer(r'["\']((?:/assets/)?([a-z]+)(?:\.([a-f0-9]+))?\.json)["\']', app_js):
            rel_path, name, digest = match.group(1), match.group(2), match.group(3)
            files[name] = {"url": urljoin(base, rel_path), "digest": digest}

        canonical_match = re.search(r'<link\b[^>]*rel="canonical"[^>]*href="([^"]+)"', html)
        site = urljoin(base, canonical_match.group(1)) if canonical_match else base
        ah_match = re.search(r"""\bconst AH=['"]([^'"]*)['"]""", app_js)
        asset_host = urljoin(site, ah_match.group(1)) if ah_match and ah_match.group(1) else self.config.asset_host

        self._manifest = {"site": site, "asset_host": asset_host, "files": files}
        manifest_cache.write_text(json.dumps(self._manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._manifest

    def _find_local_catalog_file(self, file_stem: str) -> Path | None:
        search_dirs: list[Path] = []
        if self.config.index_dir:
            search_dirs.extend([self.config.index_dir, self.config.index_dir / "assets"])
        if self.config.repo_path:
            repo = Path(self.config.repo_path)
            search_dirs.extend([repo / "dist" / "assets", repo / "dist", repo / "public" / "assets", repo / "assets"])
        search_dirs.append(self._catalog_cache_dir())

        for directory in search_dirs:
            if not directory.exists():
                continue
            exact = directory / f"{file_stem}.json"
            if exact.exists():
                return exact
            hashed = sorted(directory.glob(f"{file_stem}.*.json"))
            if hashed:
                return hashed[-1]
        return None

    def load_catalog(self, category: str) -> list[dict[str, Any]]:
        col = normalize_collection(category)
        if col in self._catalogs:
            return self._catalogs[col]

        file_stem = COLLECTIONS[col]["file"]

        if self.config.mode == "local_index":
            local_file = self._find_local_catalog_file(file_stem)
            if not local_file:
                raise FileNotFoundError(
                    f"Local catalog for {col!r} ({file_stem}.json) not found in "
                    f"index_dir={self.config.index_dir}, repo_path={self.config.repo_path}, or cache."
                )
            payload = json.loads(local_file.read_text(encoding="utf-8"))
        else:
            manifest = self._discover_remote_manifest()
            entry = manifest["files"].get(file_stem)
            if not entry:
                raise RuntimeError(f"Catalog {file_stem!r} missing from PoseWear manifest")
            digest = entry.get("digest") or ""
            cache_name = f"{file_stem}.{digest}.json" if digest else f"{file_stem}.json"
            cache_file = self._catalog_cache_dir() / cache_name
            if cache_file.exists():
                text = cache_file.read_text(encoding="utf-8")
            else:
                resp = self._client.get(entry["url"])
                resp.raise_for_status()
                text = resp.text
                if digest:
                    actual = hashlib.sha256(text.encode("utf-8")).hexdigest()[: len(digest)]
                    if actual != digest:
                        raise RuntimeError(f"Catalog fingerprint mismatch for {file_stem}: {actual} != {digest}")
                cache_file.write_text(text, encoding="utf-8")
            payload = json.loads(text)

        items = payload if isinstance(payload, list) else payload.get("items", [])
        visible = [item for item in items if self.config.allow_adult or not item.get("a")]
        self._catalogs[col] = visible
        return visible

    def sync_all_catalogs(self) -> dict[str, int]:
        """Download and cache all 12 PoseWear catalogs locally for offline reuse."""
        counts: dict[str, int] = {}
        for col in COLLECTIONS:
            counts[col] = len(self.load_catalog(col))
        return counts

    # ------------------------------------------------------------------
    # URL resolution & model conversion (mirrors src/references.js)
    # ------------------------------------------------------------------

    def _site_and_host(self) -> tuple[str, str]:
        if self._manifest:
            return self._manifest["site"], self._manifest["asset_host"]
        return self.config.base_url.rstrip("/") + "/", self.config.asset_host.rstrip("/") + "/"

    def _resolve_media_url(self, rel_or_abs: str, prefer_asset_host: bool = False) -> str:
        if not rel_or_abs:
            return ""
        if rel_or_abs.startswith(("http://", "https://")):
            return rel_or_abs
        site, asset_host = self._site_and_host()
        base = asset_host if prefer_asset_host else site
        return urljoin(base.rstrip("/") + "/", rel_or_abs.lstrip("/"))

    def _resolve_local_media(self, rel_path: str) -> str:
        if not rel_path or rel_path.startswith(("http://", "https://")):
            return ""
        roots: list[Path] = []
        if self.config.index_dir:
            roots.append(self.config.index_dir)
        if self.config.repo_path:
            roots.extend([Path(self.config.repo_path) / "dist", Path(self.config.repo_path)])
        for root in roots:
            candidate = root / rel_path.lstrip("/")
            if candidate.exists():
                return str(candidate)
        return ""

    def _item_to_asset(self, col: str, item: dict[str, Any], angle: int = 0) -> ReferenceAsset:
        angles = item.get("angles") or []
        angle_idx = max(0, min(angle, len(angles) - 1)) if angles else 0
        view = angles[angle_idx] if angles else None
        media = view or item

        # Match PoseWear references.js & board-export.js resolution order
        display = (media.get("i") or media.get("m")) if view else (media.get("m") or media.get("i"))
        if display:
            image_url = self._resolve_media_url(display, prefer_asset_host=False)
            local_path = self._resolve_local_media(display)
        else:
            fallback = media.get("o") or media.get("t") or ""
            image_url = self._resolve_media_url(fallback, prefer_asset_host=True)
            local_path = self._resolve_local_media(fallback)

        thumb_raw = media.get("t") or display or ""
        thumb_url = self._resolve_media_url(thumb_raw, prefer_asset_host=not thumb_raw.startswith("http"))

        title_zh = item.get("zh") if col in ("pose", "depth") else (item.get("ti") or item.get("zh") or item["id"])
        angle_zh = view.get("zh", "") if view else ""
        angle_en = view.get("en", "") if view else ""

        prompt_zh_parts = [item.get("zh"), item.get("line") if view else "", angle_zh]
        prompt_en_parts = [item.get("en"), item.get("lineEn") if view else "", angle_en]
        prompt_zh = "，".join(p for p in prompt_zh_parts if p)
        prompt_en = ", ".join(p for p in prompt_en_parts if p)

        return ReferenceAsset(
            category=col,
            asset_id=item["id"],
            label_zh=str(title_zh),
            prompt_en=prompt_en,
            prompt_zh=prompt_zh,
            angle=angle_zh,
            angle_en=angle_en,
            angle_index=angle_idx,
            image_url=image_url,
            thumb_url=thumb_url,
            local_path=local_path,
            source="posewear",
            raw_meta=item,
        )

    # ------------------------------------------------------------------
    # Public search / get / wbSel resolution
    # ------------------------------------------------------------------

    def get_item(self, category: str, asset_id: str, angle: int = 0) -> ReferenceAsset:
        col = normalize_collection(category)
        if self.config.mode == "mcp":
            mcp = self._ensure_mcp()
            res_zh = mcp.call_tool(
                "posewear_get_reference",
                {"collection": col, "id": asset_id, "angle": angle, "language": "zh"},
            )
            res_en = mcp.call_tool(
                "posewear_get_reference",
                {"collection": col, "id": asset_id, "angle": angle, "language": "en"},
            )
            angles = res_zh.get("angles") or []
            ang_obj = angles[angle] if angle < len(angles) else {}
            return ReferenceAsset(
                category=col,
                asset_id=asset_id,
                label_zh=res_zh.get("title", asset_id),
                prompt_zh=res_zh.get("prompt", ""),
                prompt_en=res_en.get("prompt", ""),
                angle=ang_obj.get("zh", ""),
                angle_en=ang_obj.get("en", ""),
                angle_index=angle,
                image_url=res_zh["image"]["url"],
                thumb_url=res_zh["image"]["url"],
                source="posewear-mcp",
                raw_meta={"mcp_zh": res_zh, "mcp_en": res_en},
            )

        for item in self.load_catalog(col):
            if item.get("id") == asset_id or item.get("no") == asset_id:
                return self._item_to_asset(col, item, angle=angle)
        raise KeyError(f"PoseWear asset not found: {col}/{asset_id}")

    def search(self, category: str, query: str = "", limit: int = 8) -> list[ReferenceAsset]:
        col = normalize_collection(category)
        if self.config.mode == "mcp":
            mcp = self._ensure_mcp()
            res = mcp.call_tool(
                "posewear_search_references",
                {"collection": col, "query": query, "limit": max(1, min(limit, 40))},
            )
            return [self.get_item(col, row["id"], angle=0) for row in res.get("items", [])[:limit]]

        terms = [t for t in query.strip().lower().split() if t]
        matches: list[tuple[int, dict[str, Any]]] = []
        col_names = COLLECTIONS[col]["names"]

        for item in self.load_catalog(col):
            names = [str(item.get(k)).lower() for k in ("id", "ti", "zh", "en", "ja") if item.get(k)]
            angle_terms = [
                str(v.get(k))
                for v in (item.get("angles") or [])
                for k in ("zh", "en", "ja")
                if v.get(k)
            ]
            fields = [
                *names,
                *(str(item.get(k) or "") for k in ("kw", "cat", "catEn", "catJa", "line", "lineEn", "lineJa", "no", "sec", "len", "st", "era", "emo", "int")),
                *col_names,
                *angle_terms,
            ]
            search_text = " ".join(fields).lower()
            if terms and not all(term in search_text for term in terms):
                continue

            words = set(re.split(r"[^\w\u4e00-\u9fff]+", " ".join(names)))
            score = 0
            for term in terms:
                if term in names:
                    score += 4
                elif term in words:
                    score += 2
                elif any(term in n for n in names):
                    score += 1
            matches.append((score, item))

        matches.sort(key=lambda pair: pair[0], reverse=True)
        return [self._item_to_asset(col, item, angle=0) for _, item in matches[:limit]]

    def resolve_key(self, key: str, angle: int = 0) -> ReferenceAsset:
        """Resolve a PoseWear Studio prefixed key like ``r:fd7ef8a491f`` or ``p:full_single_P065``."""
        if ":" not in key:
            raise ValueError(f"Expected prefixed PoseWear key like 'p:full_single_P065', got {key!r}")
        prefix, asset_id = key.split(":", 1)
        col = PREFIX_TO_COLLECTION.get(prefix)
        if not col:
            raise ValueError(f"Unknown PoseWear key prefix {prefix!r} in {key!r}")
        return self.get_item(col, asset_id, angle=angle)

    def resolve_wb_sel(self, wb_sel: dict[str, Any]) -> list[ReferenceAsset]:
        """Resolve a PoseWear ``localStorage.wbSel`` payload into ordered ``ReferenceAsset`` objects.

        Preserves PoseWear Studio send-order: portrait (r) -> garment (g) -> pose (p) -> expr (e) -> extra (x).
        """
        assets: list[ReferenceAsset] = []
        for slot in ("r", "g", "p", "e", "x"):
            entries = wb_sel.get(slot) or []
            for entry in entries:
                if isinstance(entry, str):
                    assets.append(self.resolve_key(entry, angle=0))
                elif isinstance(entry, (list, tuple)) and entry:
                    key = str(entry[0])
                    angle = int(entry[1]) if len(entry) > 1 else 0
                    assets.append(self.resolve_key(key, angle=angle))
                elif isinstance(entry, dict) and "k" in entry:
                    assets.append(self.resolve_key(str(entry["k"]), angle=int(entry.get("ai", 0))))
        return assets

    # ------------------------------------------------------------------
    # Topic-driven shoot pack curation
    # ------------------------------------------------------------------

    def _pick_first_matching(self, category: str, queries: list[str]) -> ReferenceAsset | None:
        for q in queries:
            hits = self.search(category, q, limit=5)
            if hits:
                return hits[0]
        hits = self.search(category, "", limit=1)
        return hits[0] if hits else None

    def curate_poses_for_costume(
        self,
        costume_desc: str,
        *,
        topic: str = "",
        shot_count: int = 6,
    ) -> list[ReferenceAsset]:
        """Select varied solo poses tailored to the garment silhouette, length, and mood."""
        text = f"{costume_desc} {topic}".lower()

        # Classify outfit silhouette & style so poses flatter the garment and avoid awkward pairings
        if any(k in text for k in ("汉服", "古风", "古装", "旗袍", "新中式", "马面裙", "披帛", "长袍")):
            preferred_queries = ["站姿 回头", "站姿 抚发", "站姿 对立", "坐姿 扭转", "别到耳后", "站姿 秀发", "托下巴", "手放颈间"]
            avoid_keywords = ("开腿", "蹲", "鸭子坐", "辣妹", "猫爪", "比心", "剪刀手", "怪兽爪", "躺卧")
        elif any(k in text for k in ("短裙", "短裤", "黑丝", "连裤袜", "丝袜", "高跟", "粗跟短靴", "包臀", "迷你")):
            preferred_queries = ["站姿 对立", "坐姿 扭转", "站姿 越肩回眸", "别到耳后", "托下巴", "手放颈间", "站姿 撩发", "坐姿 单膝", "站姿 叉腰"]
            avoid_keywords = ("开腿", "踮脚蹲", "蹲姿", "鸭子坐", "跪立", "躺卧", "双腿悬空")
        elif any(k in text for k in ("西装", "风衣", "大衣", "衬衫", "通勤", "职场", "御姐", "清冷", "针织", "法式")):
            preferred_queries = ["站姿 对立", "站姿 越肩回眸", "坐姿 扭转", "站姿 手放颈间", "别到耳后", "站姿 撩发", "托下巴", "站姿 叉腰", "侧坐"]
            avoid_keywords = ("辣妹", "猫爪", "兔耳", "怪兽爪", "敬礼", "剪刀手", "开腿", "躺卧", "鸭子坐", "蹲", "跪立")
        elif any(k in text for k in ("连衣裙", "长裙", "半身裙", "雪纺", "蕾丝", "礼服", "纱裙")):
            preferred_queries = ["站姿 越肩回眸", "站姿 撩发", "站姿 对立", "坐姿 扭转", "别到耳后", "托下巴", "站姿 秀发", "侧坐", "手放颈间"]
            avoid_keywords = ("开腿", "踮脚蹲", "蹲姿", "鸭子坐", "躺卧")
        elif any(k in text for k in ("牛仔", "运动", "卫衣", "T恤", "短袖", "运动鞋", "球鞋", "街头", "甜酷", "休闲")):
            preferred_queries = ["站姿 对立", "站姿 越肩回眸", "蹲姿 回头", "坐姿 单膝", "剪刀手", "手指取景框", "站姿 叉腰", "别到耳后", "托下巴"]
            avoid_keywords = ("躺卧", "双腿悬空")
        else:
            preferred_queries = ["站姿 对立", "坐姿 扭转", "站姿 越肩回眸", "别到耳后", "托下巴", "手放颈间", "站姿 撩发", "坐姿 单膝", "站姿 叉腰"]
            avoid_keywords = ("躺卧", "开腿", "双腿悬空")

        poses: list[ReferenceAsset] = []
        seen_ids: set[str] = set()

        def _is_acceptable(candidate: ReferenceAsset) -> bool:
            line = str(candidate.raw_meta.get("line", ""))
            if "双人" in line or "2人" in line:
                return False
            label = f"{candidate.label_zh} {candidate.raw_meta.get('cat', '')}"
            if any(bad in label for bad in avoid_keywords):
                return False
            return candidate.asset_id not in seen_ids

        for q in preferred_queries:
            if len(poses) >= shot_count:
                break
            for candidate in self.search("pose", q, limit=12):
                if _is_acceptable(candidate):
                    seen_ids.add(candidate.asset_id)
                    poses.append(candidate)
                    break

        if len(poses) < shot_count:
            for candidate in self.search("pose", "", limit=shot_count * 6):
                if _is_acceptable(candidate):
                    seen_ids.add(candidate.asset_id)
                    poses.append(candidate)
                    if len(poses) >= shot_count:
                        break

        return poses[:shot_count]

    def curate_shoot_pack(self, topic: str, shot_count: int = 6) -> tuple[list[ReferenceAsset], list[ReferenceAsset]]:
        """Select 1 locked base set (portrait/costume/hair/scene/light) + N outfit-matched varied poses."""
        t = topic.lower()

        # Heuristic keyword mapping from Chinese/English photography topic to PoseWear catalogs
        portrait_queries = ["长发 正脸", "正脸"]
        if any(k in t for k in ("短发", "利落", "清冷", "御姐")):
            portrait_queries = ["长发 黑发 正脸", "黑发 正脸", "正脸"]

        costume_queries = ["连衣裙", "衬衫", "大衣"]
        if any(k in t for k in ("清冷", "御姐", "法式", "复古")):
            costume_queries = ["黑色 连衣裙", "大衣", "针织", "连衣裙"]
        elif any(k in t for k in ("夏日", "清新", "日系", "海边")):
            costume_queries = ["夏季 连衣裙", "白 衬衫", "连衣裙"]

        hair_queries = ["长发", "黑发", "微卷"]
        if any(k in t for k in ("短发", "波波")):
            hair_queries = ["短发", "长发"]

        scene_queries = ["庭院", "窗", "客厅", "室内"]
        if any(k in t for k in ("海", "海边", "海岸")):
            scene_queries = ["海岸", "海", "街道"]
        elif any(k in t for k in ("街", "城市", "咖啡")):
            scene_queries = ["咖啡", "街道", "客厅"]
        elif any(k in t for k in ("庭院", "花园", "窗边")):
            scene_queries = ["庭院", "花园", "客厅"]

        light_queries = ["阴天", "窗光", "柔光", "自然"]
        if any(k in t for k in ("阴天", "窗边", "清冷")):
            light_queries = ["窗", "阴", "蓝调", "柔"]
        elif any(k in t for k in ("夕阳", "黄昏", "日落", "暖")):
            light_queries = ["黄昏", "日落", "黄金"]
        elif any(k in t for k in ("夜", "霓虹", "蓝调")):
            light_queries = ["夜", "蓝调"]

        locked: list[ReferenceAsset] = []
        costume_desc = ""
        for cat, queries in (
            ("portrait", portrait_queries),
            ("costume", costume_queries),
            ("hair", hair_queries),
            ("scene", scene_queries),
            ("light", light_queries),
        ):
            picked = self._pick_first_matching(cat, queries)
            if picked:
                locked.append(picked)
                if cat == "costume":
                    costume_desc = f"{picked.label_zh} {picked.prompt_zh}"

        poses = self.curate_poses_for_costume(costume_desc, topic=topic, shot_count=shot_count)
        return locked, poses


# ----------------------------------------------------------------------
# PoseWear Studio exact prompt compiler (mirrors src/studio.js + references.js)
# ----------------------------------------------------------------------


def _pose_desc(asset: ReferenceAsset, en: bool) -> str:
    raw = asset.raw_meta
    line = str(raw.get("line") or "")
    line_en = str(raw.get("lineEn") or "")
    is_two_person = bool(re.search(r"2人|双人", line))
    if en:
        ang = ANG_EN.get(asset.angle, asset.angle_en or asset.angle or "front view")
        base_en = str(raw.get("en") or asset.prompt_en or asset.label_zh)
        suffix = " — a two-person pose: match the number of people and their relative positions" if is_two_person else ""
        meta = ", ".join(p for p in (line_en, ang) if p)
        return f"{base_en} ({meta}){suffix}" if meta else f"{base_en}{suffix}"
    base_zh = str(raw.get("zh") or asset.label_zh)
    ang_zh = asset.angle or "正面"
    meta = "，".join(p for p in (line, ang_zh) if p)
    suffix = "——双人姿势，人数与相对位置需与参考图一致" if is_two_person else ""
    return f"{base_zh}（{meta}）{suffix}" if meta else f"{base_zh}{suffix}"


def order_assets_for_studio(assets: list[ReferenceAsset]) -> list[ReferenceAsset]:
    """Order assets into PoseWear Studio's canonical send-order: portrait -> garment -> pose -> expr -> extra."""
    slot_rank = {"portrait": 0, "garment": 1, "pose": 2, "expr": 3, "extra": 4}
    return sorted(
        assets,
        key=lambda a: slot_rank.get(COLLECTIONS.get(a.category, {}).get("slot", "extra"), 4),
    )


def compose_posewear_prompt(
    assets: list[ReferenceAsset],
    *,
    lang: str = "zh",
    style: str = "keep",
    mode: str = "tryon",
    keep_bg: bool = True,
    extra: str = "",
) -> str:
    """Compile a PoseWear Studio prompt matching ``studio.js::compose``."""
    assets = order_assets_for_studio(assets)
    en = lang == "en"
    style_en, style_zh = STUDIO_STYLES.get(style, STUDIO_STYLES["keep"])

    persons = [a for a in assets if COLLECTIONS.get(a.category, {}).get("slot") == "portrait"]
    garments = [a for a in assets if COLLECTIONS.get(a.category, {}).get("slot") == "garment"]
    poses = [a for a in assets if COLLECTIONS.get(a.category, {}).get("slot") == "pose"]
    exprs = [a for a in assets if COLLECTIONS.get(a.category, {}).get("slot") == "expr"]
    extras = [a for a in assets if COLLECTIONS.get(a.category, {}).get("slot") == "extra"]

    seq = 0

    def range_label(count: int) -> str | None:
        nonlocal seq
        if not count:
            return None
        start = seq + 1
        end = seq + count
        seq = end
        if start == end:
            return f"image {start}" if en else f"第 {start} 张"
        return f"images {start}–{end}" if en else f"第 {start}–{end} 张"

    r_p = range_label(len(persons))
    r_g = range_label(len(garments))
    pose_labels = [(a, range_label(1) or "") for a in poses]
    r_e = range_label(len(exprs))

    material_lines: list[str] = []
    for a in extras:
        col_meta = COLLECTIONS[a.category]
        role = col_meta.get("role_en", col_meta["label_en"]) if en else col_meta["label_zh"]
        desc = a.prompt_en if en else a.prompt_zh
        lbl = range_label(1)
        if en:
            material_lines.append(f"{role} ({lbl}): {desc or a.label_zh}")
        else:
            material_lines.append(f"{role}（{lbl}）：{desc or a.label_zh}")

    if not (persons or garments or poses or exprs):
        if extra:
            material_lines.append(extra)
        return "\n".join(material_lines)

    tryon = bool(persons and garments and mode == "tryon")
    has_scene_or_light = any(a.category in ("scene", "light") for a in extras)
    keep_background = tryon and keep_bg and not has_scene_or_light
    has_hair_ref = any(a.category == "hair" for a in extras)

    lines: list[str] = []
    if en:
        if persons:
            g_part = (
                f"; {r_g} {'show' if len(garments) > 1 else 'shows'} the outfit"
                f"{' pieces (top and bottom)' if len(garments) > 1 else ''} on an invisible mannequin"
                if garments
                else ""
            )
            lines.append(
                f"Fashion {'virtual try-on' if tryon else 'image generation'} using reference images. "
                f"{r_p} {'show' if len(persons) > 1 else 'shows'} the person (same individual){g_part}."
            )
        else:
            g_part = f" {r_g} {'show' if len(garments) > 1 else 'shows'} the outfit on an invisible mannequin." if garments else ""
            lines.append(f"Fashion image generation from reference images.{g_part}")

        if persons:
            lines.append(
                f"Subject: the person from the photo. Preserve their face, identity, "
                f"{'' if has_hair_ref else 'hairstyle, '}skin tone and body proportions exactly; "
                f"they must stay recognisably the same adult."
            )
        else:
            lines.append("Subject: an adult East Asian woman in her mid-20s, natural makeup, slim build. Always an adult with adult proportions.")

        if garments:
            g_descs = [re.sub(r"^[^,]*outfit,\s*", "", str(g.raw_meta.get("en") or g.prompt_en)) for g in garments]
            g_text = ": " + "; ".join(d for d in g_descs if d) if any(g_descs) else ""
            lines.append(
                f"Outfit: dress the subject in the complete outfit from {r_g}, reproducing every garment faithfully — "
                f"cut, color, fabric, pattern, layering, shoes and accessories{g_text}. "
                f"Replace the original clothing entirely. Never draw the mannequin or a blank body."
            )

        if pose_labels:
            details = []
            for p_asset, p_lbl in pose_labels:
                kind = "depth map" if p_asset.category == "depth" else "pose sketch"
                details.append(f"{p_lbl} ({kind}): {_pose_desc(p_asset, True)}")
            guides = []
            if any(p.category == "pose" for p in poses):
                guides.append("Use the sketch for body posture, weight and limb placement. Omit its guide lines.")
            if any(p.category == "depth" for p in poses):
                guides.append("Use the depth map for near/far relationships and occlusion. Render natural colors and lighting.")
            lines.append("Pose: " + "; ".join(details) + ". " + " ".join(guides))
        elif persons:
            lines.append("Pose: keep the original pose, framing and camera angle.")

        if exprs:
            e_desc = str(exprs[0].raw_meta.get("en") or exprs[0].prompt_en or exprs[0].label_zh)
            keep_face = " Preserve the facial features and identity from the person photo." if persons else ""
            lines.append(f"Expression: {r_e} shows the target expression ({e_desc}). Transfer the expression only.{keep_face}")

        lines.extend(material_lines)
        bg_part = "keep the original background and lighting of the photo; " if keep_background else ""
        drape_part = " Natural fabric drape with realistic folds and shadows." if garments else ""
        lines.append(f"Look: {bg_part}{style_en}.{drape_part} High detail. No text, no watermark, no borders.")
        if extra:
            lines.append(f"Additional: {extra}")
    else:
        if persons:
            g_part = (
                f"；{r_g}是放在隐形人台上的服装{'（上装与下装）' if len(garments) > 1 else ''}"
                if garments
                else ""
            )
            lines.append(f"时尚{'虚拟试穿' if tryon else '生图'}，使用参考图。{r_p}是人物照片（同一人）{g_part}。")
        else:
            g_part = f"{r_g}是放在隐形人台上的服装。" if garments else ""
            lines.append(f"根据参考图进行时尚生图。{g_part}")

        if persons:
            lines.append(
                f"人物：照片中的人。严格保留其面部、身份特征、{'' if has_hair_ref else '发型、'}"
                f"肤色与身材比例，必须一眼认出是同一位成年人。"
            )
        else:
            lines.append("人物：一位二十多岁的成年东亚女性，自然淡妆，身材纤细。始终为成年人比例。")

        if garments:
            g_descs = [re.sub(r"[。.]$", "", str(g.raw_meta.get("zh") or g.prompt_zh or g.label_zh)) for g in garments]
            g_text = "：" + "；".join(d for d in g_descs if d) if any(g_descs) else ""
            lines.append(
                f"服装：为人物换上{r_g}中的整套服装，准确还原版型、颜色、面料、图案、叠穿、鞋袜与配饰{g_text}。"
                f"完全替换原有衣物，不要画出人台或空白身体。"
            )

        if pose_labels:
            details = []
            for p_asset, p_lbl in pose_labels:
                kind = "深度图" if p_asset.category == "depth" else "姿势线稿"
                details.append(f"{p_lbl}（{kind}）：{_pose_desc(p_asset, False)}")
            guides = []
            if any(p.category == "pose" for p in poses):
                guides.append("按线稿还原身体姿态、重心和四肢位置，省略辅助线。")
            if any(p.category == "depth" for p in poses):
                guides.append("按深度图还原肢体前后关系和遮挡，成图使用自然色彩与光照。")
            lines.append("姿势：" + "；".join(details) + "。" + "".join(guides))
        elif persons:
            lines.append("姿势：保持原照片的姿势、构图和拍摄角度。")

        if exprs:
            e_desc = str(exprs[0].raw_meta.get("zh") or exprs[0].prompt_zh or exprs[0].label_zh)
            keep_face = "保留人物照片中的五官、脸型和身份。" if persons else ""
            lines.append(f"表情：{r_e} 展示目标表情（{e_desc}）。只迁移神态。{keep_face}")

        lines.extend(material_lines)
        bg_part = "保留原照片的背景与光线；" if keep_background else ""
        drape_part = "衣物垂坠自然，褶皱阴影真实。" if garments else ""
        lines.append(f"画面：{bg_part}{style_zh}。{drape_part}高细节。不要文字、水印或边框。")
        if extra:
            lines.append(f"补充：{extra}")

    return "\n".join(lines)


def format_posewear_brief(assets: list[ReferenceAsset], prompt: str, lang: str = "zh") -> str:
    """Format a copy-ready brief with numbered reference URLs (mirrors src/references.js::formatBrief)."""
    en = lang == "en"
    lines = [prompt, "", "Reference images" if en else "参考图"]
    for idx, asset in enumerate(assets, start=1):
        col = COLLECTIONS.get(asset.category, {})
        cat_label = col.get("label_en", asset.category) if en else col.get("label_zh", asset.category)
        name = asset.asset_id if en else asset.label_zh
        ang = asset.angle_en if en else asset.angle
        label = " · ".join(p for p in (cat_label, name, ang) if p)
        slot = f"Image {idx}" if en else f"图 {idx}"
        ref_loc = asset.local_path or asset.image_url or asset.thumb_url
        lines.append(f"- {slot} · {label} — {ref_loc}")
    return "\n".join(lines)
