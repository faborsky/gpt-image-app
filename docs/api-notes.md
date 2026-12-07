# OpenAI Image API — how it actually behaves

Field notes on the OpenAI Image API as used by this CLI. Verified against the official docs on **2026-07-25**, transparency re-verified **2026-08-23**, GPT-Image-2.5/2.6 added **2026-12-07**; items found empirically are marked as such. This is the file to read when something breaks and the error message isn't enough.

## Models

Image models in `client.models.list()` on 2026-12-07: `gpt-image-2` (+ `-2026-04-21`), `gpt-image-2.5-flare` / `-sunburst` (+ `-2026-09-08` snapshots), `gpt-image-2.6-flare`, `gpt-image-2.6-sunburst`.

| Model ID | Quality tiers | GIF / complexity | Notes |
|---|---|---|---|
| `gpt-image-2.6-sunburst` | low…`max` | yes | Default here. "Detailed visual work". The docs: *"For new integrations, use GPT-Image-2.6 Sunburst or Flare."* |
| `gpt-image-2.6-flare` | low…`max` | yes | "Fast iteration". |
| `gpt-image-2.5-sunburst` / `-flare` | low…`max` | no GIF (API: *"GIF output is not enabled for the model"*) | Previous generation. Above 2560×1440 "experimental". |
| `gpt-image-2` | low…`high` | no GIF | Fewest tokens at `low` (see Pricing). |

All accept arbitrary WxH within the same constraints, and transparency (png/webp).

**`gpt-image-1`, `gpt-image-1.5`, `gpt-image-1-mini` are shut down.** The docs say *"GPT Image models prior to `gpt-image-2` have shut down"*; they're gone from `models.list()`, and a real call answers `400 "The model 'gpt-image-1-mini' does not exist."` (verified 2026-12-07). Gotcha: a request with a schema error (bad `quality`, bad `size`) still gets a normal validation error for those IDs, so a cheap invalid-request probe does **not** prove a model is alive.

`chatgpt-image-latest` also appears in the list but is the ChatGPT-surface model, not intended for this use. DALL·E was removed from the API in 2026-05.

The vision model for `describe` is `gpt-5.4-mini`. `gpt-5` (2025-08) still exists but no longer appears in the pricing tables and has been superseded several times over (`gpt-5.4`, `gpt-5.5`, `gpt-5.6-*`).

## Request shape

```python
client.images.generate(
    model="gpt-image-2",
    prompt=prompt,
    size="1424x800",        # concrete pixels, not a ratio
    quality="high",         # low | medium | high | auto
    background="auto",      # auto | opaque | transparent   (transparent needs png/webp)
    output_format="png",    # png | jpeg | webp
    n=1,
)
```

With a reference image the call goes to `client.images.edit(image=fh, **same_params)` instead.

The API takes **pixel sizes, not aspect ratios**. Translating `-a 16:9 -r 2K` into a legal size is `aspect_res_to_size()`'s whole job.

## Size constraints — including one that isn't documented

For every current model (gpt-image-2, 2.5, 2.6):

- both edges must be **multiples of 16**
- **max edge 3840 px** (and the box is effectively 3840×2160)
- aspect ratio within **1:3 – 3:1**
- total pixels **655,360 – 8,294,400** per the docs
- **and a minimum pixel budget of roughly 1 MP** — sizes below it are rejected with *"below the current minimum pixel budget"*

That last one was **found in live testing, not in the docs**, and it's the reason `aspect_res_to_size()` sizes by **area rather than long edge**. The naive approach — take 1024 as the long edge for "1K" — produces 1024×576 for 16:9, which is 0.59 MP and gets rejected outright. Sizing by area gives 1424×800 (1.14 MP), which is legal and visually equivalent.

The test suite asserts all four constraints across every aspect-ratio × resolution combination, so this can't silently regress.

(`_snap_size_for_model()`, which mapped sizes onto the three fixed sizes of `gpt-image-1*`, was removed in 1.3.0 together with those models.)

## Reference images: how many, and what they cost

The edit endpoint takes a **list** of files, and that list is the whole point — it is how
compositing is expressed:

```python
client.images.edit(
    model="gpt-image-2",
    image=[open("product.png", "rb"), open("scene.png", "rb")],
    prompt="Place the product from the first image onto the table from the second...",
    size="1024x1024", quality="low", n=1,
)
```

**Maximum 16 images** for GPT Image models, each png/webp/jpg under 50 MB (dall-e-2 took
exactly one, square png under 4 MB). If a mask is supplied it applies to the first image.
Source: OpenAI API reference. Verified live 2026-07-25 with a two-image composite.

**They are billed as input image tokens**, which dominates the cost of a small edit.
Measured on identical 1024×1024 `low` runs:

| Call | input_tokens | of which image_tokens | Cost |
|---|---|---|---|
| text only | 24 | 0 | $0.0063 |
| two references | 2365 | 2337 | **$0.025** |

So references cost roughly 4× the base image here. Reach for `low` while iterating on a
composite, and don't assume the published per-image table applies — it covers text-only
generation.

`generator.py` opens the handles inside an `ExitStack`, so every file closes even when the
call raises. That matters because a retry reopens them.

## input_fidelity (removed in 1.3.0)

Every current model rejects it with a non-retryable `400` (verified live 2026-12-07 on
`gpt-image-2`, `gpt-image-2.5-flare`, `gpt-image-2.6-flare`, `gpt-image-2.6-sunburst`):

```
400 - {'error': {'message': "The model 'gpt-image-2.6-flare' does not support the
                 'input_fidelity' parameter.", 'param': 'input_fidelity', ...}}
```

The models that accepted it (`gpt-image-1*`) are shut down, so the flag and the batch key
were removed; `validate` tells old job files to drop the key.

**Observed limit of "automatically high fidelity"** (2026-07-25, `gpt-image-2`): in a
two-reference composite, a prompt that demanded the product's fine surface markings be
kept ("keep the ripeness spots exactly as they are") kept shape and colour but dropped the
markings. Not re-tested on 2.6.

## complexity (GPT-Image-2.6)

`complexity` = `low` | `medium` | `high` (API default `high`) controls how much the model
plans before rendering. Docs: lower suits focused edits (background, a sign); higher helps
dense text, complex layouts and object relationships but adds latency and *"can introduce
unwanted changes"*. No separate fee. Sent via `extra_body` because the SDK may not type it.
Gotcha: the request schema accepts `complexity` for any model ID (a bad value gets
*"Supported values are: 'low', 'medium', and 'high'"* even on `gpt-image-2`), so the CLI
restricts it to 2.6 per the docs rather than trusting schema acceptance.

## Animated GIF (GPT-Image-2.6)

`output_format="gif"` + `frame_count` (2–16, default 9) + `frame_duration_ms` (20–2000,
default 200), both via `extra_body`. No streaming, partial images or `output_compression`
(*"'output_compression' is not supported for GIF output"*). `size` is the per-frame size.

**The frames are rendered as one sprite sheet**, so the budget applies to the sheet, not
the frame. Mapped live 2026-12-07 on `gpt-image-2.6-flare` (square frames):

| Frames | Accepted | Rejected |
|---|---|---|
| 2 | 960×960 … 512×512 | 1072×1072 (*"No supported sheet fits 2 GIF frames at size '1072x1072'"*), 256×256 (below budget) |
| 9 | 816×816 … 512×512 (960×960 passed the budget check) | 1072×1072 (*"GIF frames exceed the total request pixel budget"*), 256×256 |
| 16 | 672×672 … 256×256 | 768×768 and up |

`gif_frame_size()` therefore caps a frame at 960×960 and at 8,000,000 / frames px.
Verified end to end: 16:9, 6 frames → 1280×720, 6 frames, 200 ms, loop 0, $0.067 at `low`.

**Cost warning for future probing:** the GIF budget check runs *before* the
`frame_duration_ms` range check, but an out-of-range `frame_duration_ms` (5000) did **not**
stop generation — those probes were billed. Only `output_compression` and
`partial_images` reliably fail before generating.

## Transparency

**This changed on 2026-08-20.** Changelog, verbatim: *"Transparent backgrounds are now available in preview for `gpt-image-2` and `gpt-image-2-2026-04-21`"* — in the Images API and in the Responses API image-generation tool, with `png` or `webp` output. The guide adds: *"jpeg isn't supported with transparent backgrounds."*

Before that, `gpt-image-2` answered `400 image_generation_user_error` ("Transparent background is not supported for this model") and the CLI blocked it locally. **That guard is gone** — `MODELS_WITHOUT_TRANSPARENCY` is now an empty set. Only one constraint is left in `validate_background_for_model()`:

- Container — transparency needs an alpha channel, so `jpeg` is impossible on every model. The docs list only `png`/`webp` for transparency, so `gif` is refused locally too.

Re-verified 2026-12-07 on `gpt-image-2.6-sunburst`, `quality=low`, png: RGBA, alpha extrema `(0, 254)`, corner alpha 0.

**Verified live (2026-08-23)** on `gpt-image-2`, `quality=low`:

| Call | `output_format` | Result |
|---|---|---|
| `images.generate` | `png` | **OK** — 1024×1024 PNG colour type 6 (RGBA) |
| `images.generate` | `webp` | **OK** — RGBA |
| `images.generate` | `jpeg` | `400 invalid_transparent_background_output_format` |
| `images.edit` (1 reference) | `png` | **OK** — RGBA, transparency survives an edit round |
| CLI `generate -b transparent -f png` | `png` | **OK** at 1072×1072 — arbitrary size *and* transparency in one call |

The transparency is real, not a nominal alpha channel: on the CLI output, alpha extrema were `(0, 254)`, all four corners `alpha=0`, subject centre `alpha=253`. Note the max is 254 rather than 255 — the subject is a hair short of fully opaque, irrelevant for compositing but worth knowing if you assert on exact alpha values.

The JPEG rejection is a `400`, not a `5xx`, so `is_retryable_error()` correctly refuses to retry it — and the local guard means the request never leaves the machine anyway:

```
400 - {'error': {'message': 'Transparent background is not supported for JPEG output format',
                 'type': 'image_generation_user_error',
                 'param': None, 'code': 'invalid_transparent_background_output_format'}}
```

**Preview status is the caveat.** The feature is labelled preview by OpenAI, so behaviour may change without a version bump on our side. The guard is data-driven: if a model loses support, add its ID to `MODELS_WITHOUT_TRANSPARENCY` and the CLI catches it again before spending a call.

Pricing is unaffected — a transparent `low` 1024² call billed `20 in + 202 out` tokens ($0.0062), the same as an opaque one.

## Response shape

```python
response.data[0].b64_json   # always base64, never a URL
response.usage              # input_tokens / output_tokens, when present
```

Image bytes always arrive **base64-encoded** in `b64_json` — there is no URL mode to fall back on. `generator.py` decodes and writes them directly.

`usage` is what makes honest cost reporting possible; `estimate_cost()` prefers it and only falls back to the published per-image table when it's absent, labelling which source it used.

## Pricing mechanics

Images are billed as **tokens**: input (prompt text plus any reference image) and image output tokens.

**Verified live (2026-07-25):** a `quality=low` 1024x1024 call returned
`input_tokens=24, output_tokens=202`, which at the rates below is **$0.0063** — matching
the published $0.006 per-image figure for that tier. So `usage` is real, it is returned on
image calls, and computing cost from it is accurate rather than a guess.

Token rates per 1M ([source](https://developers.openai.com/api/docs/pricing)):

| Model | Input | Cached input | Output |
|---|---|---|---|
| `gpt-image-2` | $8.00 | $2.00 | $30.00 |
| `gpt-image-1.5` | $8.00 | $2.00 | $32.00 |
| `gpt-image-1-mini` | $2.50 | $0.25 | $8.00 |
| `gpt-image-1` | $10.00 | — | $40.00 |

Published per-image prices for `gpt-image-2` ([source](https://developers.openai.com/api/docs/guides/image-generation)):

| Quality | 1024×1024 | 1024×1536 | 1536×1024 |
|---|---|---|---|
| low | $0.006 | $0.005 | $0.005 |
| medium | $0.053 | $0.041 | $0.041 |
| high | $0.211 | $0.165 | $0.165 |

Three things worth internalising:

1. **Quality dwarfs everything else.** `high` is ~35× `low` on the same size. Draft cheap, finalise expensive.
2. **Shape affects token count, not just area.** A larger non-square resolution can produce *fewer* output tokens than a smaller square one, which is why the 1024×1536 column is cheaper than 1024×1024.
3. **The fallback table is only a fallback.** Real cost comes from `usage`; the table exists for the case where the API returns none. The `FALLBACK_COST` entries for the non-flagship models are derived from token rates and are rough — the `gpt-image-2` row is the official one.

**GPT-Image-2.5 / 2.6 use the same token rates as `gpt-image-2`** ($8 image in, $5 text in, $30 out) but **more tokens per image at `low`.** Measured 2026-12-07, `quality=low`, 1072×1072, text-only: `gpt-image-2.6-sunburst` and `-flare` both `18 in + 849 out` = **$0.026**, against ~$0.006 for `gpt-image-2` (202 out tokens at 1024²). OpenAI's calculator shows 824 tokens for 2.6 at its default setting. `high` / `xhigh` / `max` on 2.6 were not measured. No per-image table is published for 2.5/2.6, so `FALLBACK_COST` reuses the gpt-image-2 row (labelled "estimate"). `xhigh`/`max` fall back to the `high` estimate.

A Batch API also exists at roughly half these rates (queued, asynchronous). This CLI's `batch` command is a sequential loop over the standard endpoint and pays standard prices; migrating large non-urgent jobs to the real Batch API is the biggest cost optimisation left here.

## Errors and retry classification

The SDK raises `openai.APIStatusError` subclasses carrying `.status_code` — `RateLimitError` (429), `InternalServerError` (5xx), `BadRequestError` (400), and so on. `is_retryable_error()` reads `.status_code` first, then `.code`:

| Code | Meaning | Retried? |
|---|---|---|
| 429 | rate limit or spend cap | **yes** |
| 500, 502, 503, 504 | transient server-side failure | **yes** |
| 400 | invalid request (bad size, unsupported parameter) | no |
| 401 / 403 | bad or unauthorised key | no |
| 404 | unknown model | no |
| — | timeouts, connection resets (no code) | **yes**, matched on message |

**500s are a normal operating condition on this endpoint.** During the work on 1.0.0 there was a genuine OpenAI-side outage (confirmed on status.openai.com as "Elevated error rates" across APIs, ChatGPT and Codex) in which `images.generate`, `models.list` *and* `chat.completions` all returned 500 for over an hour.

Two things learned from it, both worth knowing before you write your own client:

1. **An outage is not all-or-nothing, and it is not uniform across endpoints.** At one point `models.list` recovered (125 models) while `images.generate` still failed; twenty minutes later the reverse was true — image generation worked while `models.list` and `chat.completions` were down. So a health check against one endpoint tells you nothing reliable about another. Probe the endpoint you actually need.
2. **Retrying genuinely rescues calls during this.** The first successful verification run came back with `attempts: 3` — two 500s, then a success. Without retry that image would simply have failed. Also seen mid-outage: `503 {'error': 'Too many concurrent requests'}`, i.e. overload stacked on top of the outage.

That is why 5xx is retryable, why backoff carries jitter, and why the CLI surfaces the underlying provider message instead of a generic failure.

**Backoff is exponential with jitter**, capped at 60 s: `min(base * 2**attempt, 60) * uniform(0.5, 1.0)`. OpenAI's own guidance recommends jitter explicitly — without it, parallel runs that hit the same limit retry in lockstep and collide again.

**Moderation refusals** are matched on the message ("content policy" / "moderation" / "safety") and never retried — the same words produce the same refusal. The API's `moderation` parameter (`auto` / `low`) is not currently exposed by this CLI.

## Rate limits

Limits are per usage tier, advanced automatically by cumulative spend:

| Tier | Requirement |
|---|---|
| Free | allowed geography |
| Tier 1 | $5 paid |
| Tier 2 | $50 paid |
| Tier 3 | $100 paid |
| Tier 4 | $250 paid |
| Tier 5 | $1,000 paid |

Metered in **RPM** (requests/minute), **TPM** (tokens/minute) and — for image models — **IPM (images per minute)**. Whichever budget runs out first triggers the limit, so a batch can be comfortably under the request limit and still hit 429 on IPM. The fix is a longer `--delay`, not more parallelism.

Responses carry `x-ratelimit-limit-requests`, `x-ratelimit-remaining-requests`, `x-ratelimit-reset-requests` and the token equivalents. This CLI doesn't currently read them — a possible improvement would be pacing batches proactively from `x-ratelimit-remaining-*` instead of reacting to 429s.

## Prompting behaviour

From OpenAI's [prompting guide](https://developers.openai.com/cookbook/examples/multimodal/image-gen-models-prompting-guide):

- **Order matters:** background/scene → subject → key details → constraints. Short labelled segments beat one long paragraph.
- **Iterate in small single-change steps** from a clean base prompt; overloaded prompts are the main failure mode.
- **Text:** exact copy in quotes or ALL CAPS, demand verbatim rendering, spell tricky words letter by letter, use `medium`/`high`. The docs concede that *"the model can still struggle with precise text placement and clarity."*
- **Realism:** say "photorealistic" explicitly and ask for real texture; use camera language for high-level look only, not detailed body/lens specs.
- **Edits:** state exclusions and invariants explicitly and repeat the preserve-list every iteration.
- `input_fidelity` does **not** apply to any current model — output is already high fidelity, so the parameter should be omitted. On 2.6, `complexity=low` is the documented knob for focused edits.

## Known gaps in this CLI

Documented so nobody rediscovers them as bugs:

- `moderation` parameter not exposed.
- Rate-limit headers not read; pacing is reactive (retry on 429) rather than proactive.
- Uses the standard endpoint, not the ~50 % cheaper asynchronous Batch API.
- `batch` is strictly sequential by design, to stay clear of IPM limits.
- `FALLBACK_COST` for 2.5/2.6 reuses the gpt-image-2 per-image figures; OpenAI publishes none for them.
- SVG output (2.6) not exposed: it's a raster reference traced by a second "authoring" model, needs project access, and bills both models.
- Markup-guided edits (2.5/2.6: a transparent overlay that circles what to change) work through `-ref` already, but have no dedicated flag.
- `-r` is ignored for GIF; frame size comes from `gif_frame_size()`.
