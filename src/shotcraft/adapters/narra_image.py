"""Adapter for ShirahaTobisa/narra-image instances and OpenAI-compatible image generation APIs."""

from __future__ import annotations

import base64
import mimetypes
import os
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from PIL import Image


@dataclass(slots=True)
class ImageGenConfig:
    backend: str = "narra_web"  # narra_web | openai_compatible
    base_url: str = "https://draw.aliya.moe"
    session_cookie: str = ""  # e.g. "narra_session=..." (prefer env NARRA_SESSION_COOKIE)
    api_key: str = ""  # for openai_compatible backend
    model: str = "gpt-image-2.5-sunburst"
    fallback_model: str = "gpt-image-2.6-sunburst"
    provider_mode: str = "built_in"
    channel_id: str = ""
    size: str = "auto"
    quality: str = "auto"
    aspect_ratio: str = ""
    output_format: str = "png"
    moderation: str = "auto"
    poll_interval: float = 2.5
    timeout_seconds: float = 180.0


@dataclass(slots=True)
class GenerationResult:
    job_id: str
    status: str
    model: str
    output_path: Path
    image_url: str = ""
    duration_ms: int | None = None
    credits_spent: int | None = None
    actual_size: str = ""
    raw_generation: dict[str, Any] | None = None


def _normalize_cookie(raw_cookie: str) -> str:
    value = raw_cookie.strip()
    if not value:
        return ""
    if value.lower().startswith("cookie:"):
        value = value.split(":", 1)[1].strip()
    if "=" not in value:
        return f"narra_session={value}"
    return value


def _prepare_image_bytes(path_or_url: str, client: httpx.Client) -> tuple[str, bytes, str]:
    """Load a local path or URL and normalize to clean image bytes (filename, bytes, mime)."""
    if path_or_url.startswith(("http://", "https://")):
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ShotCraft/0.1"}
        if "posewear.pages.dev" in path_or_url or "pwimg.0vo.pro" in path_or_url:
            headers["Referer"] = "https://posewear.pages.dev/"
        resp = client.get(path_or_url, headers=headers)
        resp.raise_for_status()
        raw = resp.content
        stem = Path(path_or_url.split("?")[0]).stem or "ref"
        suffix = Path(path_or_url.split("?")[0]).suffix.lower()
    else:
        p = Path(path_or_url)
        raw = p.read_bytes()
        stem = p.stem or "ref"
        suffix = p.suffix.lower()

    # Convert non-standard formats or .webp to PNG so upstream vision/image models accept every ref cleanly
    if suffix in (".png", ".jpg", ".jpeg"):
        mime = "image/png" if suffix == ".png" else "image/jpeg"
        return f"{stem}{suffix}", raw, mime

    img = Image.open(BytesIO(raw))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return f"{stem}.png", buf.getvalue(), "image/png"


def load_dotenv(env_path: Path | None = None) -> None:
    """Load KEY=VALUE pairs from local .env into os.environ without overriding existing env vars."""
    candidates = [env_path] if env_path else [Path.cwd() / ".env", Path(__file__).resolve().parents[3] / ".env"]
    for path in candidates:
        if path and path.exists():
            for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
            break


class NarraImageAdapter:
    """Generates photorealistic portrait demo shots via Narra-Image or OpenAI-compatible APIs."""

    def __init__(self, config: ImageGenConfig | None = None) -> None:
        load_dotenv()
        self.config = config or ImageGenConfig()
        if not self.config.session_cookie:
            self.config.session_cookie = os.environ.get("NARRA_SESSION_COOKIE", "")
        if not self.config.api_key:
            self.config.api_key = os.environ.get("IMAGE_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
        if self.config.backend == "narra_web":
            if os.environ.get("NARRA_BASE_URL") and self.config.base_url == "https://draw.aliya.moe":
                self.config.base_url = os.environ["NARRA_BASE_URL"]
            if os.environ.get("NARRA_MODEL") and self.config.model == "gpt-image-2.5-sunburst":
                self.config.model = os.environ["NARRA_MODEL"]
            if os.environ.get("NARRA_FALLBACK_MODEL"):
                self.config.fallback_model = os.environ["NARRA_FALLBACK_MODEL"]

    def _build_narra_client(self) -> httpx.Client:
        base = self.config.base_url.rstrip("/")
        cookie = _normalize_cookie(self.config.session_cookie)
        if not cookie:
            raise ValueError("Narra-Image session cookie is required (set config.session_cookie or NARRA_SESSION_COOKIE).")
        return httpx.Client(
            base_url=base,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/134.0.0.0 Safari/537.36",
                "Cookie": cookie,
                "Origin": base,
                "Referer": f"{base}/create",
            },
            timeout=60.0,
            follow_redirects=True,
        )

    def check_account(self) -> dict[str, Any]:
        """Verify Narra-Image cookie and return current user & credit balance."""
        with self._build_narra_client() as client:
            resp = client.get("/api/me")
            resp.raise_for_status()
            return resp.json().get("data", {})

    def generate_shot(
        self,
        prompt: str,
        reference_images: list[str],
        output_path: Path,
    ) -> GenerationResult:
        """Submit a generation job, wait for completion, and save the generated image to output_path."""
        if self.config.backend == "openai_compatible":
            return self._generate_openai_compatible(prompt, reference_images, output_path)
        return self._generate_narra_web(prompt, reference_images, output_path)

    def _generate_narra_web(
        self,
        prompt: str,
        reference_images: list[str],
        output_path: Path,
    ) -> GenerationResult:
        models_to_try = [self.config.model]
        if self.config.fallback_model and self.config.fallback_model != self.config.model:
            models_to_try.append(self.config.fallback_model)

        last_exc: Exception | None = None
        for idx_m, model_name in enumerate(models_to_try):
            # Retry transient server rate-limit (429) or temporary moderation hiccups on the SAME model first
            for transient_try in range(1, 4):
                try:
                    return self._generate_narra_web_once(prompt, reference_images, output_path, model_name=model_name)
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc)
                    is_transient = (
                        "(429)" in msg
                        or "请求太频繁" in msg
                        or "内容审核暂时无法完成" in msg
                        or "稍后再试" in msg
                        or "Timed out" in msg
                    )
                    if is_transient and transient_try < 3:
                        time.sleep(28 * transient_try)
                        continue
                    break
            if idx_m + 1 < len(models_to_try):
                time.sleep(15)
        assert last_exc is not None
        raise last_exc

    def _generate_narra_web_once(
        self,
        prompt: str,
        reference_images: list[str],
        output_path: Path,
        *,
        model_name: str,
    ) -> GenerationResult:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        has_refs = bool(reference_images)

        with self._build_narra_client() as client:
            if has_refs:
                data_fields: dict[str, str] = {
                    "prompt": prompt,
                    "model": model_name,
                    "providerMode": self.config.provider_mode,
                    "generationType": "image_to_image",
                    "size": self.config.size,
                    "quality": self.config.quality,
                    "outputFormat": self.config.output_format,
                    "moderation": self.config.moderation,
                }
                if self.config.channel_id:
                    data_fields["channelId"] = self.config.channel_id
                if self.config.aspect_ratio:
                    data_fields["aspectRatio"] = self.config.aspect_ratio

                files_payload: list[tuple[str, tuple[str, bytes, str]]] = []
                with httpx.Client(timeout=30.0, follow_redirects=True) as fetch_client:
                    for idx, ref in enumerate(reference_images[:16], start=1):
                        fname, content, mime = _prepare_image_bytes(ref, fetch_client)
                        files_payload.append(("referenceImages", (f"{idx:02d}_{fname}", content, mime)))

                submit_resp = client.post("/api/generate", data=data_fields, files=files_payload)
            else:
                json_payload: dict[str, Any] = {
                    "prompt": prompt,
                    "model": model_name,
                    "providerMode": self.config.provider_mode,
                    "generationType": "text_to_image",
                    "count": 1,
                    "size": self.config.size,
                    "quality": self.config.quality,
                    "outputFormat": self.config.output_format,
                    "moderation": self.config.moderation,
                }
                if self.config.channel_id:
                    json_payload["channelId"] = self.config.channel_id
                if self.config.aspect_ratio:
                    json_payload["aspectRatio"] = self.config.aspect_ratio
                submit_resp = client.post("/api/generate", json=json_payload)

            if submit_resp.status_code >= 400:
                raise RuntimeError(
                    f"Narra-Image /api/generate failed ({submit_resp.status_code}): {submit_resp.text[:500]}"
                )

            submit_json = submit_resp.json()
            gen = (submit_json.get("data") or {}).get("generation") or submit_json.get("generation") or {}
            job_id = str(gen.get("id") or "")
            if not job_id:
                raise RuntimeError(f"Unexpected /api/generate response (missing job id): {submit_json}")

            deadline = time.monotonic() + self.config.timeout_seconds
            while gen.get("status") not in ("succeeded", "failed", "cancelled"):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for Narra-Image job {job_id} (last status={gen.get('status')})")
                time.sleep(self.config.poll_interval)
                poll_resp = client.get(f"/api/me/generations/{job_id}")
                poll_resp.raise_for_status()
                gen = (poll_resp.json().get("data") or {}).get("generation") or {}

            status = str(gen.get("status") or "")
            if status != "succeeded":
                err_code = gen.get("errorCode") or ""
                err_msg = gen.get("errorMessage") or "unknown error"
                raise RuntimeError(f"Narra-Image job {job_id} ended with status={status}: [{err_code}] {err_msg}")

            images = gen.get("images") or []
            if not images or not images[0].get("url"):
                raise RuntimeError(f"Narra-Image job {job_id} succeeded but returned no image URL: {gen}")

            raw_url = str(images[0]["url"])
            full_url = urljoin(self.config.base_url.rstrip("/") + "/", raw_url)
            img_resp = client.get(full_url)
            img_resp.raise_for_status()
            output_path.write_bytes(img_resp.content)

            return GenerationResult(
                job_id=job_id,
                status=status,
                model=str(gen.get("model") or self.config.model),
                output_path=output_path,
                image_url=full_url,
                duration_ms=gen.get("durationMs"),
                credits_spent=gen.get("creditsSpent"),
                actual_size=str(images[0].get("actualSize") or ""),
                raw_generation=gen,
            )

    def _generate_openai_compatible(
        self,
        prompt: str,
        reference_images: list[str],
        output_path: Path,
    ) -> GenerationResult:
        if not self.config.api_key:
            raise ValueError("API key is required for openai_compatible backend (set config.api_key or OPENAI_API_KEY).")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        base = self.config.base_url.rstrip("/")

        with httpx.Client(
            headers={"Authorization": f"Bearer {self.config.api_key}"},
            timeout=self.config.timeout_seconds,
            follow_redirects=True,
        ) as client:
            if reference_images:
                files_payload: list[tuple[str, tuple[str, bytes, str]]] = []
                for idx, ref in enumerate(reference_images[:16], start=1):
                    fname, content, mime = _prepare_image_bytes(ref, client)
                    files_payload.append(("image[]", (f"{idx:02d}_{fname}", content, mime)))
                data = {
                    "model": self.config.model,
                    "prompt": prompt,
                    "size": self.config.size,
                    "quality": self.config.quality,
                }
                resp = client.post(f"{base}/images/edits", data=data, files=files_payload)
            else:
                resp = client.post(
                    f"{base}/images/generations",
                    json={
                        "model": self.config.model,
                        "prompt": prompt,
                        "size": self.config.size,
                        "quality": self.config.quality,
                    },
                )
            resp.raise_for_status()
            payload = resp.json()
            item = (payload.get("data") or [{}])[0]
            if item.get("b64_json"):
                output_path.write_bytes(base64.b64decode(item["b64_json"]))
                img_url = ""
            elif item.get("url"):
                img_url = item["url"]
                dl = client.get(img_url)
                dl.raise_for_status()
                output_path.write_bytes(dl.content)
            else:
                raise RuntimeError(f"Unexpected OpenAI-compatible image response: {payload}")

            return GenerationResult(
                job_id=str(payload.get("created") or ""),
                status="succeeded",
                model=self.config.model,
                output_path=output_path,
                image_url=img_url,
                raw_generation=payload,
            )
