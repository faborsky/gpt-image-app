"""Configuration module for the GPT Image CLI (OpenAI GPT Image models).

Uses an aspect-ratio + resolution vocabulary (-a / -r) rather than raw pixel sizes;
every current model (gpt-image-2, 2.5, 2.6) accepts arbitrary WxH within the same
constraints, so one mapping serves them all.
"""

from __future__ import annotations

import math
import os
from enum import StrEnum
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# API Configuration
OPENAI_API_KEY_ENV = "OPENAI_API_KEY"

# Image generation model. Default = GPT-Image-2.6 Sunburst ("detailed visual work"),
# which OpenAI recommends for new integrations. Flare is the "fast iteration" sibling.
# gpt-image-1 / 1.5 / 1-mini are shut down — the API answers "The model '…' does not
# exist" (verified live 2026-12-07), so they are no longer offered.
MODEL_NAME = "gpt-image-2.6-sunburst"
# Vision model used by the `describe` command for image analysis. gpt-5 (2025-08) is
# superseded; gpt-5.4-mini is the cheap current vision model ($0.75/$4.50 per 1M).
DESCRIBE_MODEL_NAME = "gpt-5.4-mini"

# Per-1M-token prices (USD), source: https://developers.openai.com/api/docs/pricing
# (verified 2026-12-07). Images are billed as tokens: input (text + any reference
# image) plus image output tokens. All current models share the same rates; they
# differ in how many tokens they spend at the same quality setting.
MODEL_PRICING: dict[str, dict[str, float]] = {
    "gpt-image-2.6-sunburst": {"in": 8.0, "out": 30.0},
    "gpt-image-2.6-flare": {"in": 8.0, "out": 30.0},
    "gpt-image-2.5-sunburst": {"in": 8.0, "out": 30.0},
    "gpt-image-2.5-flare": {"in": 8.0, "out": 30.0},
    "gpt-image-2": {"in": 8.0, "out": 30.0},
}

# Per-image prices at 1024x1024, used only when the API returns no usage data.
# gpt-image-2 figures are the official ones from the image generation guide. OpenAI
# publishes no per-image table for 2.5 / 2.6 (only an interactive calculator), so they
# reuse the gpt-image-2 figures as a rough proxy — the label says "estimate".
# Source: https://developers.openai.com/api/docs/guides/image-generation
_GPT_IMAGE_2_PER_IMAGE = {"low": 0.006, "medium": 0.053, "high": 0.211}
FALLBACK_COST: dict[str, dict[str, float]] = {
    m: dict(_GPT_IMAGE_2_PER_IMAGE) for m in MODEL_PRICING
}

VALID_MODELS: set[str] = set(MODEL_PRICING.keys())

# Every current model accepts background="transparent". gpt-image-2 used to reject it,
# but transparency shipped for it in preview on 2026-08-20 ("Transparent backgrounds are
# now available in preview for gpt-image-2 and gpt-image-2-2026-04-21"). Verified live
# 2026-08-23: png and webp both come back as genuine RGBA, on generate and on edit.
# The guard stays as a mechanism — put a model ID here if one ever drops support.
MODELS_WITHOUT_TRANSPARENCY: frozenset[str] = frozenset()

# Sunburst and Flare (2.5 and 2.6) add the `xhigh` and `max` quality tiers;
# gpt-image-2 stops at `high`. Source: image generation guide, "Size and quality options".
MODELS_WITH_EXTENDED_QUALITY: frozenset[str] = frozenset({
    "gpt-image-2.6-sunburst",
    "gpt-image-2.6-flare",
    "gpt-image-2.5-sunburst",
    "gpt-image-2.5-flare",
})

# GPT-Image-2.6 only: `complexity` (how much the model plans before rendering) and
# animated GIF output. 2.5 and gpt-image-2 answer "GIF output is not enabled for the
# model …" (verified live 2026-12-07).
GPT_IMAGE_2_6_MODELS: frozenset[str] = frozenset({"gpt-image-2.6-sunburst", "gpt-image-2.6-flare"})

# GIF output limits (image generation guide, "Generate animated GIF output").
GIF_MIN_FRAMES, GIF_MAX_FRAMES = 2, 16
GIF_DEFAULT_FRAMES = 9
GIF_MIN_FRAME_MS, GIF_MAX_FRAME_MS = 20, 2000
GIF_DEFAULT_FRAME_MS = 200
# The API renders a GIF as one sprite sheet, so frame_count x frame area must fit the
# request pixel budget (8,294,400 px), and the API rejects some sheet layouts. Mapped
# live on 2026-12-07 (square frames): 2 frames OK at 960x960 but not 1072x1072
# ("No supported sheet fits 2 GIF frames"), 9 frames OK at 960x960, 16 frames OK at
# 672x672 but not 768x768. So the per-frame area is capped at 960x960 and at a share
# of a slightly reduced budget.
GIF_MAX_FRAME_AREA = 960 * 960
GIF_SHEET_BUDGET = 8_000_000

# input_fidelity was removed in 1.3.0: every current model answers 400 "does not
# support the 'input_fidelity' parameter" (verified live 2026-12-07) — they all
# process reference images at high fidelity automatically.

# The edit endpoint accepts up to 16 reference images for GPT Image models, each a
# png/webp/jpg under 50 MB. Source: OpenAI API reference (images/edit).
MAX_REFERENCE_IMAGES = 16
MAX_REFERENCE_BYTES = 50 * 1024 * 1024

# HTTP status codes worth retrying: 429 = rate limit, 5xx = transient server-side
# failures (OpenAI's image endpoint does return sporadic 500s). Everything else —
# 400 invalid request, 401 bad key, 403, 404 unknown model — fails identically on
# every attempt, so retrying only wastes time and quota.
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})

# Default values. quality=high and format=png by default so the first result is the
# best the model can do; drop to --quality low for cheap drafts (see pricing below).
DEFAULT_MODEL = MODEL_NAME
DEFAULT_ASPECT_RATIO = "1:1"
DEFAULT_RESOLUTION = "1K"
DEFAULT_QUALITY = "high"
DEFAULT_BACKGROUND = "auto"
DEFAULT_OUTPUT_FORMAT = "png"
DEFAULT_OUTPUT_DIR = Path("./output")
DEFAULT_DELAY_SECONDS = 1.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BASE_DELAY = 2.0
DEFAULT_RETRY_MAX_DELAY = 60.0

# gpt-image-2 supports arbitrary sizes (divisible by 16, ratio 1:3..3:1) but with
# a MINIMUM pixel budget (~1 MP) and a 3840x2160 bounding box. So we size by target
# AREA (not long edge) — otherwise wide ratios at 1K fall below the minimum (e.g.
# 1024x576 = 0.59 MP is rejected).
RESOLUTION_AREA: dict[str, int] = {"1K": 1_150_000, "2K": 4_000_000, "4K": 8_200_000}
MIN_PIXELS = 1_050_000  # gpt-image-2 minimum pixel budget (~1 MP)
MAX_LONG_EDGE = 3840
MAX_SHORT_EDGE = 2160


class AspectRatio(StrEnum):
    """Supported aspect ratios."""

    SQUARE = "1:1"
    PORTRAIT_2_3 = "2:3"
    LANDSCAPE_3_2 = "3:2"
    PORTRAIT_3_4 = "3:4"
    LANDSCAPE_4_3 = "4:3"
    PORTRAIT_4_5 = "4:5"
    LANDSCAPE_5_4 = "5:4"
    PORTRAIT_9_16 = "9:16"
    LANDSCAPE_16_9 = "16:9"
    ULTRAWIDE = "21:9"


class Resolution(StrEnum):
    """Supported resolution targets (mapped to concrete pixel sizes)."""

    RES_1K = "1K"
    RES_2K = "2K"
    RES_4K = "4K"


class Quality(StrEnum):
    """OpenAI GPT Image quality tiers."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"
    AUTO = "auto"


class Complexity(StrEnum):
    """How much GPT-Image-2.6 plans before rendering (API default: high)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Background(StrEnum):
    """Background handling. transparent requires png/webp output."""

    AUTO = "auto"
    TRANSPARENT = "transparent"
    OPAQUE = "opaque"


class OutputFormat(StrEnum):
    """Supported output image formats."""

    PNG = "png"
    WEBP = "webp"
    JPEG = "jpeg"
    GIF = "gif"


VALID_ASPECT_RATIOS: set[str] = {r.value for r in AspectRatio}
VALID_RESOLUTIONS: set[str] = {r.value for r in Resolution}
VALID_QUALITIES: set[str] = {q.value for q in Quality}
VALID_BACKGROUNDS: set[str] = {b.value for b in Background}
VALID_OUTPUT_FORMATS: set[str] = {f.value for f in OutputFormat}
VALID_COMPLEXITIES: set[str] = {c.value for c in Complexity}

# Supported image formats for reference images
SUPPORTED_IMAGE_FORMATS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})

# Type aliases
AspectRatioType = Literal["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]
ResolutionType = Literal["1K", "2K", "4K"]
QualityType = Literal["low", "medium", "high", "xhigh", "max", "auto"]
OutputFormatType = Literal["png", "webp", "jpeg", "gif"]


class ConfigError(Exception):
    """Configuration-related errors."""


def get_api_key() -> str:
    """Get the OpenAI API key from environment.

    Raises:
        ConfigError: If the API key is not set.
    """
    api_key = os.environ.get(OPENAI_API_KEY_ENV)
    if not api_key:
        raise ConfigError(
            f"Missing API key. Set the {OPENAI_API_KEY_ENV} environment variable "
            f"or add it to a .env file."
        )
    return api_key


def _round16(value: float) -> int:
    """Round to nearest multiple of 16, minimum 16."""
    return max(16, int(round(value / 16.0)) * 16)


def aspect_res_to_size(aspect_ratio: str, resolution: str) -> str:
    """Convert an aspect ratio + resolution target into a concrete WxH size.

    Sizes by target AREA (so wide ratios stay above the ~1 MP minimum), keeps the
    requested aspect ratio, fits inside the 3840x2160 box, snaps to a multiple of
    16 (API requirement), and guarantees the result is above the minimum pixel
    budget whenever the box has room.

    Examples:
        ("1:1", "1K")  -> "1072x1072"
        ("16:9", "1K") -> "1424x800"    (1.14 MP, above the minimum)
        ("16:9", "4K") -> "3824x2144"
        ("1:1", "4K")  -> "2160x2160"   (fit inside the box)
    """
    wr_str, hr_str = aspect_ratio.split(":")
    wr, hr = float(wr_str), float(hr_str)
    ratio = wr / hr

    landscape = wr >= hr
    box_w, box_h = (MAX_LONG_EDGE, MAX_SHORT_EDGE) if landscape else (MAX_SHORT_EDGE, MAX_LONG_EDGE)

    # Size by area, keeping the aspect ratio.
    h = math.sqrt(RESOLUTION_AREA[resolution] / ratio)
    w = ratio * h

    # Fit inside the bounding box, then snap to /16.
    scale = min(box_w / w, box_h / h, 1.0)
    wi, hi = _round16(w * scale), _round16(h * scale)

    # Rounding must never exceed the box.
    while wi > box_w:
        wi -= 16
    while hi > box_h:
        hi -= 16

    # Ensure we stay above the minimum pixel budget while the box has room.
    while wi * hi < MIN_PIXELS and (wi < box_w or hi < box_h):
        if wi < box_w:
            wi += 16
        if hi < box_h:
            hi += 16

    return f"{wi}x{hi}"


def gif_frame_size(aspect_ratio: str, frame_count: int) -> str:
    """Per-frame WxH for GIF output: keeps the aspect ratio, fits the sheet budget.

    Examples:
        ("1:1", 9)   -> "928x928"
        ("1:1", 16)  -> "704x704"
        ("16:9", 9)  -> "1248x704"
    """
    wr_str, hr_str = aspect_ratio.split(":")
    ratio = float(wr_str) / float(hr_str)
    area = min(GIF_MAX_FRAME_AREA, GIF_SHEET_BUDGET / frame_count)
    h = math.sqrt(area / ratio)
    w = ratio * h
    wi, hi = int(w // 16) * 16, int(h // 16) * 16  # floor, never over the budget
    return f"{max(16, wi)}x{max(16, hi)}"


def validate_aspect_ratio(aspect_ratio: str) -> str:
    if aspect_ratio not in VALID_ASPECT_RATIOS:
        valid = ", ".join(sorted(VALID_ASPECT_RATIOS))
        raise ValueError(f"Invalid aspect ratio '{aspect_ratio}'. Valid options: {valid}")
    return aspect_ratio


def validate_resolution(resolution: str) -> str:
    if resolution not in VALID_RESOLUTIONS:
        valid = ", ".join(sorted(VALID_RESOLUTIONS))
        raise ValueError(f"Invalid resolution '{resolution}'. Valid options: {valid}")
    return resolution


def validate_quality(quality: str) -> str:
    if quality not in VALID_QUALITIES:
        valid = ", ".join(sorted(VALID_QUALITIES))
        raise ValueError(f"Invalid quality '{quality}'. Valid options: {valid}")
    return quality


def validate_background(background: str) -> str:
    if background not in VALID_BACKGROUNDS:
        valid = ", ".join(sorted(VALID_BACKGROUNDS))
        raise ValueError(f"Invalid background '{background}'. Valid options: {valid}")
    return background


def validate_output_format(output_format: str) -> str:
    if output_format not in VALID_OUTPUT_FORMATS:
        valid = ", ".join(sorted(VALID_OUTPUT_FORMATS))
        raise ValueError(f"Invalid output format '{output_format}'. Valid options: {valid}")
    return output_format


def validate_model(model: str) -> str:
    if model not in VALID_MODELS:
        valid = ", ".join(sorted(VALID_MODELS))
        raise ValueError(f"Invalid model '{model}'. Valid options: {valid}")
    return model


def ensure_output_dir(output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def validate_reference_path(reference_path: Path) -> Path:
    if not reference_path.exists():
        raise ValueError(f"Reference image not found: {reference_path}")
    if not reference_path.is_file():
        raise ValueError(f"Reference path is not a file: {reference_path}")
    suffix = reference_path.suffix.lower()
    if suffix not in SUPPORTED_IMAGE_FORMATS:
        valid = ", ".join(sorted(SUPPORTED_IMAGE_FORMATS))
        raise ValueError(f"Unsupported image format '{suffix}'. Supported formats: {valid}")
    return reference_path


def validate_quality_for_model(quality: str, model: str) -> None:
    """`xhigh` / `max` exist only on Sunburst and Flare; gpt-image-2 stops at `high`."""
    if quality in {"xhigh", "max"} and model not in MODELS_WITH_EXTENDED_QUALITY:
        alternatives = ", ".join(sorted(MODELS_WITH_EXTENDED_QUALITY))
        raise ValueError(
            f"{model} supports quality up to 'high'. For '{quality}' use one of: {alternatives}."
        )


def validate_complexity(complexity: str) -> str:
    if complexity not in VALID_COMPLEXITIES:
        valid = ", ".join(sorted(VALID_COMPLEXITIES))
        raise ValueError(f"Invalid complexity '{complexity}'. Valid options: {valid}")
    return complexity


def validate_gif_options(
    model: str,
    output_format: str,
    complexity: str | None,
    frame_count: int | None,
    frame_duration_ms: int | None,
) -> None:
    """
    Check the GPT-Image-2.6-only options before spending a call.

    - `complexity` and GIF output exist only on GPT-Image-2.6.
    - `frame_count` / `frame_duration_ms` are only valid with GIF output, within the
      documented ranges (2–16 frames, 20–2000 ms per frame).

    Raises:
        ValueError: If the combination is impossible.
    """
    only_26 = ", ".join(sorted(GPT_IMAGE_2_6_MODELS))
    if complexity is not None:
        validate_complexity(complexity)
        if model not in GPT_IMAGE_2_6_MODELS:
            raise ValueError(f"complexity is a GPT-Image-2.6 setting. Use --model {only_26}.")

    if output_format == "gif":
        if model not in GPT_IMAGE_2_6_MODELS:
            raise ValueError(f"GIF output is only available on GPT-Image-2.6 ({only_26}).")
    elif frame_count is not None or frame_duration_ms is not None:
        raise ValueError("--frames / --frame-ms only apply to GIF output (--format gif).")

    if frame_count is not None and not GIF_MIN_FRAMES <= frame_count <= GIF_MAX_FRAMES:
        raise ValueError(
            f"frame_count must be {GIF_MIN_FRAMES}–{GIF_MAX_FRAMES}, got {frame_count}."
        )
    if frame_duration_ms is not None and not (
        GIF_MIN_FRAME_MS <= frame_duration_ms <= GIF_MAX_FRAME_MS
    ):
        raise ValueError(
            f"frame_duration_ms must be {GIF_MIN_FRAME_MS}–{GIF_MAX_FRAME_MS}, "
            f"got {frame_duration_ms}."
        )


def validate_reference_paths(reference_paths: list[Path]) -> list[Path]:
    """
    Validate a list of reference images for the edit endpoint.

    The endpoint accepts up to MAX_REFERENCE_IMAGES files, each png/webp/jpg under
    50 MB. Checking the count and size locally matters more here than elsewhere:
    reference images are billed as input image tokens, so a rejected oversized batch
    would still have cost upload time, and an over-limit request wastes a paid call.

    Args:
        reference_paths: Paths to validate.

    Returns:
        The validated list.

    Raises:
        ValueError: If the list is too long, or any file is missing/unsupported/oversized.
    """
    if len(reference_paths) > MAX_REFERENCE_IMAGES:
        raise ValueError(
            f"Too many reference images: {len(reference_paths)}. "
            f"The edit endpoint accepts at most {MAX_REFERENCE_IMAGES}."
        )

    for path in reference_paths:
        validate_reference_path(path)
        size = path.stat().st_size
        if size > MAX_REFERENCE_BYTES:
            raise ValueError(
                f"Reference image too large: {path} is "
                f"{size / 1024 / 1024:.1f} MB, the limit is "
                f"{MAX_REFERENCE_BYTES // 1024 // 1024} MB."
            )

    return reference_paths


def validate_background_for_model(background: str, model: str, output_format: str) -> None:
    """
    Check that the requested background is actually possible for this model/format.

    Two independent constraints:
      1. The model has to support transparency (all current ones do, see
         MODELS_WITHOUT_TRANSPARENCY).
      2. Transparency needs png or webp. jpeg has no alpha — the API answers a 400
         `invalid_transparent_background_output_format`. The docs list only png/webp
         for transparency, so gif is refused locally too.

    Args:
        background: "auto", "transparent" or "opaque".
        model: The target model.
        output_format: "png", "webp", "jpeg" or "gif".

    Raises:
        ValueError: If the combination is impossible, with the workaround spelled out.
    """
    if background != "transparent":
        return

    if model in MODELS_WITHOUT_TRANSPARENCY:
        alternatives = ", ".join(sorted(VALID_MODELS - MODELS_WITHOUT_TRANSPARENCY))
        raise ValueError(
            f"{model} does not support transparent backgrounds. "
            f"Either use a model that does ({alternatives}) via --model, "
            f"or generate on a flat background and remove it afterwards."
        )

    if output_format not in {"png", "webp"}:
        raise ValueError(
            f"Transparent background requires png or webp output (not {output_format})."
        )


def estimate_cost(
    model: str,
    quality: str,
    usage: dict | None = None,
) -> tuple[float, str]:
    """Estimate the USD cost of a generation.

    Prefers real token usage returned by the API; falls back to a per-image
    table keyed by (model, quality) at ~1024x1024.

    Returns:
        (cost_usd, source_label)
    """
    if usage:
        rates = MODEL_PRICING.get(model, MODEL_PRICING[DEFAULT_MODEL])
        in_tok = usage.get("input_tokens", 0) or 0
        out_tok = usage.get("output_tokens", 0) or 0
        cost = (in_tok * rates["in"] + out_tok * rates["out"]) / 1_000_000
        return cost, f"actual ({in_tok} in + {out_tok} out tokens)"

    q = quality if quality in {"low", "medium"} else "high"
    table = FALLBACK_COST.get(model, FALLBACK_COST[DEFAULT_MODEL])
    return table.get(q, table["high"]), "estimate (no usage data, ~1024x1024)"


def is_retryable_error(error: Exception) -> bool:
    """
    Decide whether a failed API call is worth retrying.

    Retries rate limits (429), transient server errors (5xx) and network-level
    failures. Hard errors — invalid request, bad key, unknown model — are not
    retried, because the same request fails identically every time.

    The OpenAI SDK exposes the code as `.status_code` on APIStatusError; some
    exception types carry `.code` instead, so both are checked.

    Args:
        error: The exception raised by the API call.

    Returns:
        True if the call should be retried.
    """
    for attr in ("status_code", "code"):
        code = getattr(error, attr, None)
        if isinstance(code, int):
            return code in RETRYABLE_STATUS_CODES

    transient_markers = ("timeout", "timed out", "connection", "temporarily unavailable")
    message = str(error).lower()
    return any(marker in message for marker in transient_markers)
