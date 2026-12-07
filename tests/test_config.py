"""Tests for validation, size mapping, pricing and retry classification. No API calls."""

from __future__ import annotations

import pytest

from gptimage import config
from gptimage.config import (
    DEFAULT_MODEL,
    FALLBACK_COST,
    GPT_IMAGE_2_6_MODELS,
    MAX_LONG_EDGE,
    MAX_REFERENCE_BYTES,
    MAX_REFERENCE_IMAGES,
    MAX_SHORT_EDGE,
    MIN_PIXELS,
    MODEL_PRICING,
    MODELS_WITH_EXTENDED_QUALITY,
    MODELS_WITHOUT_TRANSPARENCY,
    VALID_ASPECT_RATIOS,
    VALID_COMPLEXITIES,
    VALID_MODELS,
    VALID_QUALITIES,
    aspect_res_to_size,
    estimate_cost,
    gif_frame_size,
    is_retryable_error,
    validate_background_for_model,
    validate_gif_options,
    validate_model,
    validate_quality,
    validate_quality_for_model,
    validate_reference_paths,
)


class _ApiError(Exception):
    """Stands in for openai.APIStatusError, which carries .status_code."""

    def __init__(self, status_code: int, message: str = "api error") -> None:
        super().__init__(message)
        self.status_code = status_code


class TestSizeMapping:
    """gpt-image-2 requires: multiples of 16, <=3840x2160, and a ~1 MP minimum."""

    @pytest.mark.parametrize("ratio", sorted(VALID_ASPECT_RATIOS))
    @pytest.mark.parametrize("resolution", ["1K", "2K", "4K"])
    def test_every_combination_satisfies_api_constraints(self, ratio: str, resolution: str) -> None:
        w, h = (int(x) for x in aspect_res_to_size(ratio, resolution).split("x"))

        assert w % 16 == 0 and h % 16 == 0, "both edges must be multiples of 16"
        assert max(w, h) <= MAX_LONG_EDGE, "long edge must fit the 3840 box"
        assert min(w, h) <= MAX_SHORT_EDGE, "short edge must fit the 2160 box"
        assert w * h >= MIN_PIXELS, "must stay above the ~1 MP minimum pixel budget"
        assert 1 / 3 <= w / h <= 3, "ratio must stay within 1:3..3:1"

    def test_wide_ratios_at_1k_stay_above_the_minimum(self) -> None:
        # The bug this guards: sizing by long edge gives 1024x576 = 0.59 MP, which the
        # API rejects outright. Sizing by area is what keeps 16:9 @ 1K legal.
        w, h = (int(x) for x in aspect_res_to_size("16:9", "1K").split("x"))
        assert w * h >= MIN_PIXELS

    def test_keeps_requested_orientation(self) -> None:
        w, h = (int(x) for x in aspect_res_to_size("9:16", "2K").split("x"))
        assert h > w, "portrait ratio must produce a portrait image"

    def test_approximates_the_requested_ratio(self) -> None:
        w, h = (int(x) for x in aspect_res_to_size("16:9", "2K").split("x"))
        assert abs((w / h) - (16 / 9)) < 0.05

    def test_higher_resolution_never_shrinks_the_image(self) -> None:
        def px(res: str) -> int:
            w, h = (int(x) for x in aspect_res_to_size("1:1", res).split("x"))
            return w * h

        assert px("1K") < px("2K") <= px("4K")


class TestPricing:
    def test_every_model_has_token_rates_and_a_fallback(self) -> None:
        assert VALID_MODELS == set(MODEL_PRICING) == set(FALLBACK_COST)

    def test_official_gpt_image_2_per_image_prices(self) -> None:
        # Source: https://developers.openai.com/api/docs/guides/image-generation
        assert FALLBACK_COST["gpt-image-2"] == {"low": 0.006, "medium": 0.053, "high": 0.211}

    def test_real_usage_beats_the_fallback_table(self) -> None:
        cost, source = estimate_cost("gpt-image-2", "high", {"input_tokens": 1000, "output_tokens": 5000})
        # 1000 * $8/1M + 5000 * $30/1M = $0.008 + $0.150
        assert cost == pytest.approx(0.158)
        assert "actual" in source

    def test_falls_back_when_usage_is_missing(self) -> None:
        cost, source = estimate_cost("gpt-image-2", "low", None)
        assert cost == 0.006
        assert "estimate" in source

    def test_auto_quality_is_priced_as_high(self) -> None:
        assert estimate_cost("gpt-image-2", "auto")[0] == estimate_cost("gpt-image-2", "high")[0]

    def test_quality_tiers_are_ordered_by_price(self) -> None:
        for model in VALID_MODELS:
            low = estimate_cost(model, "low")[0]
            medium = estimate_cost(model, "medium")[0]
            high = estimate_cost(model, "high")[0]
            assert low < medium < high, f"{model} tiers must increase in price"

    def test_all_current_models_share_the_official_token_rates(self) -> None:
        # Source: https://developers.openai.com/api/docs/pricing (verified 2026-12-07)
        for model in VALID_MODELS:
            assert MODEL_PRICING[model] == {"in": 8.0, "out": 30.0}, model

    @pytest.mark.parametrize("quality", ["xhigh", "max"])
    def test_extended_tiers_fall_back_to_the_high_estimate(self, quality: str) -> None:
        model = "gpt-image-2.6-sunburst"
        assert estimate_cost(model, quality)[0] == estimate_cost(model, "high")[0]

    def test_unknown_model_falls_back_to_the_default(self) -> None:
        assert estimate_cost("gpt-image-99", "high")[0] == estimate_cost("gpt-image-2", "high")[0]


class TestTransparencyGuard:
    """Transparency needs a model that supports it and a container that has alpha."""

    def test_gpt_image_2_supports_transparency(self) -> None:
        # Shipped in preview on 2026-08-20 and verified live on 2026-08-23. Until then
        # the CLI rejected it locally; this test guards against that guard coming back.
        assert "gpt-image-2" not in MODELS_WITHOUT_TRANSPARENCY
        validate_background_for_model("transparent", "gpt-image-2", "png")

    @pytest.mark.parametrize("output_format", ["png", "webp"])
    @pytest.mark.parametrize("model", sorted(VALID_MODELS))
    def test_alpha_containers_are_allowed_everywhere(self, model: str, output_format: str) -> None:
        validate_background_for_model("transparent", model, output_format)

    @pytest.mark.parametrize("output_format", ["jpeg", "gif"])
    @pytest.mark.parametrize("model", sorted(VALID_MODELS))
    def test_non_alpha_formats_cannot_carry_transparency(
        self, model: str, output_format: str
    ) -> None:
        with pytest.raises(ValueError, match="png or webp"):
            validate_background_for_model("transparent", model, output_format)

    def test_the_guard_still_fires_for_a_model_without_support(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The check is data-driven: if a future model drops transparency, listing its ID
        # in MODELS_WITHOUT_TRANSPARENCY is all it takes to catch it before paying.
        monkeypatch.setattr(config, "MODELS_WITHOUT_TRANSPARENCY", frozenset({"gpt-image-2"}))
        with pytest.raises(ValueError, match="does not support transparent"):
            validate_background_for_model("transparent", "gpt-image-2", "png")

    @pytest.mark.parametrize("background", ["auto", "opaque"])
    def test_non_transparent_backgrounds_are_always_fine(self, background: str) -> None:
        validate_background_for_model(background, "gpt-image-2", "jpeg")


class TestValidators:
    def test_known_models_pass(self) -> None:
        for model in VALID_MODELS:
            assert validate_model(model) == model

    def test_unknown_model_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid model"):
            validate_model("dall-e-3")

    def test_quality_tiers(self) -> None:
        assert VALID_QUALITIES == {"low", "medium", "high", "xhigh", "max", "auto"}
        with pytest.raises(ValueError, match="Invalid quality"):
            validate_quality("ultra")

    @pytest.mark.parametrize(
        "model", ["gpt-image-1", "gpt-image-1.5", "gpt-image-1-mini"]
    )
    def test_shut_down_models_are_rejected(self, model: str) -> None:
        # The API answers "The model '…' does not exist" (verified live 2026-12-07).
        with pytest.raises(ValueError, match="Invalid model"):
            validate_model(model)

    def test_default_is_gpt_image_2_6_sunburst(self) -> None:
        assert DEFAULT_MODEL == "gpt-image-2.6-sunburst"


class TestRetryClassification:
    @pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
    def test_retries_rate_limits_and_server_errors(self, code: int) -> None:
        # OpenAI's image endpoint does return sporadic 500s, so this path matters.
        assert is_retryable_error(_ApiError(code)) is True

    @pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
    def test_does_not_retry_hard_errors(self, code: int) -> None:
        assert is_retryable_error(_ApiError(code)) is False

    def test_reads_code_attribute_as_well(self) -> None:
        err = Exception("rate limited")
        err.code = 429
        assert is_retryable_error(err) is True

    @pytest.mark.parametrize(
        "message", ["Connection error", "Request timed out", "temporarily unavailable"]
    )
    def test_retries_transient_network_failures(self, message: str) -> None:
        assert is_retryable_error(Exception(message)) is True

    def test_does_not_retry_unrecognised_error(self) -> None:
        assert is_retryable_error(ValueError("bad prompt")) is False


class TestOutputStreamDiscipline:
    """--json promises a clean, parseable stdout. Retry notices must not break it."""

    def test_retry_notices_go_to_stderr(self) -> None:
        # Regression guard: these notices used to print to stdout, which corrupted
        # the --json payload whenever a request was retried — caught during a real
        # OpenAI outage that made every call retry. Diagnostics belong on stderr.
        from gptimage.generator import console

        assert console.stderr is True, "generator console must write to stderr"


class TestExtendedQuality:
    """xhigh / max exist on Sunburst and Flare (2.5, 2.6); gpt-image-2 stops at high."""

    @pytest.mark.parametrize("quality", ["xhigh", "max"])
    @pytest.mark.parametrize("model", sorted(MODELS_WITH_EXTENDED_QUALITY))
    def test_sunburst_and_flare_accept_it(self, model: str, quality: str) -> None:
        validate_quality_for_model(quality, model)

    @pytest.mark.parametrize("quality", ["xhigh", "max"])
    def test_gpt_image_2_rejects_it(self, quality: str) -> None:
        with pytest.raises(ValueError, match="up to 'high'"):
            validate_quality_for_model(quality, "gpt-image-2")

    @pytest.mark.parametrize("quality", ["low", "medium", "high", "auto"])
    def test_basic_tiers_work_everywhere(self, quality: str) -> None:
        for model in VALID_MODELS:
            validate_quality_for_model(quality, model)


class TestGpt26Options:
    """complexity and GIF output are GPT-Image-2.6 only; GIF params need GIF output."""

    def test_complexity_values(self) -> None:
        assert VALID_COMPLEXITIES == {"low", "medium", "high"}

    @pytest.mark.parametrize("model", sorted(GPT_IMAGE_2_6_MODELS))
    def test_2_6_accepts_complexity_and_gif(self, model: str) -> None:
        validate_gif_options(model, "gif", "low", 9, 200)

    @pytest.mark.parametrize("model", sorted(VALID_MODELS - GPT_IMAGE_2_6_MODELS))
    def test_older_models_reject_gif(self, model: str) -> None:
        # API: "GIF output is not enabled for the model …" (verified live 2026-12-07)
        with pytest.raises(ValueError, match="GIF output is only available"):
            validate_gif_options(model, "gif", None, None, None)

    @pytest.mark.parametrize("model", sorted(VALID_MODELS - GPT_IMAGE_2_6_MODELS))
    def test_older_models_reject_complexity(self, model: str) -> None:
        with pytest.raises(ValueError, match="GPT-Image-2.6 setting"):
            validate_gif_options(model, "png", "low", None, None)

    def test_frame_settings_need_gif_output(self) -> None:
        with pytest.raises(ValueError, match="only apply to GIF"):
            validate_gif_options("gpt-image-2.6-flare", "png", None, 9, None)

    @pytest.mark.parametrize("frames", [1, 17])
    def test_frame_count_range(self, frames: int) -> None:
        with pytest.raises(ValueError, match="frame_count"):
            validate_gif_options("gpt-image-2.6-flare", "gif", None, frames, None)

    @pytest.mark.parametrize("ms", [10, 2001])
    def test_frame_duration_range(self, ms: int) -> None:
        with pytest.raises(ValueError, match="frame_duration_ms"):
            validate_gif_options("gpt-image-2.6-flare", "gif", None, None, ms)


class TestGifFrameSize:
    """All frames share one sprite sheet, so frames x frame area must fit the budget."""

    @pytest.mark.parametrize("aspect", sorted(VALID_ASPECT_RATIOS))
    @pytest.mark.parametrize("frames", range(2, 17))
    def test_sheet_fits_the_budget(self, aspect: str, frames: int) -> None:
        w, h = (int(x) for x in gif_frame_size(aspect, frames).split("x"))
        assert w % 16 == 0 and h % 16 == 0
        assert w * h <= 960 * 960, "2 frames at 1072x1072 were rejected live"
        assert w * h * frames <= 8_294_400

    def test_live_verified_cases(self) -> None:
        # 16 frames: 672x672 passed live, 768x768 failed.
        w, _ = (int(x) for x in gif_frame_size("1:1", 16).split("x"))
        assert 672 <= w < 768


class TestReferenceLimits:
    """The edit endpoint takes up to 16 references, each under 50 MB."""

    def _make(self, tmp_path, count: int) -> list:
        paths = []
        for i in range(count):
            p = tmp_path / f"ref{i}.png"
            p.write_bytes(b"fake")
            paths.append(p)
        return paths

    def test_documented_maximum_is_sixteen(self) -> None:
        assert MAX_REFERENCE_IMAGES == 16

    def test_accepts_up_to_the_maximum(self, tmp_path) -> None:
        refs = self._make(tmp_path, MAX_REFERENCE_IMAGES)
        assert validate_reference_paths(refs) == refs

    def test_rejects_one_over_the_maximum(self, tmp_path) -> None:
        with pytest.raises(ValueError, match="Too many reference images"):
            validate_reference_paths(self._make(tmp_path, MAX_REFERENCE_IMAGES + 1))

    def test_accepts_the_two_image_compositing_case(self, tmp_path) -> None:
        # product + target scene — the reason multi-reference exists
        refs = self._make(tmp_path, 2)
        assert len(validate_reference_paths(refs)) == 2

    def test_empty_list_is_fine(self) -> None:
        assert validate_reference_paths([]) == []

    def test_rejects_oversized_file(self, tmp_path) -> None:
        # Sparse file: reports >50 MB via stat() without actually occupying the disk.
        big = tmp_path / "big.png"
        with open(big, "wb") as f:
            f.truncate(MAX_REFERENCE_BYTES + 1)

        with pytest.raises(ValueError, match="too large"):
            validate_reference_paths([big])

    def test_still_validates_each_path(self, tmp_path) -> None:
        with pytest.raises(ValueError, match="not found"):
            validate_reference_paths([tmp_path / "nope.png"])
