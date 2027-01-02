# CLAUDE.md

Guidance for Claude Code sessions working in this repository.

## Project overview

This is a **Home Assistant add-on repository** (the kind you add via *Settings →
Add-ons → Repositories*). It currently contains a single add-on:

- `blink_clip_downloader/` — "Blink Clip Downloader": polls the Blink API
  (via [blinkpy](https://github.com/fronzbot/blinkpy)) and downloads camera
  clips to local storage, with retention/quota management, HA notifications,
  a bundled-PostgreSQL clip library, eight selectable AI providers (two of
  them, Hugging Face and Replicate, added in 6.1.2), a Vue 3 + PrimeVue web UI (Video.js 10
  player) including a one-camera-at-a-time Live View tab (blinkpy's
  live-view session, bridged through ffmpeg into HLS — see `live_view.py`),
  a Security Assistant tab (a multi-chat Q&A over the system's own records, text only,
  with enrolled names redacted), and optional AI-based suspicious-activity analysis of clips, including
  local-only face recognition that can auto-clear a clip's suspicious flag
  for approved household members, and a Backup & Restore tab (6.1.3) that
  saves the library, its analysis, faces and settings into one ZIP — to
  download or to Google Drive — and merges one back in without overwriting
  or duplicating anything.

Almost all work happens inside `blink_clip_downloader/`. **Run all commands
below from that directory unless noted otherwise** (pyright is the exception —
it must run from the repo root, see below).

Target platform is Home Assistant OS (`arch: aarch64, amd64`); it may work on
other HA install types but that's not the primary support target
(see `CONTRIBUTING.md`). The add-on's base image is Debian (`*-base-debian:trixie`,
glibc) as of 4.1.0, not Alpine — PyTorch (a dependency of the optional
computer-vision pipeline, see below) has no wheels for musl/Alpine on any
architecture. Since 6.2.4 (BCD-66) the add-on runs on **Python 3.14.11**, copied
from the official `python:3.14.11-slim-trixie` image's `/usr/local` into the
Dockerfile's final stage — trixie itself only has 3.13, so an `apt-get install
python3` silently ran everything on 3.13. The Debian libraries that interpreter
links against are installed by name (the RUN right after the copy fails the build
if any is missing). CI's `Tests`/`Lint` matrix still has a 3.13.18 leg because
`requires-python` stays `>=3.13`; the 3.14 leg, the `.python-version` file, the
smoke/e2e jobs and the Docker image all use 3.14.11, so bump them together.

## Directory layout (`blink_clip_downloader/`)

- `blink_downloader/` — the actual Python package.
  - `app.py` — `BlinkClipDownloaderApp`, the main run loop/entrypoint.
    A new housekeeping step in `_poll_cycle` goes through `self._steps.run`
    (`poll_steps.py`, BCD-168) so its failure cannot skip the downloads. Retention
    is the one step that waits for another: it is skipped while a failing archiver
    had first claim on the clips, and it always leaves alone the clips the last
    archiving run could not archive (`ClipArchiver.unarchived_paths`, BCD-234).
  - `config.py` — `AppConfig` dataclass; loads `/data/options.json` (HA
    add-on options) into typed config. Also defines per-camera config schema
    (`ai_camera_prompts`, `ai_camera_descriptions`, `ai_car_cameras`).
  - `downloader.py` — Blink API polling + clip download/thumbnail generation.
  - `sign_in.py` (BCD-149) — blinkpy's `start()` returns False for every failure, so
    this watches the HTTP answers (an aiohttp `TraceConfig` on the Blink session,
    scoped to one attempt by a `ContextVar`) to tell a **refusal** from "could not
    be completed". Only a refusal (401 from the REST API, or the password form
    answering 200/202/400/401) may delete `AUTH_FILE` or raise
    `AuthenticationError`, which stops retrying until a restart; everything else
    raises `BlinkUnavailable`, which `app.py` retries with a doubling wait capped
    at 10 minutes. `SignInAuth` overrides blinkpy's private `_oauth_login_flow` so
    a token refresh that failed for a passing reason (network, 408/425/429, 5xx)
    is never followed by a password sign-in; `tests/test_sign_in.py` runs the real
    blinkpy against a fake Blink server, so a blinkpy bump that renames it fails
    there. **Every 2FA prompt that is left is another password sign-in and another code**
    (BCD-194), so only `BlinkDownloader._handle_2fa` decides when: 10 minutes, then an
    hour, then never until **Send a new code** (`/api/auth/2fa/new-code`) is pressed.
    `app._connect_with_retry` adds no wait of its own and the popup stays open
    meanwhile; anything that leaves the prompt sooner sends a code sooner.
  - `database/` — clip library (`ClipDatabase`) against a **PostgreSQL 17
    server bundled and supervised inside this same container** (not SQLite —
    that was replaced in 5.0.0; see the Dockerfile and
    `rootfs/etc/s6-overlay/s6-rc.d/postgresql`, and **Running the bundled
    PostgreSQL** below). New columns on an existing table
    need an `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` in `schema.py`'s
    `_MIGRATIONS`, not just adding the column to `_SCHEMA`'s `CREATE TABLE
    IF NOT EXISTS` — that statement is a no-op for a table that already
    exists, so upgrading installs would never get the new column otherwise.
    A package since 6.0.6 (it was one 3,545-line module): `ClipDatabase` is
    still **one class with an identical public API**, assembled in
    `__init__.py` from one mixin per job — `clips.py` (the library and its
    archive lifecycle), `analysis.py` (verdicts and token spend),
    `detections.py` (boxes, security events, vehicle signatures),
    `faces.py` (enrollments and the bypass audit trail), `assistant.py`
    (the Security Assistant's chats, the report's per-window queries and its
    token spend), `learning.py`
    (feedback tuning, activity baselines, scene drift), `queues.py` (the
    analysis and Drive upload queues), `cameras.py` (battery history and
    carrying a rename across every camera-keyed table), `legacy.py` (the
    pre-5.0.0 SQLite import), `backup.py` (the Backup & Restore tab's
    database half — see **Backup & Restore** below) and `core.py` (pool
    lifecycle), over
    `schema.py` (the DDL) and `sql.py` (pure text/row helpers).
    Mixins rather than sub-objects (`db.clips.get(...)`) so that no caller
    or test had to change. Two rules worth knowing: a method that needs a
    *different* mixin's method goes on `ClipDatabase` itself (only
    `save_analysis` does, writing a verdict plus its detections and events
    together), which is what keeps each mixin independently type-checkable;
    and anything added to `cameras.py`'s rename path must cover **every**
    table with a `camera` column — there are 14, and the count is worth
    re-deriving from `schema.py` rather than trusting, since a missed one
    is this repo's most-repeated bug. Since 6.2.3 (BCD-5) "cover" means
    *decide*: a rename leaves the rows that describe one clip with the name
    the camera had when it recorded it (`cameras.CLIP_HISTORY_TABLES`: clips,
    analysis_results, the two queues, face_recognition_feedback,
    security_events, removed_analysis_usage) and relabels only what names the camera as it is today
    (`_RELABELLED_TABLES`); a rename that changes only capitals relabels all
    of them. `test_a_table_is_either_relabelled_or_kept_with_its_clip` fails
    for a table in neither list. What a camera *learns* (feedback, prompt
    corrections, baselines, anomaly scores) is looked up under the camera's
    **current** name: `learning.py` calls `current_camera_name()`, which the
    app wires to `camera_names.current_camera_name` (the alias chain from
    `camera_name_aliases.json`, stopping at the first name a live camera
    carries; an empty live list during start-up means every alias applies),
    and `BaseAnalyzer.analyze_clip` analyzes under it but hands back the
    clip's own name. `_handle_camera_renamed` updates the alias map *before*
    moving any row so nothing running meanwhile files under the old name.
  - `database/search.py` (BCD-180) — the Library search. `clip_search` holds one row
    of text per clip (camera and tags, the **latest** analysis summary, object labels,
    event types) with a generated `english` tsvector under a GIN index, kept in step
    by **database triggers**, so no writer has to remember it. It is rebuilt from the
    other tables, so it is `TRANSIENT` for backups. The start-up statement only adds
    clips with no row, so changing what a trigger writes or what `document` is made of
    needs the existing rows rebuilt. By date the listing takes matching ids through
    the index; by relevance it joins the table instead, which is several times
    quicker when most clips match. `tests/test_database_search.py` holds searches
    over 50,000 clips under 300 ms. Result snippets are `{"text", "hit"}` pieces and
    are only ever rendered as text.
  - `analyzer/` — AI vision analysis, a package since 6.0.6 (it was a
    single 5,200-line module). `base.py` holds `BaseAnalyzer` —
    everything that is the same whichever provider is configured: frame
    extraction/down-selection, prompt assembly, the vision and security
    layers, prompt-cache/token accounting, verdict parsing, the risk
    override and the face bypass. `ollama_provider.py`,
    `moondream_provider.py`, `anthropic_provider.py`,
    `openai_provider.py`, `huggingface_provider.py` and
    `replicate_provider.py` hold only what differs about talking to one API;
    `factory.py` holds `create_analyzer()`, the only module that knows all
    eight at once. `chat.py` is the shared vocabulary of a *text-only
    question* (`ChatReply`, `ChatError`, `ChatNotSupportedError`,
    `describe_failure`) behind `BaseAnalyzer.chat()`, which the Security
    Assistant calls: Anthropic, OpenAI, Hugging Face and Ollama (and Ollama
    Cloud, which inherits) implement it and set `supports_chat = True`;
    Moondream and Replicate keep the default that raises
    `ChatNotSupportedError`, rather than returning text that looks like an
    answer. A failure's message is built from the exception's *class and HTTP
    status only* — SDK exception text can echo the request. Every provider module carries the `_provider` suffix for
    a concrete reason: **pyright resolves a bare `import <x>` to a
    same-named file in the importing file's own directory** when the real
    package isn't installed, so `moondream.py` doing `import moondream`
    resolved to itself and failed CI — where the optional GPU-only
    `moondream` package is absent — while passing locally, where it is
    installed. `tests/test_module_names.py` guards the whole package
    against that collision now. `__init__.py` is
    a facade: every name the old module exposed is re-exported, so
    `from .analyzer import ...` is unchanged for callers — reach into a
    submodule only for an internal the facade deliberately doesn't
    export. `failure_notes.py` (BCD-72, stdlib only) collects the WARNING+ lines the
    provider modules log while one `analyze_clip` runs (a `ContextVar`-scoped handler on
    `blink_downloader.analyzer`, so a concurrent chat cannot leak in) and
    `describe_empty_response` puts them in the `RuntimeError` for an empty provider reply:
    every provider's `_call_model` logs its real cause and returns `""`, so without this the
    stored queue error (shown in the AI tab's Failed Analyses details) only said "see the
    log". A provider that fails by logging below WARNING would not be captured. The same
    collector, pointed at `blink_downloader.ffmpeg_output`, carries ffmpeg's reason into
    `NoFramesError` (BCD-155): a clip no frame came out of **raises**, never returns a
    result, because a stored "not suspicious" for a clip nobody looked at is an all clear.
    The ones saved before 6.3.0 are removed by `ClipDatabase.drop_unread_verdicts`
    (BCD-214: at start-up, after a restore and after the SQLite import).
    The e2e specs' hand-run analyses of seeded clips with no video go through
    `e2e_fixtures.stand_in_analysis` (frames and provider reply only, listed clip ids only).
    See **AI provider architecture** below.
    An analysis that raises has still been billed (BCD-217): `analyze_clip` records its
    token counters in `ai_spend` and `failed_analysis_usage` (the AI Usage tab's "failed
    attempts"), so a provider must count a reply's tokens as soon as it has them, never
    after the last request of a clip.
    `verdict_text.py` (BCD-157, stdlib only) reads an answer that is not the clean
    JSON asked for: `recover_verdict` takes the `suspicious`/`confidence` still stated
    in broken JSON, and `asserted_keywords` drops a keyword only when every word between
    it and the denial is on an allow-list, so unfamiliar wording still counts -- keep it
    that way, a wrong denial is a missed alert. A JSON-looking answer with no readable
    verdict raises (a failed clip), and `_model_confidence` reads only whole JSON.
    Every frame-by-frame path ranks a frame's answer through
    `BaseAnalyzer._offer_answer`: a prose one through `_offer_prose` (BCD-212), so a
    clear frame cannot hide it, and `False` for one with no verdict, so the clear
    frames cannot clear the clip (BCD-188, BCD-232).
  - `assistant.py` (BCD-9) — the Security Assistant's brain, behind the
    Security Assistant tab: `ContextBuilder` writes a **text activity report**
    (system status, library, cameras and sync modules, battery health,
    security events, face-recognition *counts*, notable and recent clips
    cited as `C1..Cn`) from the database and live state, and `ask()` sends it
    plus a cleaned conversation to the **base** analyzer's `chat()` (never the
    escalation analyzer) and maps `C#` citations back to clip ids. Rules that
    must not erode, each pinned in `tests/test_assistant.py`: **no picture,
    face thumbnail or embedding is ever read or sent** (the report has face
    recognition as counts only, and `chat()` is text-only by signature);
    **every enrolled name is redacted** to "a household member" — in the
    report (`_personalize_summary` writes names into stored summaries), in the
    question and in the history (`redact_names`, whole words, any case). The
    names come from `ClipDatabase.get_names_to_redact`, never from the
    enrollments alone: `analysis_results.summary_names` keeps whom a summary
    names after they are removed from the Biometrics tab (BCD-276);
    stored text is collapsed to one bounded line and the system prompt says
    the report is data, not instructions; a provider that cannot chat says so.
    The model is chosen in `/data/assistant_settings.json` from the provider's
    own fetched list (never typed; the PUT rejects a name outside it), and
    the *provider* is always the configured base one — keep the DOCS wording
    ("the chat model is separate from the main model; the provider is the base
    one") in step. `media_server/assistant.py` is the route side: chats are
    rows in `assistant_chats` (limits `MAX_CHATS`, `MAX_MESSAGES_PER_CHAT`),
    one question at a time (`_assistant_lock`, 429), spend goes to
    `assistant_usage` *before* the chat is written to, so deleting a chat
    mid-answer or later never loses it. Its routes must never be in
    `access_control.TOKEN_ROUTES` (a chat holds a summary of what the cameras
    saw; `tests/test_media_server_assistant.py` asserts it). The assistant's
    rows in the AI Usage numbers carry `assistant: True` and are excluded
    from analysis/clip counts but included in token and cost totals.
  - `protected_assets.py` — the stored form of assets marked on the Assets
    tab (`/data/protected_assets.json`: one entry per asset per camera —
    id, camera, name, `asset_type`, description, zone, enabled) and its one
    validator, `normalize_zone`, which the Vehicles tab's `car_zone` now
    shares. Names and descriptions are cleaned to one bounded line with no
    double quotes, because every one lands inside a prompt in quotes.
    `app.py` reads it once at startup into
    `BaseAnalyzer.update_protected_assets()`; the Assets tab's API writes it
    and pushes each change to the same setter. What a marked asset *does*
    lives elsewhere: the prompt section in `prompt_segments.py`
    (`protected_assets_segment`, part of the cached per-camera prefix), the
    security rules in `security/assets.py` + `detector.py`, and pair
    selection in `vision/pipeline.py`. A camera with nothing marked must
    get byte-for-byte the prompt it got before this existed —
    `tests/test_analyzer_marked_assets.py` holds that.
  - `analyzer/huggingface_provider.py` / `replicate_provider.py` (6.1.2) —
    the two providers whose model list and prices come from the *service*,
    not from this repo. **Hugging Face** is the OpenAI SDK pointed at
    `router.huggingface.co/v1` (the OpenAI-compatible router; `base_url` and
    `hub_url` are constructor arguments precisely so tests run the real SDK
    against a local aiohttp stand-in instead of mocks). Its credential is
    `huggingface_api_key`, falling back to `hf_token`
    (`AppConfig.huggingface_inference_key()`); its model is `org/name` with an
    optional `:cheapest`/`:fastest`/`:<backend>` suffix; prices and the model
    picker come from the router's *public* `/v1/models` catalog
    (`model_catalog.huggingface_*`), consulted by the usage page through the
    optional `BaseAnalyzer.price_for_model()`/`refresh_pricing()` hooks
    *before* the static tables. A 400 about `response_format` is retried once
    without it and never asked again. **Replicate** is plain `aiohttp` against
    its prediction API (no `replicate` package): only *official* models
    (`owner/name`), and every model names its inputs differently (Gemini
    `images`, GPT `image_input`, Claude one `image`), so the model's own
    published `Input` schema is read once (`model_catalog.replicate_input_plan`)
    and the clip arranged to fit it; a one-image model gets one request per
    frame, and a frame with no verdict stops the others clearing the clip.
    The poll URL is built from the prediction *id* and the configured base
    URL, never taken from the response — the request carries the token.
    Replicate's API carries no prices (checked against its OpenAPI spec), so
    `model_catalog._REPLICATE_MODEL_PRICING` holds the per-1M-token rates read
    off each official model's page billing data (`token_input_count` /
    `token_output_count`) on 2026-10-12, matched by exact id ahead of the slash
    rule; `gpt-5.6-sol` is deliberately absent (its page's promo text and billing
    data disagree). Token counts come from the prediction's `metrics`, which
    Replicate's own Go client lists as optional (`input_token_count`,
    `output_token_count`) and its OpenAPI spec does not document — so they are
    read defensively and never estimated; the first prediction that reports none
    is logged once. Re-read those pages before trusting the table after a long
    gap: Replicate does not promise prices are fixed.
  - `model_catalog.py` — per-provider model reference data: which ids can
    see images, which accept a structured-output schema, and per-token
    pricing, plus the small pure functions that read it. Split out of
    `analyzer` because it changes on the providers' schedule, not this
    add-on's; it imports nothing from `analyzer`.
    `lookup_model_pricing` is a *substring* match against the OpenAI and
    Anthropic tables, so it returns `None` for any id containing `/`
    (Hugging Face `org/name`, an Ollama registry path): `Sao10K/L3-8B-Stheno-v3.2`
    contains `o1` and was priced as OpenAI o1 ($15/$60 per 1M) until 6.1.2.
    Replicate's official model ids are the one exception, matched exactly
    (case-insensitively) in `_REPLICATE_MODEL_PRICING` before that rule.
    It also holds the **YOLO generation bookkeeping** (6.2.3, BCD-4):
    `YOLO_CURRENT_GENERATIONS` (26) and `YOLO_DEPRECATED_GENERATIONS` (11),
    `YOLO_SIZES`, `yolo_generation()`, `yolo_replacement()` and
    `yolo_deprecation_notice()`, used by `app._warn_deprecated_yolo` for a
    start-up warning. YOLO11 stays in the two options' `list(...)` schemas
    **on purpose** (Supervisor rejects a saved value its schema does not list,
    so removing it would stop the add-on starting). Since BCD-223 a bare
    deprecated name is **replaced when the model is loaded**
    (`vision/yolo_weights.py`, the one loader both stages use): same size and
    task, in the *oldest* current generation (Brian's call, 2026-12-23: keep
    the size), with the saved option left alone and paths never touched. If the
    replacement cannot be loaded and the old file is already cached, the old
    one is used until restart. YOLO27 is *not* offered yet -- its models are
    not released -- and adding it is an entry in `YOLO_CURRENT_GENERATIONS`
    and `YOLO_SIZES` (its preview lists no "x"), the two schemas and the
    translations; `tests/test_yolo_generations.py` fails if the schemas and
    those disagree.
  - `prompt_segments.py` — the individual blocks a clip-analysis prompt is
    assembled from (time of day, anomaly alert, scene baseline, motion
    trajectory, recent corrections, zone motion, vision hints, output
    rules). Each renders one block from plain arguments and returns `""`
    when it has nothing to say, which is how `_build_prompt` decides
    whether to include it. Same reasoning as `model_catalog.py`: this is
    text reworded on its own schedule, easier to review against the whole
    set of segments than buried in the request/response plumbing.
    `_camera_context_segment` and `_car_protection_segment` deliberately
    stay on `BaseAnalyzer` — both read configured analyzer state, and the
    latter is part of the safety-critical protected-vehicle path.
  - `frame_motion.py` — pure frame arithmetic: grayscale thumbnails,
    inter-frame diff magnitudes/centroids, the scene-baseline thumbnail,
    the motion-trajectory phrase, and the share of a clip's motion falling
    inside a car zone. Same reasoning as `model_catalog.py` — it is image
    math that happens to be *used* during analysis, not part of deciding
    what a clip means, and it imports nothing from `analyzer`. Uses
    `security/geometry.py`'s `point_in_polygon` rather than keeping the
    second, identical copy the analyzer used to carry.
  - `scene_baseline.py` (BCD-124) — how a camera's learned background (the
    16x16 grayscale thumbnail of each clip's opening frame, two per camera:
    daylight and infrared) follows a view that has changed. Stdlib only; the
    database half is `ClipDatabase.record_scene_baseline`. A clip within
    `SETTLED_DEVIATION` (0.02) of the background is averaged in; a clip that
    differs is **never blended** but held as a *candidate* (stored in
    `candidate_thumbnail`/`night_candidate_thumbnail`, with the clips-agreeing
    count in the old `consecutive_deviation_count` columns), and `CHANGE_STREAK`
    (5) clips in a row that agree with each other (within `AGREEMENT_SHARE` of
    their distance from the background) replace the background with their
    average at once, returning `SceneChange.ADJUSTED`, or `MOVED` at
    `DIFFERS_DEVIATION` (0.12, the prompt's alert level) or more, which the
    analyzer logs (`_log_scene_change`). The first version blended half-way
    after each five, so a moved camera was still "differing" ten clips later.
    The numbers rest on a synthetic yard (a 4% sideways shift reads 0.04, 7.5%
    reads 0.07, a 10% exposure change 0.05, sensor noise 0.003); say they are
    judgement calls, not measurements. Two traps: anything added to
    `camera_scene_baselines` must also go in `cameras.py`'s rename copy, and
    only a clip's **first** analysis may teach the background
    (`analyze_clip(learn_scene=...)`, set by `media_server/ai.py`'s
    `_analysis_context`), or Analyze now / Test Analysis on one odd clip
    counts as five clips showing a changed view. A deliberate non-change: a
    moved camera's learned vehicle signature is left alone, because it blends
    toward new sightings by itself and a reset would drop the protected-car
    path to the zone alone.
  - `removed_options.py` (BCD-8) — converts a saved option a release removed.
    Supervisor keeps it in the saved options but leaves it out of
    `/data/options.json`, so it is read from `GET /addons/self/info` and written
    back with `POST /addons/self/options`. Start-up only; never log the reply.
  - `log_text.py` — `loggable()`, which writes out the line breaks in text from outside
    (a camera name, clip id, username) before it goes into a log call, so it cannot start a
    forged line. Stdlib only, so any module can use it; wrap the *outside* arguments of a
    `_LOGGER` call in it, not the whole message.
  - `clip_paths.py` (BCD-190) — which file a downloaded clip is saved as.
    `filename_format` is free text, so two recordings can render to one path;
    **an existing file is only taken to be a clip when something says it is that
    recording** (a library row, the clip ID in the name, a name carrying camera,
    day and second, or identical bytes), and otherwise the clip is saved as
    `<name>_id<clip id>.mp4`. A recording is one camera at one second, so a
    cloud clip and its Sync Module USB copy (different ids) stay one file.
    Library-scan `import-` rows identify nothing. Both download paths in
    `downloader.py` go through `ClipDestinations.claim`, which also keeps two
    concurrent downloads off one path. Anything new that reads a clip's file
    name must allow for the `_id` suffix (`CLIP_ID_SUFFIX_RE`, in `storage.py`);
    retention's layout check tries the name with and without it.
  - `atomic_write.py` (BCD-159, stdlib only) — `write_atomic(path, data, mode=None)`:
    **every file the add-on rewrites whole goes through it** (temporary file beside
    it, `fsync`, `os.replace`), because `write_text` empties the file first and a
    full disk or a kill then loses the settings. `tests/test_atomic_write.py` walks
    the package and fails for any other `write_text`/`write_bytes`/`open(.., "w")`
    until it is listed there with a reason. A test simulating a failed save patches
    `os.fsync` or `os.replace`, not `Path.write_text`. Two secret writers,
    `gdrive_client._write_private` and `AccessControl._save`, keep their own
    temporary-file-and-rename code on purpose: routed through the shared helper,
    CodeQL's clear-text-storage query follows their secrets into it.
  - **A sampled frame is not at `frame index × interval`** (BCD-300): ffmpeg's `fps` filter
    takes slot n from just before (n + 0.5) × interval. `ffmpeg_output.sampled_frame_time`
    is that rule, and `VisionHints.scan_times` / `AnalysisResult.detection_times` carry each
    scanned frame's real time (from its place in the extracted frames) to the stored boxes and
    the alert picture. `scan_interval` is only a spacing, for durations.
  - `ffmpeg_output.py` — reading what ffmpeg wrote: splitting its
    concatenated-JPEG stdout into frames, and condensing its stderr into
    one loggable line. A leaf module (stdlib only) because both
    `analyzer/` and `media_server/` shell out to ffmpeg and need it,
    and `media_server/` importing `analyzer` for two small pure
    functions would drag `aiohttp` and the whole `security` package in
    behind them. Both modules used to carry their own identical copy for
    exactly that reason; same fix as `frame_motion.py` taking
    `point_in_polygon` from `security/geometry.py`.
  - `vision/remote_detection.py` (6.1.2) — `RemoteObjectDetector`, the object-
    detection stage run on Hugging Face's serverless inference
    (`ai_vision_backend: huggingface`) for hardware that cannot run YOLO. Rules
    that must not erode: **it is the only stage that can go remote** (the
    serverless tier serves DETR object detection and *no* depth, box-prompted
    segmentation, pose or audio model — verified against the live Hub API, not
    assumed), so in that mode `VisionPipeline._run_depth_and_contact` neither
    runs nor loads depth/contact and reports both as `unavailable_sources`;
    **it returns `track_id=None`** and nothing mints ids, because
    `security/tracks.py` already treats that as "tracking unavailable" and flags
    the tracks `tracked=False`, which is what keeps the TRACKING hint, "N
    separate people" and routine door use (`_routine_door_use_active` warns)
    from firing on an inferred track; **one failed frame fails the clip's
    detection (`None`), never a partial list** — a frame that was not examined
    reads as an empty driveway otherwise; and **face recognition, enrollment
    data, names and audio are never remote** under any backend. The frames *are*
    uploaded, so `app._remote_vision_active` announces it at start-up, the AI
    tab shows it, and the Biometrics tab's privacy banner says so while it is
    on (`remote_vision` on `/api/ai/status` and `/api/ai/faces`) — keep that
    promise and implementation in step. Its 0.5 confidence floor is this
    add-on's own choice (sent as the task's documented `threshold` parameter in
    the JSON request form, and applied again to the response), not a
    measurement; say so rather than presenting it as one.
  - `moondream_finetune.py` — `MoondreamFineTuneManager`, an async wrapper
    over Moondream Cloud's fine-tuning REST API. **Not an analyzer** — no
    clip, prompt or verdict is involved; it backs the AI tab's Fine-Tuning
    panel and every method swallows transport failures rather than raising,
    since nothing in clip analysis depends on it.
  - `analysis_queue.py` — async queue that feeds clips to the analyzer. It
    claims one clip at a time, **newest recording first**, with the oldest
    getting every fourth turn while new clips keep coming (BCD-177). Anything
    that learns from a clip must therefore not assume recording order: the
    scene baseline and the vehicle signature keep a `learned_until` recording
    time and, once established, ignore a clip from before it.
  - `analysis_watch.py` (BCD-195) — the one notice that analysis has stopped working
    (`ai_outage_alert_minutes`), and the all-clear. The queue only records what each attempt
    did; `check()` once a cycle sends. Only in-schedule, unpaused time counts, one clip
    failing on its own never raises it (three do), and the state is kept in `/data` so the
    all-clear still follows the restart that applies a new API key. The 60 minutes and the
    three clips are judgement calls. Messages are fixed sentences, never exception text.
  - `face_enrollment.py` — the Biometrics tab's enrollment logic, numpy
    only: `FaceCandidateStore` (faces a scan found, held server-side by
    opaque id until enrolled or expired — the browser never sees an
    embedding), near-duplicate suppression, grouping candidates by person,
    and `review_enrollments` (flags a photo unlike the person's others, or
    one that also matches someone else). Its thresholds were measured on
    real faces shrunk to camera size; the comments say what they are.
    `media_server/faces.py` is the route side; `vision/faces.py`'s
    `FaceEmbedder.detect()` finds the faces.
  - `vision/face_models.py` + `vision/opencv_faces.py` + `vision/face_backends.py`
    (6.2.3, BCD-54) — the two face-recognition backends. `ai_face_recognition_backend`
    is `facenet` (default; facenet-pytorch, unmaintained since 2024) or `opencv`
    (YuNet + SFace via `cv2.FaceDetectorYN`/`FaceRecognizerSF`, no PyTorch).
    `face_models.py` (stdlib only) holds a `FaceModel` profile per backend --
    **every number that decides who a face is lives with the model it was
    measured on**: match bar, resemblance, near-duplicate/group/outlier bars.
    FACENET's are the measured ones; OPENCV_SFACE's are conservative guesses
    (`measured=False`, `resemblance_similarity=None`) and **must be re-measured
    on camera footage before any is relaxed**. An unmeasured model gets **no
    unclear-face leniency**: `FaceRecognizer` treats `resemblance_similarity is
    None` as "never set a face aside", whatever
    `ai_face_recognition_ignore_unclear_faces` says. Embeddings from different
    models are never compared: `face_enrollments.model` (default
    `facenet-vggface2`, so existing rows read as FaceNet's) tags each row, the
    recognizer and every enrollment-tab computation read only the running
    model's rows (`list_face_enrollments(model)`), and the tab lists the others
    marked `other_backend` rather than hiding or converting them. Anything new
    that reads enrollments must pass the model. The OpenCV model files come from
    opencv_zoo at a pinned commit into `/data/model_cache/opencv_faces/`, size-
    bounded because GitHub serves an LFS pointer where it cannot serve the file;
    no hash is published to check against, so the add-on logs the SHA-256.
    `is_face_recognition_available(backend)` takes the backend (the OpenCV one
    needs no torch); the e2e/standalone patches of it must accept that argument.
  - `face_outcomes.py` — what face recognition made of a clip, stdlib only
    (the analyzer, which stores it, does not import the optional `vision`
    package): `FaceTally` (faces seen/matched/unclear, how many of the unclear
    were too small to judge, frames unexamined, and whether the set-aside rule
    would clear the clip), `FaceOutcome` (why the
    clip did or did not count as recognized -- **stored values: add, never
    rename**), `classify_face_outcome` and `summarize_face_outcomes`, the
    Biometrics tab's Recognition results panel's totals. Counts and a code,
    never who. Four `analysis_results` columns ride on it (`faces_seen`,
    `faces_matched`, `faces_unclear`, `face_outcome`; `''` means recognition
    examined nothing and the row is left out, which is also every row from
    before 6.1.1), read by `get_face_outcome_counts` -- latest analysis per
    clip, like the Recognized badge -- behind
    `GET /api/ai/faces/recognition-stats`. `unclear` is every face that matched
    nobody without a clear look at anybody, a face under `_MIN_JUDGEABLE_WIDTH`
    included (also counted in `small`, outcome `too_small`): calling those
    "clear" once sent the panel's users off to enroll their own household at
    640px and let them veto routine door use. `classify_face_outcome` takes the
    people count as a required `extra_people` (from `_unaccounted_people`, via
    `BaseAnalyzer._face_stats`) so `unclear_ignorable` -- "the setting would
    count this" -- is only stored when the setting really would;
    `test_what_the_panel_says_the_option_would_do_is_what_it_does` checks that
    both ways, and
    `test_every_outcome_agrees_with_what_the_analyzer_counts_as_recognized`
    is what notices if `_face_match_is_unambiguous` grows another blocker.
  - `security/` — the structured security layer (`events.py`, `tracks.py`,
    `geometry.py`, `zones`/`assets.py`, `vehicles.py`, `detector.py`,
    `sounds.py`, `scoring.py`, `evidence.py`, `narrative.py`,
    `pipeline.py`). `assets.py` also builds the assets marked on the
    Assets tab (`build_marked_asset`), located by their zones; the detector
    runs the same asset rules over each (`DetectionContext.marked_assets`),
    with three per-type properties deciding the differences —
    `handled_routinely` (door/gate/garage/mailbox/parcel spot: touching is
    use, so no contact or reach events), `fixed`, and `impact_applies`
    (vehicle only: knocking on a door is a raised arm at a confirmed
    touch). `examined_asset_key` says which asset the depth/contact/pose
    verdict belongs to (`None` = the vehicle), and the marked-only
    `asset_disturbed` event reads each asset's before/after appearance
    change. Turns
    `vision/`'s per-frame boxes into typed `ObjectTrack`s, deterministic
    `SecurityEvent`s, a 0-100 risk score and an evidence-quality score, and
    renders them as prompt text the AI provider verifies rather than
    re-derives.
    `sounds.py` is the one non-geometric source: it turns the optional
    audio stage's `(label, confidence)` pairs into the three
    heard-not-seen events (`AUDIO_EVENTS`), and the rules around it are
    load-bearing rather than incidental. A heard event is **not damped by
    evidence quality and not offset by the known-person discount** —
    both of those measure the *picture*, and a sound carries from places
    the camera cannot see, so damping by them would mute audio exactly
    when it is the only witness (a dark clip, or nothing in frame). Only
    sounds with a near-zero routine-household rate raise an event at all;
    speech, footsteps, a dog, a car, a door and a power tool stay hints,
    because an event that fires daily is noise wearing a security label.
    For the same reason (BCD-166) AudioSet's general "Glass" and "Smash,
    crash" classes raise nothing alone, since a recycling bin produces both:
    one needs another breaking sound in the same clip ("Shatter", "Breaking"
    or the other of the two, at 15%, a judgement call). So `detect_audio_events`
    must be given every heard label, never the capped three.
    That same test is why `GLASS_BREAK_HEARD`/`GUNSHOT_HEARD` are in
    `BYPASS_BLOCKING_EVENTS` and `ALARM_HEARD` is not (a passing
    ambulance matches it). Correspondingly, `_assess_security` runs when
    there are tracks **or** audio — requiring tracks meant breaking glass
    with nobody in frame produced no event at all, which is most of the
    cases audio exists for. **Imports nothing from `vision/` and no heavy optional
    dependency** — every CV stage's output is reduced to plain numbers
    before it arrives, so the whole layer loads and is tested with no
    torch/opencv installed. `vehicles.py` is the one to read first: it
    decides *which* car in frame is the protected one (zone occupancy +
    a learned per-camera parking position + a learned colour fingerprint),
    and is allowed to answer "none of them", which is what stops a
    neighbour's car being treated as yours.
    `vehicles.identify_protected_vehicle` joins vehicle tracks that are one parked
    car under several ids (`merge_same_place`: never sighted in the same frame, nearest
    sightings overlapping at `tracks.SAME_PLACE_IOU`, the rule `object_counts` uses
    for the chips) *before* scoring, because a car the tracker renamed otherwise ties
    with itself and reads as ambiguous, cutting every event's confidence by 0.6 and
    stopping signature learning. Vehicles only, and only there: never merge people,
    and never feed it into `build_tracks`, whose ids the event rules read.
    `routine.py` is the policy half of **routine door use** (6.1.1,
    `ai_routine_door_use_enabled`, off by default; see the bypass section
    below for why it is safety-critical): `routine_door_visit` says whether one
    `DOOR_USED` event explains the *whole* clip, `flag_can_be_cleared` how
    unsure the model must have been. The measuring half is
    `detector._door_use_event`, behind `DetectionContext.detect_door_use` —
    with the option off no `DOOR_USED` exists at all. Its rules under-claim on
    purpose and each one is pinned in `tests/test_security_door_use.py`: one
    continuous stay; a tracked person with 3+ sightings; "brief" is proved from
    *sparse* frames by adding a sampling gap at each end to the time seen
    (`observed + 2 x interval <= loiter_seconds`), so the wider the spacing the
    less it vouches for; "gone" needs 2 frames *and* 3 s with nobody and a last
    sighting clear of the left/right/bottom border (`geometry.box_touches_
    frame_edge`, else a porch-wide zone turns walking out of shot into going
    indoors); and `_EXPLAINED_BY_A_VISIT` is an **allow-list**, so a new event
    type blocks by default.
    Four rules around the protected car that are easy to break, each pinned
    by a scenario in `tests/test_security_scenarios.py`:
    - **Whether a contact was confirmed is recorded, not re-derived.** The
      detector writes `evidence["confirmed"]` on contact events (and carries
      it onto `retreat_after_contact`) when it grades the contact, *before*
      an uncertain car identification scales every event's confidence by
      0.6. `scoring.py`'s unconfirmed-contact ceiling (a bare 2D overlap may
      not be the reason a clip reaches 75) reads that flag; reading
      `confidence < 0.6` instead held confirmed touches on a no-zone
      single-car camera at 74.
    - **Depth, segmentation and pose examine one subject per clip**
      (`vision/pipeline.py`'s `_select_pair`): nearest by the in-front ground
      gap, and a person within `near_feet` of the car ahead of any animal —
      only a person's contact can reach suspicious/critical.
    - **The far-side rule** (depth "similar" plus an overlapping outline
      counts as at the car) applies only to feet at or above the car's
      ground line. Depth calls most passers-by in front of a car "similar",
      so letting it overrule a visible gap forced alerts on them.
    - **A possible impact's speed-up is in the subject's own heights per
      second** (`max_speed_increase_at`, bar 1.2 = a jog), and only at the
      car. Frame widths made walking away from a parked car an impact on
      any close camera — which also withholds the face bypass.
  - `vision/` — optional, off-by-default computer-vision enhancement
    pipeline, one module per stage since 6.0.6 (it was one 2,490-line
    module, already written as "Stage 1..6 + Orchestrator" banners, which
    is exactly where it was cut): `enhance.py` (OpenCV frame
    preprocessing), `detection.py` (YOLO detection + ByteTrack tracking),
    `depth.py`, `contact.py` (SAM2 segmentation), `pose.py` and `faces.py`
    (local-only face recognition), sequenced by `pipeline.py`.
    Layered on top of `analyzer/base.py`'s prompt pipeline via
    `BaseAnalyzer.attach_vision_pipeline()` — each stage produces a hint
    string appended to the same prompt, never replacing the configured AI
    provider's judgment. Every stage lazily imports its own heavy
    dependency (torch/ultralytics/opencv/transformers/facenet-pytorch) and
    reports itself unavailable rather than raising if missing — none of
    them are required for the add-on's core features to work.
    `detection.py` tracks with a **subclass of ultralytics' `BYTETracker`**
    (`_keep_new_tracks`, registered under its own `tracker_type` by
    `_register_tracker`, BCD-111): stock ByteTrack confirms a new track only
    on the clip's first frame, and ultralytics 8.4.228's postprocess drops the
    unconfirmed ones, so on frames seconds apart anyone who had moved was
    missing from the results (measured: 1 person tracked where plain `predict`
    found 3). The subclass reports them with id -1, which the detector turns
    into `track_id=None` -- the same "tracking unavailable" shape the Hugging
    Face backend uses, which `security/tracks.py` already handles. If a future
    ultralytics changes what the registration relies on, it logs a warning and
    falls back to plain `bytetrack.yaml`. Checked for 8.4.264 (BCD-296): `byte_tracker.py` gained hooks for
    subclasses, but `update()` and the `tracker_type` line still fit, and yolo26n on torch 2.16 gave identical boxes,
    ids and confidences on 8.4.255 and 8.4.264 over six sequences of shifted copies of `bus.jpg`.
    Re-read against ultralytics 8.4.240 (BCD-118): `byte_tracker.py` and
    `bytetrack.yaml`'s `tracker_type` are unchanged, and the new postprocess still passes `update` only
    `feats` for a non-`UltralyticsTracker`; not re-measured with a real model (no torch in that session). Re-read
    against 8.4.253 (BCD-184): `byte_tracker.py` only gained a `use_byte` flag (true for ByteTrack) and the
    postprocess still treats our subclass as before; measured with real yolo26n on torch 2.16, the people and ids
    this stage returns for shifted copies of ultralytics' `bus.jpg` were identical on 8.4.240 and 8.4.253. Re-read
    against 8.4.255 (BCD-249): `byte_tracker.py`, `trackers/track.py` and `bytetrack.yaml` are unchanged, and the
    same real-model comparison gave identical results on 8.4.253 and 8.4.255. Re-read
    against 8.4.265 (BCD-297): `byte_tracker.py` only moved the velocity reset and box update into overridable
    hooks, and the same comparison gave identical results on 8.4.264 and 8.4.265. 8.4.266 (BCD-305) rebuilt ReID:
    `init_track` takes features instead of the frame, which `BYTETracker` ignores (`with_reid = False`), and
    `register_tracker` now rebinds `model.callbacks`, which `predict` hands to the reused predictor, so
    `persist=False` still resets a clip's tracks; the comparison (including two clips in a row) matched 8.4.265. 8.4.272
    (BCD-335) rewrote `Model.predict`'s predictor handling but left `trackers/` alone; boxes, ids and pose keypoints on
    the same six sequences, run twice over, matched 8.4.266 exactly.
    Since BCD-299 the subclass also reports **the matched detection's own box**, never ByteTrack's Kalman
    estimate, which trails far behind a mover on frames seconds apart, so a comparison of boxes across
    ultralytics versions now compares the detector's.
    `face_weights.py` (BCD-132, stdlib only until entered) exists because facenet-pytorch's four
    weight files (`pnet`/`rnet`/`onet` in the package, the VGGFace2 checkpoint downloaded from its
    GitHub release) are in torch's pre-1.6 legacy format and it calls a bare `torch.load`: torch
    2.15 still read that under the 2.6+ `weights_only=True` default, **torch 2.16 does not**, so
    on 2026-12-16 the image (pin `torch>=2.15.0,<3`) started failing every face model load.
    `trusted_facenet_weights()` wraps the model constructors in `FaceEmbedder._load_sync` and
    lets `torch.load` use `weights_only=False` only when the caller did not set it **and** the
    file's SHA-256 is one of the four in `FACENET_WEIGHT_SHA256`; any other or changed file keeps
    the safe default. Bump those hashes with the pinned `facenet-pytorch`. Not tested against a
    real torch 2.16 locally (its wheel host is not reachable from the sandbox): the HA
    integration job's Biometrics specs are what exercise it for real.
    Two support modules, and the rule that goes with them: `runtime.py`
    holds what is genuinely **process-wide** (the single native-import
    lock, the single CV concurrency semaphore, the torch/CPU availability
    checks, the YOLO weights cache dir) and `imaging.py` the pure image
    arithmetic several stages share. Stages reach both **through the
    module** (`runtime.torch_cpu_compatible()`, not a `from .runtime
    import`) — a name import would copy the reference into six stage
    modules, which both hides that there is only one of each and forces a
    test simulating "no torch" to pick a different patch target per stage.
    `__init__.py` re-exports the public surface; a test wanting an internal
    imports it from the stage that owns it.
  - `media_server/` — aiohttp HTTP server: REST API + serves the built Vue
    app as static files (`support.py`'s `_STATIC_DIR`, `app_shell.py`'s
    `_handle_index`). See **Web UI** below — the frontend itself lives in
    `frontend/`, a sibling of `blink_downloader/`.
    A package since 6.0.6 (it was one 3,707-line module, 139 methods on one
    class). `MediaServer` is still **one class with an identical public
    API**, composed in `__init__.py` from **one mixin per tab of the web
    UI** — so the module to open is the one named after the tab you are
    changing: `app_shell` (the SPA, `/health`, Blink auth), `access`
    (direct-port sign-in: the gate middleware, `/login`, the access
    token — see below), `library`,
    `status`, `liveview`, `security_feed`, `ai`, `assistant`, `usage`,
    `camera_configs`, `vehicles`, `assets`, `security_events`, `sync_module`,
    `feedback`, `faces`, `finetune`, `storage`, `automations`, `backup` — over
    `support.py` (middleware, CSP, JSON parsing, paging, shared error
    strings) and `core.py` (`_MediaServerBase`, which declares the
    dependencies and runtime state every mixin reads, so each one
    type-checks alone).
    Things worth knowing before editing it:
    - **Direct Access Sign-In (`direct_access_login`, on by default since
      6.0.8) gates everything that is not ingress.** `access.py`'s
      middleware lets through requests from Supervisor's ingress proxy
      (`172.30.32.2`, matched on the TCP peer, never a header), `/health`,
      `/login` and the favicon; a browser with a valid session cookie
      (a random token with nothing from the request in it, looked up as a
      SHA-256 hash among the sessions kept in `/data/web_access.json`, capped
      at `MAX_SESSIONS` and ended by sign-out — never a value built from the
      username, which is what CodeQL's cookie-injection rule is about; its
      writes must pass a `Sec-Fetch-Site`/`Origin` same-origin check); and a request carrying
      the access token, but **only** to `access_control.TOKEN_ROUTES` — the
      endpoints the Automations tab's generated YAML has Home Assistant
      call. A new endpoint that Home Assistant itself must reach has to be
      added there (and `tests/test_media_server_access.py` fails if an entry
      stops being a real route); anything else is deliberately unreachable
      with the token. Sign-in asks Supervisor's `/auth` (hence `auth_api:
      true` in `config.yaml`). `MediaServer(...)` defaults the option **off**,
      so tests and `scripts/standalone_server.py`'s main e2e backend keep an
      open port; that script starts a second server on port + 1 with it on
      for `frontend/e2e/direct-access-signin.spec.ts`. The CI smoke test
      turns it off, since it reads the API over the direct port with no
      session — so a separate `signin-smoke-test` job in `ci.yaml` (one per
      architecture) boots the built image with the option left at its
      shipped default (on) and runs `e2e/signin_smoke.mjs`: the gate over a
      real published port, the login page under the served CSP, and the
      token opening only its few endpoints. It cannot show a sign-in
      *succeeding*, which goes through Supervisor's `/auth`; the
      HA-integration job can, because it has a real Supervisor and a real
      onboarded owner and leaves the option at its default too. Its
      `assert-signin` step signs that owner in on the direct port, prints
      how `/auth` answers to each way of sending the add-on's token, and
      the ingress sweep asserts `/api/access` reports `via: "ingress"`. The
      call identifies the add-on with `X-Supervisor-Token`, **not**
      `Authorization: Bearer` like every other Supervisor call here:
      `/auth` reads an `Authorization` header as the user's own Basic
      credentials (`tests/test_media_server_access.py`'s fake Supervisor
      rejects the Bearer form for that reason). Real Supervisor confirms it:
      with the token in `X-Supervisor-Token` the owner's password gets a
      200, and with `Authorization: Bearer` the *same* correct password gets
      a 401 — which the add-on would have shown as "wrong password".
      `BLINK_E2E_SIGNIN=1` runs the whole Playwright suite behind the gate
      (`.github/workflows/signin-ui-e2e.yaml`; `standalone_server.py` turns
      it on, `frontend/e2e/global-signin.ts` signs in once). That setup
      asks `/api/access` who the browser is and refuses to continue unless
      it says a signed-in session: a 303 from `/login` alone proves nothing,
      because a server with the gate **off** answers a login the same way,
      and the suite would then pass "behind sign-in" without ever being
      behind it.
    - **HTTPS (`ssl`, 6.1.0) is a second listener, never the first.** The
      direct port and Supervisor's ingress share container port 8099, and
      ingress speaks plain HTTP to it, so that port cannot become TLS (a
      browser trying `https://host:8099` gets an SSL error, which is exactly
      what the option exists to move people off). `tls.py` loads the pair
      Home Assistant keeps in `/ssl` (`certfile`/`keyfile`, names relative
      to it, refused if they resolve outside it) and
      `MediaServer._start_https()` serves the same app on 8100 with it. It
      is **optional by design at every step**: no certificate is generated,
      a bad one or a taken port is an ERROR log and plain HTTP carries on,
      and `_https_port` stays `None` — which is what `access.py` checks
      before sending anyone there, so a failed HTTPS never redirects to a
      dead port. While it is up, only a request that is *signed out* moves:
      ingress, sessions and the access token (Home Assistant's own calls,
      plain `http://`) are untouched, and a password posted to the plain
      port is not read. The redirect is built by appending to the origin,
      not `URL.join` — join re-encodes the query and treats `//host` as a
      different host. No HSTS header: it is per host, not per port, and would
      rewrite Home Assistant's own `http://` address.
    - **Each mixin registers its own routes** via `_register_<area>_routes`,
      called by `_build_app`. Adding an endpoint is one file, not a handler
      here and a route line far away. `tests/test_media_server_routes.py`
      fails if a registrar is never called, if a handler has no route, or
      if one route shadows another — the first of those is a mistake that
      otherwise just makes a whole tab 404 with nothing pointing at why.
    - **Route order is not load-bearing**: aiohttp indexes plain paths ahead
      of `{placeholder}` ones, so `/api/ai/feedback/stats` wins over
      `/api/ai/feedback/{clip_id}` regardless of registration order. That is
      asserted rather than assumed.
    - **A method needing another mixin's method** is expressed as
      inheritance, not a comment: `VehicleRoutesMixin` extends
      `CameraConfigsRoutesMixin` (a car zone *is* a camera-config field) and
      `LibraryRoutesMixin` extends `StorageRoutesMixin` (deleting a clip has
      to delete its Drive copy). A subclass must be listed **before** its
      base in `MediaServer`'s bases or C3 linearization fails. `rename_camera`
      spans four areas (camera configs, Security Feed settings, the vehicle
      zone snapshot, and the Assets tab's assets and frame), so it sits on
      `MediaServer` itself.
    - **`_STATIC_DIR` is anchored on the parent package**
      (`Path(__file__).resolve().parent.parent`), not on `support.py` — a
      plain `.parent` points one directory too deep now and 500s every page.
    - **A test patching a module-level name must target the route module
      that resolves it**, e.g. `media_server.ai._is_moondream_installed`,
      not the package facade. Rebinding a name on `__init__.py` does not
      change what an already-imported route module looks up.
  - `live_view.py` — `LiveViewManager`, backing the Live View tab. Bridges
    blinkpy's live-view session (a proprietary binary protocol relayed onto
    a local raw-TCP socket — not RTSP) through an ffmpeg subprocess into a
    short rolling HLS playlist, served through `media_server/`'s existing
    routes/port rather than a new one (HA ingress only proxies HTTP/
    WebSocket, so the raw TCP socket itself is unreachable from a browser
    regardless). Exactly one session is active at a time; starting a
    different camera stops whichever was active first. A background sweep
    loop enforces an idle timeout and a hard cap per session, on top of the
    frontend stopping its session on unmount (navigating away) — see the
    module's own docstring and `tests/test_live_view.py` for the session
    lifecycle/crash-handling details.
  - Security Feed tab (grid of near-live camera snapshot tiles) has no
    dedicated module — it's a few methods on `BlinkDownloader`
    (`get_camera_snapshot`, reading blinkpy's `camera.image_from_cache`/
    `camera.thumbnail`, never `camera.snap_picture()` — see that method's
    docstring for why) plus routes directly on `media_server/`
    (`/api/security-feed/*`), independent of `LiveViewManager`. Settings
    (`cameras`/`columns`/`refresh_seconds`) persist to
    `/data/security_feed_settings.json`, same convention as
    `vehicle_settings.json`.
    `snapshots.py` (6.1.3) decides which picture a tile may show, and its
    rules are each a real bug. blinkpy caches whatever bytes Blink returned
    for a thumbnail, unchecked, and fetches a given thumbnail once, so a
    picture Blink was still writing stays cached until the camera's next
    event. **A browser draws a JPEG that ends early with no error** —
    Chromium's `img.decode()` resolves (only WebKit's rejects), `complete` is
    true, the natural size comes from the header — and leaves the missing rows
    transparent, i.e. the tile's hard-coded black backing: a tile black under
    its top part, or wholly black, with no text and no *Couldn't refresh*. That
    is why 6.1.2's fetch-then-swap in `SecurityFeedTile.vue` could not cover it
    and why only the server can: `SnapshotKeeper` decodes each new cached
    object once (by identity, in a thread) with Pillow's strict mode before it
    may be served, keeps the last whole picture to show meanwhile, and
    re-downloads the thumbnail at most `RECOVERY_ATTEMPTS` times,
    `RECOVERY_INTERVAL_SECONDS` apart, while the latest is damaged. Pinned by
    tests: a verdict is recorded only after the decode finishes (a cancelled
    request must not mark a picture examined); a per-camera lock means two
    open tabs share one decode and one download; and Pillow's own strictness is
    relied on (`ImageFile.LOAD_TRUNCATED_IMAGES` must stay off — checked in
    ultralytics, transformers and facenet-pytorch, none sets it), which also
    rejects a JPEG missing only its final end marker that a browser would draw.
    The 4 attempts / 30 s are judgement calls, not measurements, and that Blink
    serves unfinished thumbnails (likeliest, since the add-on polls fastest
    right after motion) is inferred, not observed: the symptom was reproduced
    in Chromium and WebKit with cut-short JPEGs, the cause upstream was not.
    A tile with no picture yet says *Loading snapshot…*; its text is a fixed
    light colour because it sits on that black backing (`--muted` is 4.0:1 on
    black in the light theme).
  - `camera_entities.py` + `entity_backends.py` + `ha_core.py` (BCD-181) —
    the connection, queue-count and per-camera entities (suspicious, last
    verdict, last frame). `CameraEntities` decides what should exist and
    keeps it across restarts in `/data/ha_camera_entities.json`;
    `entity_backends.py` publishes it by MQTT discovery through Core's
    `mqtt.publish` when Core has the MQTT integration, else as REST states
    (which vanish on an HA restart, so they are rewritten every minute, and
    have no image). Their ids are a user-facing contract, spelled again in
    the frontend's `recipes/shared.ts` (`cameraSlug` must match
    `camera_slug`). Rules pinned in `tests/test_camera_entities.py`: nothing
    is written while Core is not `RUNNING` (a REST state could take an id
    from an integration still loading), REST states are deleted before
    switching to MQTT, and names are redacted unless `ha_entity_names`.
  - `arming_schedule.py` (BCD-7) — scheduled arm/disarm from the Sync Module
    tab's Schedules card (`/data/arming_schedules.json`, full-array PUT on
    `/api/sync-modules/schedules`, routes in `media_server/sync_module.py`;
    `app.py` builds one `ArmingScheduler` and passes it to `MediaServer` as
    `arming_scheduler`). Rules that must not erode, each pinned in
    `tests/test_arming_schedule.py`: a schedule fires **at most once a day and
    only inside `[time, time + GRACE_MINUTES)`** — a restart after the window is
    *missed*, never run late, because arming or disarming a house at 3am is a
    surprise; a **new or edited schedule starts from now** (the `since` stamp), so
    saving "arm at 22:00" at 22:30 does not arm at once; it uses the same
    `set_sync_module_armed` as the tab's button, so "whole system" never
    re-arms a camera disarmed on its own and a schedule never touches single
    cameras; failures are retried through the window, then settle as *failed* and
    go out through `HANotifier.announce` (sent even with `notify_ha` off).
    Times are the add-on's local wall clock; the tab shows which. The schedule
    list is in `backup/catalogue.py`'s `DATA_FILES` and
    `arming_schedule_state.json` (runtime state) in `LEFT_OUT`. Its routes must
    never be in `access_control.TOKEN_ROUTES`. The e2e backend gets a real
    `ArmingScheduler` that is never started; specs clean up with
    `page.request.put(...)`, never a navigation.
  - `gdrive_retention.py` (BCD-13) — retention days and a size limit for the
    add-on's Drive backups, both **off by default**. It works from a **Drive
    listing**, never the library: local retention deletes the clips row (and the
    Drive file id) first. Rules that must not erode, pinned in
    `tests/test_gdrive_retention.py`: only files at `<backup folder>/<date>/<camera>/`;
    a starred clip's backup is never deleted (nor a suspicious one's with
    `retention_keep_suspicious` on, BCD-228), and if the protected list, the
    database or any page of the listing cannot be read, nothing is deleted;
    files are trashed, never deleted outright; empty folders are left, here and
    when an archive is deleted (BCD-221): under `drive.file` a folder holding the
    user's own files looks empty, so nothing may trash a folder. The size
    limit's default only stops uploads. A trashed backup's queue row becomes
    `expired` so a bulk backup does not upload it again. The two limits
    themselves (`CleanupRules`) are in the leaf module `gdrive_rules.py`, because
    the Drive client saves them and `gdrive_retention` imports the client (CodeQL
    fails a cycle, even one behind `TYPE_CHECKING`).
  - A full Sync Module USB drive (BCD-209): the homescreen then says `memory_full` (a
    third party's observation of a real module, not Blink documentation), which blinkpy
    reads as "local storage off" and skips. `_usb_drive_full` reads the homescreen, and
    `_request_manifest` switches blinkpy's private flag on for that one request only.
    Whether Blink really lists and serves a full drive's clips is untested.
  - USB drive usage (BCD-215, `usb_storage.py`): `.../sync_modules/{id}/local_storage/status`
    is undocumented and only seen on a Sync Module 2 (fronzbot/blinkpy#1351), so a module
    that gives no usable figure must stay invisible: no UI text, sensor, notice or log above
    DEBUG. It is requested on blinkpy's session, not through `blinkpy.api`, which logs an
    ERROR for a 404 and can start a token refresh. Read only.
  - Sync Module tab arming has no dedicated module either: `BlinkDownloader`'s
    `get_sync_module_snapshot`/`set_sync_module_armed`/`set_camera_armed`
    plus `media_server/sync_module.py`. Rules that were each a real bug:
    blinkpy **returns `None` rather than raising** when a request fails on
    the wire, so `_set_armed` treats `None` as failure (502), not success;
    blinkpy only re-reads armed state in its own refresh (once a poll
    cycle), so what Blink accepted is remembered in `_armed_overrides` and
    shown until a refresh that *started after it* completes (`_armed_state`)
    — not written into blinkpy's objects, because a sync-less Mini's
    `network_info` is a computed property and its camera's `arm` is read
    from its sync module's; a camera is armed by the ids the tab was shown
    (`camera_id`/`network_id` in the body; names are not unique across sync
    modules and change on rename, and blinkpy's `blink.cameras` is one flat
    name map), falling back to the name only when no id is sent (Home
    Assistant's YAML sends none); `_sync_modules()` falls back to the
    pre-rebuild map during a topology rebuild the way cameras always did;
    and `armed` must be a real JSON boolean (`bool(body.get("armed"))` made
    a missing key mean *disarm*). "Arm Entire System" deliberately does
    **not** re-arm a camera that was disarmed on its own (DOCS.md says so,
    mirroring the Blink app). Test it against real `BlinkSyncModule`/
    `BlinkCamera`/`BlinkOwl` objects with only `blinkpy.api.http_post`
    faked — a `MagicMock` camera cannot show any of the above.
  - `problem_notices.py` + `poll_health.py` (BCD-158) — what happens when the
    add-on stops doing its job. `ProblemNotices` raises a failed sign-in and
    a pending 2FA code as persistent notifications with fixed ids **whatever
    `notify_ha` says**, sends each once on the mobile/email/
    Discord channels, and dismisses on recovery; anything new that stops
    downloads belongs there, not on `notifier.notify`. A full Drive is raised
    there too (BCD-200), by `GDriveUploadQueue` from the client's saved pause
    reason, so it survives a restart. `PollHealth` answers
    `/health`, which the Dockerfile's `HEALTHCHECK` asks (the add-on linter
    rejects `config.yaml`'s `watchdog:` as obsolete; Supervisor's watchdog
    restarts an unhealthy container): **503 only for a signed-in poll loop with
    no progress for an hour** -- signed out, 2FA and a Blink outage must stay
    200 or Supervisor restart-loops the add-on. A new
    long step inside a poll cycle needs a `beat()` (downloads report through
    `BlinkDownloader(on_progress=...)`). The body is public: state and an age
    only. With the web UI off, `serve_health` answers 8099.
  - `ha_entities.py` — the extra Home Assistant entities the add-on
    publishes beyond `sensor.blink_downloader_status`: the two storage
    percentage sensors (`sensor.blink_local_storage`,
    `sensor.blink_cloud_storage`) and the `blink_clip_analyzed` /
    `blink_camera_battery_low` events. **Those names are a user-facing
    contract** — the Automations tab's builders generate YAML against them
    and users' own automations reference them, so renaming one is a
    breaking change. The cloud sensor is deliberately named for the role,
    not for Google Drive (OneDrive is planned); which backend is in use is
    the `provider` attribute. Pure payload builders plus a thin publisher
    class, so the number-shaping is testable without a notifier; `app.py`
    calls it once per poll cycle and once at startup, and hands its two
    event methods to `analysis_queue.py`/`battery_monitor.py` as callbacks
    rather than letting either import a notifier.
  - `ha_config.py` — writes automations/scripts/scenes into Home Assistant
    for the Automations tab's "Create in Home Assistant" buttons, through
    Core's own config API (`POST /core/api/config/<domain>/config/<id>`).
    Works because Supervisor validates the add-on's token and then
    re-issues the call to Core *as the Supervisor user*, which Core creates
    in the admin group — Core's config views are `@require_admin`, and the
    add-on's own token is never forwarded. Core reloads the domain itself
    via its `post_write_hook`, so this deliberately does not call reload.
    Only those three kinds have a REST config API at all: blueprints,
    helpers and Lovelace are WebSocket-only and `configuration.yaml` blocks
    have nothing, which is why those recipes stay copy-only.
    `normalize_config()` carries the per-kind unwrapping (a script's YAML
    nests its body under its own id; a scene's is a one-item list whose
    `id` Core injects itself). It reports back the **name** Core lists the
    object under, never an entity id: only a script's entity id is its
    object id — Core derives an automation's and a scene's from the
    `alias`/`name`, and several recipe aliases embed the threshold the
    user chose, so the entity id is not predictable from the recipe at
    all (see `created_name`).
  - Rich alerts (6.0.8) — what a suspicious-activity alert carries beyond
    its text, gathered by `rich_alerts.py`'s `RichAlertBuilder` and sent by
    `notification_channels.py`. `alert_media.py` picks the key frame (the
    most prominent detected person, then vehicle, else the busiest frame)
    and stores the phone's copy under `/media/local/...`, because the
    companion app fetches a picture only by a Home Assistant URL;
    `ha_links.py` builds the open-the-clip link through Home Assistant
    (`/app/<slug>/clip/<id>` on 2026.2+, the panel before that — never port
    8099); `alert_actions.py` signs the **Not a threat** button per clip
    and records it through `verdict_feedback.py`, the same function the
    Library's thumbs-down route uses. The tap arrives as a
    `mobile_app_notification_action` event, which is why `event_watcher.py`
    also runs when `watch_ha_events` is off. Two rules: **every part fails
    on its own and the alert still goes out** (a push Home Assistant
    rejects is resent as plain text, a failed Discord upload without the
    picture), and **HA persistent notifications stay text only** (Brian's
    call). A `mobile_app_target` that is not a `mobile_app_*` companion app
    gets the plain push it always got. The frontend half is
    `composables/useClipDeepLink.ts`: `?clip=<id>`, or the route Home
    Assistant's panel reports over its postMessage protocol.
  - `backup/` (6.1.3) — the Backup & Restore tab's logic, split by job:
    `catalogue.py` (what is carried from `/data` besides the database, and
    `LEFT_OUT` with a reason for each thing that is not), `archive.py` (the
    ZIP layout and a reader that trusts nothing in it), `export.py` (making
    a backup), `restore.py` (previewing and applying one) and `staging.py`
    (holding an uploaded file between the steps of a restore). The table list
    and the SQL live in `database/backup.py`; the web API is
    `media_server/backup.py`. **Read "Backup & Restore" below before
    changing any of it** — its rules are what keep a restore from losing or
    doubling data.
  - `zip_journal.py` (BCD-191, stdlib only) — the only writer of the monthly
    ZIPs. Appending overwrites a ZIP's index, so the index is journalled
    beside it first and put back if the append never finished; a new ZIP is
    written as `.part` and renamed. Never open a finished ZIP with mode `"a"`
    or `"w"` anywhere else. `roll_back_unfinished` must only run under
    `ClipArchiver._lock`. A ZIP that will not open is neither written, moved
    nor pruned (its records are kept and it is reported); new clips go to
    `..._2.zip`.
  - `evidence_export.py` + `evidence_report.py` (BCD-182) — the Library's evidence
    package (`POST /api/clips/export-evidence`): original videos, a still each,
    `report.html` and `checksums.txt`. Rules that must not erode, pinned in
    `tests/test_evidence_export.py`: the checksum is of the bytes written into the
    ZIP; AI text and household names are off unless literally `true`; face photos,
    unselected clips and severity scores never go in; every string in the report is
    escaped and it loads nothing; the report never claims more than "unchanged
    since export"; the route is not in `TOKEN_ROUTES`.
  - `archive_cache.py` (BCD-172, stdlib only) — the copies of archived clips made
    to play them (`/data/archive_cache`). Each is footage, so **whatever deletes
    a clip's record must call `remove_copy(clip)` after it** (single and bulk
    delete, deleting an archive, orphan pruning); the folder is also emptied at
    start-up. Clip and picture responses are `Cache-Control: private`. A thumbnail is
    a frame of the footage too: deleting archived clips' records also calls
    `storage.remove_thumbnails` (BCD-231), which keeps one that another record or
    a video still on disk uses.
  - `event_watcher.py` + `ha_motion_sensors.py` (BCD-151) — fast poll on motion. Which
    Home Assistant entities are Blink motion sensors comes from the entity and device
    registries over the watcher's own WebSocket (platform `blink`, device class motion),
    never from the entity id's shape: current Home Assistant names them
    `binary_sensor.<camera>_motion` and owners rename them. The old
    `blink_<camera>_motion` shape still counts, and live camera names are matched only
    if the registry has never been readable (that cannot tell integrations apart). Keep
    `max_msg_size` raised: a large home's registry is over aiohttp's 4 MiB default.
  - `alert_rules.py` (BCD-259) — quiet hours, home/away, minimum severity and
    mutes, set on the Settings tab (`/data/alert_rules.json`; running mutes and
    the last held alerts in `alert_rules_state.json`, not backed up). It only
    decides whether a suspicious-activity alert is **sent**: `dispatch` asks
    once, before building the alert, so outbox retries are not re-judged, and
    verdicts, events and entities are untouched. Holding can hide a real
    intrusion, so everything leans towards sending: all off by default, critical
    gets through unless a camera's rule says otherwise, unknown presence and
    unreadable rules send, and `holds()` sends on any failure. A camera's own
    rule replaces the general one; anything keyed by camera here is carried by
    `rename_camera`. The phone's mute button is signed and dated
    (`alert_actions.py`) and expires after a day.
  - `incidents.py` (BCD-179) — one alert per incident: suspicious clips recorded
    close together (3 minutes of the incident, 30 minutes at most, both on the
    Settings tab) share a notification; later ones update it quietly and only a
    more severe one sounds again. A clip with no rating (`risk_score` 0) is still
    sent on channels that cannot update a message (BCD-281). It changes what is
    **sent**, never a verdict, groups by time only (say nothing about it being the
    same person), and any failure sends the alert on its own. The Security Events
    incident view is computed from the clips on request, so there is no table to
    back up or rename.
  - `alert_outbox.py` + `delivery.py` (BCD-178) — suspicious-activity alerts
    are saved one row per channel (`alert_deliveries`, `database/alerts.py`)
    before they are sent, and retried (30 s, 2 min, then every 10 min, up to
    2 h). Each channel has its own loop; `delivery.py` says which failures are
    permanent (never retried) and words them from exception class and status
    only, so no webhook URL or password is stored. A Home Assistant **400 is
    retried**: Core answers it for a notify service that is not loaded yet.
    A row left `sending` by a restart is sent again (at-least-once). Battery
    alerts and test sends do not use it.
  - `folder_index.py` (BCD-175, stdlib only) — the download folder's size is a
    running total, not a walk: `StorageManager` walks at start, hourly, after a
    library scan, and before the storage limit acts on a count over five minutes
    old. **Anything that writes or deletes a file under `download_path` must call
    `StorageManager.note_changed(path)`** (modules that hold no storage manager
    take a callback: `ClipArchiver(on_change=...)`,
    `MediaServer(on_files_changed=...)`); a missed call is only corrected at the
    next walk. Retention and the thumbnail backfill read the index, so neither
    walks per poll. `tests/test_storage_total.py` checks the total against a
    real walk after each kind of write.
  - `notifier.py`, `notification_channels.py`,
    `digest.py`, `battery_monitor.py`, `archiver.py`, `storage.py`,
    `library_scanner.py`, `tracker.py`, `manifest.py` — supporting modules
    (HA/mobile/email/Discord notifications, daily
    digest, per-camera battery tracking/alerts, cold storage archiving,
    storage quota enforcement, filesystem library scan/reconcile,
    download-session tracking, clip manifest export).
    `tracker.py` also holds each downloaded clip until it is handed over
    (BCD-189: in the library, announced and queued); `app._finish_held_clips`
    retries what a failed step left, so a new post-download step belongs in
    both `_announce_and_queue` and, if safe to repeat, `_queue_held_clip`.
- `frontend/` — the Vue 3 + PrimeVue + Pinia web UI, a separate npm project
  (its own `package.json`/`node_modules`/toolchain). See **Web UI** below,
  including `frontend/e2e/`'s Playwright interaction tests.
- `tests/` — pytest test suite, one `test_<module>.py` per module above, plus
  `conftest.py` with shared fixtures (`base_config`, `sample_clip`,
  `options_file`, `tmp_download_dir`). Its autouse `data_dir` fixture
  points every `/data` path the package holds at a per-test directory,
  found by walking the package's modules and classes, so no test reads or
  writes the real `/data` (which is writable as root or in an HA
  devcontainer, never on CI's runners). That only reaches a module- or
  class-level constant looked up at call time: a `/data` literal inside a
  function, or a constant bound as a default argument, fails
  `tests/test_data_dir.py`. `scripts/standalone_server.py`'s
  `_redirect_data_files` walks the package the same way for the e2e
  backend.
- `scripts/assemble_changelog.py` (repo root, BCD-144) — assembles the changelog fragments, by hand or
  from the `@claude assemble the changelog` comment; see **Changelog fragments**.
- `scripts/standalone_server.py` — boots a real `MediaServer` against a
  seeded throwaway Postgres database with no Home Assistant, blinkpy, or
  Docker involved; the backend `frontend/e2e/`'s Playwright tests run
  against (see **Web UI** below). Not shipped in the Docker image.
- `config.yaml` — HA add-on manifest (options schema, version, ports, maps).
- `pyproject.toml` — package metadata, dependencies, pytest/coverage/pyright
  config.
- `CHANGELOG.md` / `DOCS.md` — user-facing changelog and add-on docs.
  `CHANGELOG.md` is assembled from `../changelog.d/` fragments at release time;
  don't edit it in a pull request (see **Changelog fragments** below).
- `blink_downloader.egg-info/` — **generated** by `pip install -e`; do not
  hand-edit, just re-run the install after changing dependencies or version
  (see below).

Repo root also has `pyrightconfig.json` and `pytest.ini` — these exist so
tools can be invoked from the root the same way CI does.

## AI provider architecture

`analyzer/base.py` defines `BaseAnalyzer` (ABC); eight concrete analyzers
live one provider-family per module, selected via `analyzer/factory.py`'s
`create_analyzer()` keyed on `ai_provider`:

| `ai_provider`     | Class                    | Module                   | Notes                                   |
|-------------------|--------------------------|--------------------------|------------------------------------------|
| `ollama`          | `ClipAnalyzer`           | `ollama_provider.py`     | Local/LAN Ollama server                   |
| `ollama_cloud`    | `OllamaCloudAnalyzer`    | `ollama_provider.py`     | Hosted Ollama Cloud API (subclasses `ClipAnalyzer` — same wire format) |
| `moondream_cloud` | `MoondreamCloudAnalyzer` | `moondream_provider.py`  | Moondream Cloud API, no model selection   |
| `moondream_local` | `MoondreamLocalAnalyzer` | `moondream_provider.py`  | Local moondream package, requires an **NVIDIA/Apple Silicon GPU** (any arch since the 4.1.0 Debian base image switch) |
| `anthropic`       | `AnthropicAnalyzer`      | `anthropic_provider.py`  | Claude vision models                      |
| `openai`          | `OpenAIAnalyzer`         | `openai_provider.py`     | GPT vision models                         |
| `huggingface`     | `HuggingFaceAnalyzer`    | `huggingface_provider.py`| Inference Providers router (OpenAI-compatible); token = `huggingface_api_key` or `hf_token` |
| `replicate`       | `ReplicateAnalyzer`      | `replicate_provider.py`  | Replicate official models over HTTP; input names read from each model's schema |

`MoondreamFineTuneManager` is a separate helper class (not an analyzer) that
wraps the Moondream Cloud fine-tuning API — it lives in
`moondream_finetune.py`, not the `analyzer` package. The model capability/pricing
tables live in `model_catalog.py` for the same reason: both are edited for
reasons that have nothing to do with how a clip is analyzed.

`BaseAnalyzer._build_prompt(camera, ...)` assembles the analysis prompt per
clip. Key detail: **`ai_car_cameras` empty means "applies to all cameras"**
(documented at `config.py` next to the field) — this is a deliberate default,
not a bug, but it means an unconfigured camera silently inherits car-distance
language unless `_build_prompt` explicitly excludes it. When touching the
prompt-building logic, keep the OUTPUT RULES example phrase and any
scenery/location language scoped to what a given camera can actually see —
don't let language meant for one camera (e.g. "the driveway") leak into a
prompt for a camera that can't see that thing.

## The clip list (`clip_list.py`, blinkpy >= 0.26.0)

Blink's cloud stopped returning new clips from the `media/changed` list blinkpy 0.25.9 read
(fronzbot/blinkpy#1354, November 2026). Until 6.2.3 this add-on made the v4 request itself
(BCD-61); since BCD-83 it reads the list through blinkpy 0.26.0's `blinkpy.api.request_clips`
(`POST /api/v4/accounts/{id}/media`, `start_time` + `pagination_key`, entries with no video
dropped, host taken off `media`/`thumbnail`), and `request_videos` is only a compatibility
wrapper over it. `clip_list.py` keeps what blinkpy leaves to its caller: paging by key until a
whole page is older than `since` (`start_time` is not trusted to filter, and blinkpy's own
`Blink.get_videos_metadata` would page a fixed ten pages every poll), `normalise_entry`
(`source` from `event_type`, `duration` seconds from `clip_length_ms`, which blinkpy does not
do), and "complete" versus "failed part way" so the cursor never moves past clips that were
never seen. There is **no fallback to the old v1 list any more** (blinkpy 0.26.0 dropped it),
and the one-time 30-day catch-up of 6.2.3 is gone with the `list_api` marker (an old
`list_api` key in `downloaded_clips.json` is ignored). The quiet-feed warning, the Status
banner, the HA notice, the Library widening and archived-clip browsing stay: they guard
against any future silent feed. `tests/test_clip_list.py` fakes only `blinkpy.api.http_post`
for the one test of the real request.

## Camera config (`camera_configs.json`)

Per-camera `description`, `custom_prompt`, `is_car_camera`, and `car_zone`
live in a single JSON file (`/data/camera_configs.json`) that the web UI
edits directly via `GET/PUT /api/ai/camera-configs` — it is the single
source of truth (not `config.yaml` options). This is a **full-array
replace** on every `PUT`, not a merge: `description`/`custom_prompt` are
edited from the AI tab's Camera Configurations section, while
`is_car_camera`/`car_zone` are edited from the **Vehicles** tab — each of
those two Vue components must round-trip the fields it doesn't own
unchanged, or saving from one would silently clobber edits made from the
other. The `is_car_camera` checkbox is what populates `ai_car_cameras`.

**A camera is matched by name case-insensitively, everywhere.** The clip
history (`get_camera_stats` reports `MIN(camera)` of every spelling it holds),
`camera_configs.json` and Blink can each spell one camera differently
("Front door" / "Front Door"); an exact-spelling lookup misses the saved entry,
so the camera shows defaults — automatic analysis back **on** — and the entry
comes back as a second row. `GET /api/ai/camera-configs` therefore collapses by
lower-cased name and reports Blink's spelling; use `_find_camera_config`
rather than `c.get("camera") == name`, and `_auto_analysis_disabled_for` rather
than `in _auto_analysis_disabled_cameras`. Two related rules: a rename whose
old and new names differ only in capitals makes the entry *being* renamed its
own merge target (`_migrate_camera_configs` once dropped it from the file that
way), and `camera_name_aliases.json` outlives the names it points away from, so
`_effective_camera_aliases()` ignores an alias whose old name a live camera
carries again — applying it saved that camera's settings onto the camera the
old name became. `_merge_camera_config_fields` keeps a switched-off
`auto_analyze` / switched-on `is_car_camera` from either entry, since a default
has no "empty" to fill.

The one car-protection setting that isn't per-camera —
`ai_car_description` — is similarly overridable from the web UI via a
sibling file, `/data/vehicle_settings.json`
(`GET/PUT /api/vehicle/settings`), falling back to the `config.yaml` option
only until that file is first written.

## Web UI (`frontend/`)

The web UI is a **Vue 3 + PrimeVue 5 + Pinia** single-page app, a separate
npm project at `frontend/` (its own `package.json`, `node_modules`,
`vite.config.ts`, `eslint.config.js`). It is **not** an embedded string in
`media_server/` — an earlier version of this add-on worked that way, but
that was fully replaced; the ~2,900-line dead `_HTML` remnant of it was
removed in 5.0.0.

- **Build & serving**: `npm run build` (Vite) writes straight into
  `blink_downloader/static/` — the Dockerfile's `frontend-builder` stage
  runs this before the image is packaged, and `media_server/app_shell.py`'s
  `_handle_index`/`_STATIC_DIR` serve that output. Running the Python test
  suite alone (no `npm run build` first) means `static/` won't exist;
  `_handle_index` reports that clearly (500 + "run `npm run build`") rather
  than serving nothing. Video.js is bundled into the Vue build's own JS
  (`components/library/ClipModal.vue`, `components/liveview/LiveViewPage.vue`), not loaded
  from a CDN. It is **Video.js 10 (6.2.4, BCD-60), a rewrite, not a newer 8**: the `video.js`
  npm package no longer holds a player (its 10.x only throws for v8 patterns), the player
  is `@videojs/html`'s custom elements (`<video-player><video-skin><video>` for the
  Library, `<live-video-player><live-video-skin><hlsjs-video>` for Live View, which needs
  `@videojs/hlsjs-video` + `hls.js` for the MPEG-TS playlist). The media element is a native
  media element, so the components drive it directly (`play()`, `currentTime`, events) --
  there is no `videojs()` player object. Rules worth knowing: `vite.config.ts` lists the
  five tags in `isCustomElement` (exact names, shared with Vitest); the skin's controls are
  in shadow DOM, so only its documented `--media-*` custom properties can be styled (see
  `.player-wrap` in `base.css`); `.player-wrap` is `display: contents`, so the player
  element needs its own `width: 100%` -- in Live View's flex `.player-area` it collapsed to
  0 x 0 without it while the stream played (BCD-89); the skin binds keys while the player has focus (Up/Down
  volume, `L` seek) that this app uses itself, so `ClipModal` listens in the **capture**
  phase and `stopPropagation()`s the keys in `OWN_KEYS` (`library-modal.spec.ts` fails without
  it); Live View asks hls.js for MSE playback everywhere but Safari (`preferPlayback`),
  because Chromium's built-in HLS cannot play the live MPEG-TS playlist; specs mock
  the elements' imports and back the few `HTMLMediaElement` members the components touch
  with mocks (jsdom has no media engine -- `test-setup.ts` stubs `play`/`pause`/`load`); the
  e2e specs play real VP9 media made by ffmpeg because the Chromium Playwright ships cannot
  decode H.264. `e2e/media-fixtures.ts` makes that media (an MP4 clip, a growing fMP4 HLS
  stream) and answers `Range` requests; `video-player.spec.ts` (Library player) and
  `live-view-hls.spec.ts` (Live View through real hls.js) use it. The skin hides its controls
  until the pointer moves over the picture (keys do not wake them), so a spec that clicks one
  moves the mouse onto the player first; the Volume slider sits in a popover over the Mute button.
- **Page-per-tab convention**: each nav tab is a `<TabName>Page.vue` in its
  own `components/<area>/` directory (e.g. `components/vehicles/VehiclesPage.vue`,
  `components/biometrics/BiometricsPage.vue`), composed of the page itself
  plus one or more self-contained "section" components that each own their
  own `load()`/`save()` — see `components/ai/AiPage.vue` for the reference
  pattern (a page component + several independent `*Card.vue`/`*Section.vue`
  children). `ModelsPage.vue` is reference-only — it fetches nothing and is
  simpler, but isn't the pattern to copy for a data-driven tab.
- **Automations tab** (`components/automations/`): five builders inside one
  PrimeVue `Tabs` (`lazy`, so only the open panel exists — a Playwright
  selector never collides with a hidden panel, and a form's edits are lost
  on tab switch by design). The catalogues live in `recipes/` as data:
  `automations.ts`/`scripts.ts` are lists of `Recipe`s (fields + a pure
  `build(values)` returning YAML), `dashboard.ts`/`blueprints.ts` are the
  Dashboards and Blueprints content, `shared.ts` holds the fragments more
  than one recipe emits, and `types.ts` the field model and YAML helpers.
  Adding an automation is a few lines in a catalogue, not another
  hand-written snippet in a template. Everything the generated YAML
  references must be something the add-on really publishes — see
  `ha_entities.py` above. `App.vue`'s `?kiosk=1&tab=<id>` mode exists for
  the Dashboards builder's iframe-card route.
- **On a phone (600px and under) the sidebar is a header bar** (BCD-254): the
  tabs and utility buttons show only in the full-screen menu (the camera
  filter is on the Library page, BCD-264), so a
  phone-width Playwright test opens **Menu** before clicking `[data-tab]`.
  `AppSidebar.vue`'s media query and the one in `base.css` must stay the same.
- **Charts** (BCD-260) go through `components/charts/ChartView.vue` (PrimeVue
  `Chart` over chart.js), which only rebuilds when the data changes, so a poll does
  not redraw it, and takes a written description of the figures for screen readers.
  `palette.ts` holds the series colours (checked for colour blindness on both card
  colours; keep the order, never cycle, fold the rest into "Other") and
  `options.ts` the shared axis, ring and sparkline options. jsdom has no canvas, so
  `test-setup.ts` stubs `primevue/chart`.
- **Nav wiring**: adding/removing a tab touches four places —
  `components/layout/tabs.ts`'s `TabName` type + `TABS` array + a place in
  `MENU` (the menu's sections and order, BCD-261) (a plain
  module, not a named export of `AppSidebar.vue`: `TABS` and the
  `TAB_NAMES` derived from it are runtime values `App.vue`'s kiosk mode
  validates `?tab=` against, and CodeQL cannot see a named export from a
  `.vue` file, so it read `TAB_NAMES` as always undefined),
  `App.vue`'s imports + `<div id="page-X">` blocks,
  `components/icons/paths.ts`'s `ICONS` map (add a `tab-X` entry; icons are
  plain path/rect/circle data, not separate `.vue` files — see `AppIcon.vue`),
  and an `#page-X { overflow-y: auto; }` override in `assets/styles/base.css`
  (grouped with `#page-vehicles`/`#page-assets`/`#page-biometrics`/
  `#page-storage`/`#page-backup`/`#page-liveview`) unless the page's content is certain to always fit
  within the viewport — `.page` defaults to `overflow: hidden` (the
  fixed-height sidebar/content shell), so a page that doesn't opt in just
  clips its content with no scrollbar. The Storage tab shipped without this
  once; it only surfaced via live browser testing under a real Home
  Assistant OS install, not any automated test. Current menu (names and order
  are Brian's, 2026-12-26; never rename a link): **Dashboard** on its own at the
  top (the tab the app opens on, unless the address names a tab or a clip;
  `components/dashboard/`, one `/api/dashboard` call for the clip figures, arm
  state shown only, never switched); **Watch** Library, Live View,
  Security Feed; **Security** Security Events, Security Assistant (tab id
  `assistant`, `components/assistant/`), Vehicles, Assets, Biometrics;
  **System** Status, Sync Module, Automations, Insights (`components/insights/`,
  an overview that writes only `auto_analyze` and `is_car_camera` in the camera
  configs); **Artificial Intelligence** AI,
  AI Usage, Models; **Storage** Storage, Backup & Restore (tab id `backup`,
  `components/backup/`); then Settings (tab id `settings`,
  `components/settings/`) on its own. A closed section is remembered in
  `localStorage`; the icon-only sidebar shows every tab. **A new setting that belongs in the web
  UI goes on the Settings tab** (Brian, 2026-12-26): add a self-contained
  section to `SettingsPage.vue`, built from the shared
  `components/common/SettingsCard.vue` and `SettingRow.vue`. Note the two
  similarly-named tabs are unrelated: **Security Feed** is the grid of
  near-live camera snapshots; **Security Events** is the structured
  security-event timeline (`components/security/`, backed by
  `blink_downloader/security/`). The latter's tab *id* is still `security`
  (`data-tab="security"`, `#page-security`, `components/security/`) —
  6.0.1 renamed only the label and the page heading, deliberately leaving
  the id alone so no selector, route or persisted state had to migrate.
- **Text colours meet 4.5:1 in both themes** (BCD-251).
  `src/theme-contrast.spec.ts` reads the tokens out of `base.css` and checks
  each text token against each surface. Accent-coloured *text* uses
  `--accent-text`: `--accent` is for fills and borders and is under 4.5:1 as
  text on the dark cards.
- **API client**: every backend call goes through `api/<area>.ts` modules
  built on `api/client.ts`'s `apiGet`/`apiPost`/`apiPut`/`apiPatch`/`apiDelete`
  helpers (thin `fetch` wrappers, ingress-path-aware via `env.ts`). Add new
  endpoint bindings there, typed against `api/types.ts`, rather than calling
  `fetch` directly from a component.
- **Light or dark follows the surroundings** (BCD-258, `hostTheme.ts` +
  `stores/theme.ts`). Home Assistant tells a frame nothing about its theme, so
  under ingress the app reads the background colour Home Assistant paints on the
  parent page's `<html>` (its own `meta[name=color-scheme]`, then
  `prefers-color-scheme`, as fallbacks; a cross-origin parent is unreadable).
  Only a pick that differs from the surroundings is stored (`blink_theme`).
  The specs pin a dark device (`playwright.config.ts`); a unit test that
  asserts a look stores one, since jsdom's device is light.
- **Loading and polling** (BCD-176). Only the Library is in the first load.
  Every other tab is `lazy()` (`components/layout/pages.ts`), and the clip
  player too (`components/library/lazyClipModal.ts`); `npm run
  check:first-load` (CI) fails above 300 kB gzipped, so don't import a tab or
  the player statically. A test that opens one awaits
  `vi.dynamicImportSettled()`; in Playwright, `coverage-fixtures.ts` makes
  `waitForSelector('.app-nav-tab.active[data-tab="..."]')` also wait for the
  tab's code, so open a tab that way before adding a route. Anything that polls uses `useVisiblePolling` /
  `createVisiblePoll` (`composables/useVisiblePolling.ts`), never `setInterval`,
  so a hidden page asks for nothing; the two exceptions are Live View's
  keep-alive and the Library's new-clip check while browser notifications are
  on. Files under `/assets/` are cached for a year (their names are hashed) and
  `index.html` is `no-cache`.
- **Pinia stores** (`stores/`): only used for state genuinely shared across
  tabs/components (theme, auth polling, toast queue, confirm-dialog,
  library camera selection, cross-tab refresh signal). Page-owned data
  (fetched lists, form state) stays in local component `ref()`s — don't
  reach for a store just because a page fetches something.
- **PrimeVue usage**: most existing settings-style sections predate a
  PrimeVue-forward convention and use hand-rolled `<div style="...">` markup
  with utility CSS classes (`.btn`, `.card`, `.status-card`, see
  `assets/styles/base.css`) — `Button`/`Tag`/`Dialog` are the exceptions.
  Newer additions (Vehicles, Biometrics, the Automations notification-test
  panel) deliberately lean on real PrimeVue components (`Card`, `Message`,
  `ToggleSwitch`, `FileUpload`, `Select`, `Textarea`, `InputText`) — prefer
  that vocabulary for new UI rather than adding more hand-rolled markup.
  `main.ts` configures the shared theme (`@primeuix/themes`, dark mode via
  `.dark` class on `<body>`).
- **Testing**: Vitest + Vue Test Utils, `*.spec.ts` beside each source file.
  `test-setup.ts` polyfills jsdom gaps PrimeVue components hit
  (`matchMedia`, `ResizeObserver`) — add to it rather than working around
  the crash per-test. Mounting anything using a PrimeVue form component
  (`Select`, `Textarea`, `ToggleSwitch`, `FileUpload`, ...) receives the
  shared licensed PrimeVue plugin from `src/test-setup.ts`; do not install
  `PrimeVue` again in individual specs or Vue warns that the plugin was
  already applied. For a component's own `v-model`/`defineModel`, wire a real
  two-way test harness (pass
  `'onUpdate:x': (v) => wrapper.setProps({ x: v })`) rather than a no-op
  handler — the no-op silently breaks any test that expects selections to
  accumulate across multiple interactions. `PointerEvent`/`MouseEvent`
  position properties (`clientX`/`clientY`, not `offsetX`/`offsetY`) can't be
  set through Vue Test Utils' `trigger(type, options)` for events that
  inherit them from a different prototype (a VTU/jsdom quirk) — dispatch a
  real `new PointerEvent(...)` directly on the element instead when a test
  needs a specific pointer position (see `VehicleZonePicker.spec.ts`).
  A PrimeVue component that owns its own id prop (`InputNumber`, `Select`,
  `MultiSelect`, `ToggleSwitch`) takes `input-id`, while `InputText` and
  `InputMask` are plain inputs that take `id` — mixing the two leaves the
  `<label for>` pointing at nothing, which no test that clicks the element
  directly can see (`RecipeFieldInput.spec.ts` asserts the association
  itself for exactly that reason). `MultiSelect`'s id lands on its hidden
  input, so a Playwright test clicks the widget (`.p-multiselect`) instead.
  The generated-YAML specs parse their output with `js-yaml` (a
  devDependency, test-only) rather than string-matching it — string
  assertions cannot tell valid YAML from a plausible-looking indentation
  bug.
  Coverage threshold is 80% (`vitest.config.ts`), mirroring the Python side's
  `fail_under = 80` — actual coverage on this codebase runs ~98-99%.
- **E2E testing** (`frontend/e2e/`, Playwright's own test runner —
  `@playwright/test`, not Vitest): real interaction tests against a real
  backend — `scripts/standalone_server.py` boots an actual `MediaServer`
  against a throwaway Postgres database seeded with fake clips (12
  "distribution" clips across 3 cameras/3 sources for filter/count
  assertions, 2 dedicated "Test Scratch" clips for star/tag mutation tests,
  and 3 pre-archived clips on real camera names for the Storage tab — see
  the script's `_ARCHIVE_CLIPS` for why reusing real cameras there was
  deliberate — see the script for the exact layout and why mutating tests
  use their own clips) and a real `ClipAnalyzer` pointed at an unreachable port
  (fails fast, `ai_online: false`) so the AI/AI Usage tabs — both gated
  server-side on `analyzer is not None` — have something real to render
  instead of "AI Analysis Not Configured". This is deliberately distinct
  from the root `e2e/` directory, which smoke-tests that the packaged
  Docker container boots at all with no real data (every tab lands on its
  empty state there) — this suite instead proves specific web UI workflows
  actually work end to end against a real frontend+backend+DB round trip,
  the class of bug neither Vitest's mocked `fetch` nor pytest's
  browser-less tests can catch (it has already caught one for real: several
  settings-save endpoints used to return `{"saved": true}` even when the
  file write silently failed — fixed in 5.3.3; see `_redirect_data_files`
  in the script for why `/data` needs redirecting here in the first
  place). Covers Library
  (filter/star/tag/modal, including the clip modal's theater mode/autoplay/
  loop/prev-next-nav/download-link/AI-panel-analyze-now), Vehicles, Status,
  AI (including Test Analysis) + AI Usage, Automations, Sync Module,
  Models, Security Feed, Backup & Restore (`backup-create`/`restore-flow`/
  `restore-rejections`: real downloads and uploads, with backups built byte by
  byte by `e2e/backup-fixtures.ts`), Security (timeline/filters/evidence/open-clip,
  against directly-seeded `security_events` rows — producing them for real
  would need a running YOLO), and Storage (Archived Clips list/expand/
  camera-filter/delete — all DB-backed; Google Drive only as far as its
  disconnected/not-configured state, since exercising a real connection
  needs actual OAuth credentials)
  — also Live View and Biometrics, each via its own unlock trick (below);
  neither is a mock in the sense of faking application logic, just a fake
  data source feeding the real code paths. Security Assistant is
  unlocked by replacing only the paid call: the script gives the real analyzer a
  stand-in `chat()` (`_e2e_chat`) and `fetch_models()`, so the report, the name
  redaction, the chat storage and the usage accounting all run for real, and
  `assistant.spec.ts` reads back, in the answer, what the "provider" was sent.
  Nothing seeded is analyzed, so the server has no clip to cite and that spec
  adds a citation to the real response with `page.route()`. Security Feed is
  unlocked the same cheap way the AI tab is (a real dependency pointed at
  something that fails fast, not a mock): `list_camera_names`/
  `get_camera_snapshot` are narrow callables MediaServer takes regardless of
  blinkpy, so the script wires in a fake camera list plus a real (tiny,
  Pillow-generated) JPEG per camera — one camera deliberately returns no
  snapshot, exercising the "No snapshot available yet" placeholder path
  too. Live View similarly wires in a real `LiveViewManager` with a fake
  `get_camera` whose `init_livestream()` always raises — this exercises
  the camera picker and a genuine (not mocked) `LiveViewError` surfaced as
  a toast through `live_view.py`'s real code path, but actually starting a
  session needs a real Blink stream feeding a real ffmpeg process, out of
  reach here — `live-view.spec.ts` covers the rest (an active session,
  switching cameras mid-session, the server ending a session with an
  error) via `page.route()` mocking the `/api/liveview/*` responses
  instead, the same "mock the API layer, not the application" approach
  `mocked-integrations.spec.ts` uses for Google Drive's connected state.
  Biometrics is unlocked via `_force_face_recognition_available()`
  patching `media_server.faces.is_face_recognition_available` (the route
  module that resolves the name, not the package facade) to always return
  `True` (real dependency: `facenet_pytorch`, part of the optional CV-
  pipeline extra, genuinely absent in this lightweight test environment),
  plus `_E2EFaceEmbedder` standing in for the models themselves: it finds
  the same three deterministic faces in any readable image (two people and
  one too blurred to offer), so the whole enroll flow — scanning a real
  ffmpeg-extracted clip, collapsing duplicate shots, grouping, enrolling
  from server-held candidates, serving the stored thumbnail, recognizing
  the enrolled face on the next scan — runs through the real server code.
  Its 4-d embeddings share a space with the seeded enrollments, chosen so
  nothing matches by accident and one of Riley's photos is flagged by the
  photo review. The Recognition results panel's spec
  (`biometrics-recognition-results.spec.ts`) runs against the real server only
  for its no-figures state ("nothing to show yet", or "saw no faces" on the HA
  run, where recognition looks at a hand-analyzed clip's stand-in frame) --
  nothing seeded may carry a recognition outcome, since
  `approved_faces_seen` rows would break `library-filters.spec.ts`'s "nothing
  seeded has a recorded face match" and any analysis row moves the AI tabs'
  counts -- and answers the one endpoint itself for the figures. The Vehicles tab's zone-drawing
  canvas depends on its background `<img>` firing a real `load` event,
  which needs a real thumbnail file on disk — solved by giving `Test
  Scratch` a real, `ffmpeg`-generated video (the same fixture Biometrics'
  enrollment test needs), not a placeholder file. `vitest.config.ts` excludes `e2e/**` from Vitest's own test
  discovery — the two runners don't overlap. Requires a reachable Postgres
  and `npm run build` having already produced `blink_downloader/static/`
  (see `playwright.config.ts`'s `webServer`, which starts/stops the
  standalone server for you around the whole run — `workers: 1`, since
  every test shares that one backend/database for the whole run, so a
  mutating test must use its own dedicated data rather than touch anything
  a different spec file's assertions depend on, regardless of run order).
  Shared overlay components (`HelpOverlay`/`PromptOverlay`/`TwoFAOverlay`/
  `ConfirmDialog`) reuse the same `.modal-bg`/`.modal-title`/`.modal-close`
  class names as `ClipModal` — scope locators to the specific open modal
  (`.modal-bg.open`) rather than querying those classes unscoped, or
  Playwright's strict mode throws on the multiple matches.
- **E2E coverage** — `npm run test:e2e:coverage` (separate from the fast,
  default `npm run test:e2e`, same relationship as Vitest's `test`/
  `test:coverage`) builds with `VITE_COVERAGE=true`, which switches on
  `vite.config.ts`'s `vite-plugin-istanbul` plugin to instrument `src/**`
  before running the suite — a plain `npm run build` (what the Dockerfile
  actually runs) never sets that env var and ships uninstrumented, verified
  by grepping the built bundle for `__coverage__` and finding none. Each
  test's `window.__coverage__` is collected by a shared Playwright fixture
  (`e2e/coverage-fixtures.ts`, which every spec imports `test`/`expect`
  from instead of `@playwright/test` directly) into `.nyc_output/`, then
  merged and rendered into `coverage-e2e/` (html/lcov/cobertura, same
  reporters as Vitest's own coverage) by `e2e/generate-coverage-report.mjs`
  — **not** `nyc report` itself, which silently dropped all but a handful
  of the real source files when pointed at these externally-collected
  files (confirmed by merging the identical files by hand with
  `istanbul-lib-coverage` and getting the correct, full set) — the script
  calls that same library, plus `istanbul-lib-report`/`istanbul-reports`,
  directly instead. `vite.config.ts`'s `sourcemap` is `'hidden'` only inside
  the `COVERAGE` build (istanbul needs sourcemaps to map instrumented output
  back to source; `'hidden'` generates them without adding a
  `sourceMappingURL` comment to the served JS, which as a side effect also
  quiets `vite-plugin-istanbul`'s own console notice about auto-enabling
  them) — the plain/shipped build stays `false`. CI uploads this report to
  Codecov under its own `e2e` flag (`fail_ci_if_error: false` — never blocks
  CI), but `codecov.yml`'s `project.default` status check is explicitly
  scoped to `flags: [backend, frontend]`, not all flags — istanbul (e2e) and
  v8 (Vitest) count "total statements" differently for the same
  `frontend/src/` files, so leaving `default` unscoped would let the e2e
  flag move the combined backend+frontend score for reasons unrelated to an
  actual regression in either. The `e2e` flag instead gets its own
  `informational: true` status check — visible on the PR, never gates it.
  **A navigation at the end of a test throws that test's coverage away.**
  The fixture reads `window.__coverage__` once, after the test body and its
  hooks have run, and a `page.goto()`/`page.reload()` wipes the counters the
  page had accumulated. A trailing navigation in an `afterEach` — cleaning
  up by driving the UI back to a known state — therefore discards
  *everything* that test exercised, while the test still passes, so the
  symptom is a spec whose target file's coverage does not move at all. Clean
  up over HTTP with `page.request` instead (it needs no page, and is
  faster), or leave state alone when the test never wrote any. The same
  applies to a mid-test reload: only what happens after the last navigation
  is counted, which is a fair price for proving persistence but should be a
  deliberate choice. Two specs were written this way in 6.0.6 and
  contributed zero branches until it was noticed.
  No enforced coverage threshold either — this is a visibility tool for
  "what does this suite actually exercise", not a merge gate.
- Responsive/mobile conventions carried over from the pre-Vue UI still
  apply: grid layouts use `minmax(min(Npx,100%),1fr)` (not bare
  `minmax(Npx,1fr)`) so columns shrink instead of overflowing narrow
  viewports, and anything `position:fixed` (toasts, modals) needs an
  explicit width/left constraint or `calc(100vw - ...)` cap.
- `media_server/` (the Python side of the API) is **not** excluded from
  the Python coverage requirement — new server-side logic needs coverage
  via `tests/test_media_server.py`, typically using the aiohttp `TestClient`
  fixtures already in that file.

### Frontend commands (run from `frontend/`)

```bash
npm run dev            # local dev server
npm run build           # production build -> ../blink_downloader/static
npm run lint            # eslint .
npm run format:check    # prettier --check .
npm run type-check      # vue-tsc -b
npm test                 # vitest run
npm run test:coverage   # vitest run --coverage
npm run test:e2e        # playwright test (needs Postgres; does NOT build - run `npm run build` first)
npm run test:e2e:coverage # same, instrumented -> coverage-e2e/ (slower: full rebuild + per-test collection)
```

CI folds the first six into the existing Python `lint`/`test` jobs
(`.github/workflows/ci.yaml`), gated to run once (the `label == "3.13"`
matrix entry) rather than as a separate job. `test:e2e:coverage`
runs in its own `frontend-e2e` job instead (own Postgres service, not
matrixed).

## Running the bundled PostgreSQL (BCD-173 — read before touching)

- **Home Assistant backups are `backup: cold`** (`config.yaml`): Supervisor stops
  the add-on, copies `/data`, and starts it again. Do not switch to a hot backup
  with a dump in `backup_pre`: Supervisor runs no pre command for a stopped
  add-on, so a cluster excluded from the backup would be missing from it
  entirely, and a copy of a running cluster is not guaranteed to open.
  `backup_exclude` lists only rebuildable caches (never `postgresql`); Supervisor
  matches it with `PurePath.match` against the **host** path, hence the
  `*_blink_clip_downloader/` prefix, which also keeps a same-named directory
  inside `moondream_packages` in the backup.
- **The services are s6-rc ones, not `/etc/services.d`**, because only s6-rc
  honours dependencies: the app (`dependencies.d/postgresql`) is stopped before
  the database, which then gets `SIGINT` (`down-signal`: a fast shutdown;
  SIGTERM waits for every client). The app has `timeout-kill` 20 s and the
  container `timeout: 60`, so a stuck app never costs the database its clean
  shutdown. The bundles are in `s6-overlay/user-bundles.d/` (s6-overlay
  3.2.3.2+).
- **A first start may be interrupted anywhere.** `01-postgres-init.sh` builds the
  cluster in `main.initializing` and renames it into place only when complete;
  the role and database are made by `rootfs/usr/bin/blink-db-ensure`, run by the
  app's service on **every** start against the running server, which only ever
  creates what is missing. A failure there halts the container.
  `tests/test_db_ensure.py` runs the real script; `tests/test_addon_services.py`
  holds the rest.

## Backup & Restore (6.1.3 — read before touching)

A backup is one ZIP: `manifest.json` (a checksum and, for records, a line
count per part), `database/<table>.jsonl`, `files/<name>`. Records are JSON
lines (bytes as `{"$bytes": base64}`), not the database's own files, so a
backup from one release restores into a later one: `insert_rows` names only
columns this database has *and* every row supplies, the rest take defaults.

Rules that are each a real hazard, with where they are pinned:

- **A restore only adds, with one exception.** `BackupTable.history` names the
  learned running totals (hourly baselines, clip lengths, scene backgrounds,
  vehicle positions), where one clip on a new install would otherwise hide the
  backup's whole history: there the row built from more clips wins (`_merge_learned`,
  `TableOutcome.updated`; day and night backgrounds are weighed separately, and a
  column the backup lacks goes back to its default). A tie keeps what is here, so
  a second restore changes nothing. A new learned table must name its counts.
  Baseline hours are matched on one clock: a backup row whose `hour_basis` is
  not `local` (made before 6.3.0) is moved from UTC first (`in_local_hours`).
  Otherwise it never overwrites or deletes what is here, and
  running it twice changes nothing — the add-on is usually already running
  and downloading when someone gets to the tab. A clip id already here is
  left alone *with everything that belongs to it* (`clip_child` tables are
  restored only with a clip this run added, so an analysis is never doubled);
  a clip whose `file_path` another record holds is skipped, except a
  library-scan stand-in (`library_scanner.IMPORTED_CLIP_ID_PREFIX`) with no
  analysis, star or tag, which the real record replaces; everything else
  matches on `BackupTable.key`. Settings are written only where absent unless
  "Replace" is ticked. `tests/test_backup_restore.py` holds each of these,
  including the twice-run and the clip-appears-mid-restore cases
  (`insert_new_clips` is `ON CONFLICT DO NOTHING RETURNING id`, so it knows
  which clips it really added).
- **The preview and the restore are one code path.** `preview_restore` runs
  `restore._Merge` with `apply=False` in a read-only transaction
  (`restore_session(write=False)`); `restore_backup` runs the same class with
  `apply=True`. Never fork the decisions into a second implementation: the
  summary the person reads has to be what the restore does. The routes refuse
  `restore` for an upload whose `archive` is unset, i.e. one `inspect` has not
  passed.
- **Nothing after the database commit may raise.** The merge is one
  transaction (an exception means nothing changed — the routes say so); files,
  the downloader hook and the verification run afterwards and record failures
  in the result. Keep it that way, or a caller that sees an exception will
  believe nothing happened when something did.
- **`clips.media_missing` exists because the archiver deletes rows.**
  `ClipArchiver._archive_month` deletes a clip whose file is gone and
  `prune_orphaned_archives` deletes an archived clip whose ZIP is gone, both
  cascading to its analysis; a metadata-only restore would be erased by the
  next archive run or start-up. A restored clip whose video/ZIP is absent is
  flagged, `get_clips_to_archive` and `get_archived_clip_records` skip
  flagged rows, and `library_scanner.reconcile_restored_media` (called from
  `app._reimport_library`) clears the flag once the file reappears.
  `test_without_the_flag_the_archiver_really_would_erase_them` is the control.
  Any new code that deletes a row because its file is missing must respect it.
- **Chats and the assistant's spend are carried** (`assistant_chats`, keyed on
  id, so a chat already here is left exactly as it is; `assistant_usage`, keyed
  on `recorded_at` + `model`), and `assistant_settings.json` with the other
  settings. Their `TRUNCATE` lists in `tests/conftest.py` and
  `scripts/standalone_server.py` must name them too.
- **What is carried is classified, and tests fail until it is.**
  `tests/test_database_backup.py` fails for a table in neither `BACKUP_TABLES`
  nor `TRANSIENT_TABLES` (with a reason); `tests/test_backup_catalogue.py`
  walks the package for every `/data` path (the way conftest's `data_dir` does)
  and fails for one in neither `DATA_FILES`/`DATA_DIRS` nor `LEFT_OUT`.
  **Credentials are never carried** (Blink, Google, web access secret, alert
  key, `options.json`); `test_no_credential_is_carried` and the e2e spec grep
  for them. `DATA_DIR` in `catalogue.py` is a module constant for the
  `data_dir` fixture's sake — tests must read `catalogue.DATA_DIR`, not a name
  imported from it.
- **Live state is changed through the running object, never its file.**
  `downloaded_clips.json` is held by `ClipTracker` and rewritten from memory on
  every save and at shutdown, so a restore that replaced the file would be
  undone. `MediaServer(merge_downloaded_clip_ids=tracker.merge_downloaded)`
  hands the ids over, called on the event-loop thread (the tracker is not
  thread-safe). Settings files are read at start-up, so the report says to
  restart; do not claim they take effect live.
- **The upload is chunked because ingress is.** Supervisor's ingress handler
  reads a POST/PUT body with `request.read()` and its API app has
  `client_max_size = 16 MiB` (`supervisor/api/__init__.py` `MAX_CLIENT_SIZE`)
  unless the add-on opts into `ingress_stream`, which this one deliberately
  does not (it changes how every POST is proxied). So `PUT
  /api/backup/uploads/{id}?offset=N` takes 4 MiB pieces (`CHUNK_BYTES`), an
  out-of-order piece answers 409 with `received` so a retry after a lost reply
  resumes instead of writing twice, and `RestoreStaging` keeps one upload for
  an hour. Responses over ~4 MB are streamed by ingress, so downloads are
  unaffected. Checked against Supervisor's source, **not** against a live
  ingress here.
- **A hostile or damaged file costs time, not integrity.** `BackupArchive.open`
  allow-lists member names through `catalogue.classify_member` (nothing is ever
  extracted by name), requires the ZIP to hold exactly the manifest's members,
  bounds member count, declared size and record size, and checks every part's
  size, SHA-256 and line count. A backup from a newer format or with unknown
  tables is refused with "update the add-on", never half-read.
- **What a person is told about a bad file is a fixed sentence, never the
  exception's text (BCD-65).** `BackupError(problem, detail)` takes a member of
  `backup.archive.Problem` (the sentence, written once) and the particulars the
  file supplied (a member name, a version) as `detail`, which only `str(exc)` and
  so the log carries. `media_server/backup.py`'s `_failure` answers with
  `PROBLEM_TEXT.get(exc.problem, ...)`, a lookup in a constant dict, and
  `restore._reason` does the same for the restore report. This is also what
  clears CodeQL's *information exposure through an exception* alert on the 422:
  a lookup keyed by the problem has no data-flow path from the exception, where
  `str(exc)` or `exc.problem.value` do. Adding a refusal means adding a `Problem`;
  `test_every_problem_has_its_own_sentence_to_show` and the route test that checks
  a hostile name never reaches the page keep it that way.
- **Not reachable with the access token.** `access_control.TOKEN_ROUTES` must
  never list a `/api/backup/` route (a backup holds face data and settings);
  `tests/test_media_server_access.py` asserts it.
- **Face data and the privacy banner.** `face_enrollments` is the one
  `biometric` table: a backup can be made without it (the "Include enrolled
  faces" switch), and the Biometrics banner says a backup is the one way face
  data can leave the device. A backup is a deliberate exception to "never
  leaves this device", so the banner, `DOCS.md` and the switch must stay in
  step (`BiometricsPage.spec.ts` pins the sentence).
- **Drive upload reuses `GDriveClient.upload_file`** (whole file into memory,
  as for clips) into `<connected folder>/Backups`. There is no restore-from-Drive:
  `drive.file` only shows files the app made, and whether they stay visible
  after a re-authorisation could not be checked without a live account.

The UI side (`components/backup/`) was checked on a width x theme x state
matrix (320-1280px, both themes, six states, axe + overflow probes): the numbers
tables stack at narrow *container* widths (`@container`, not a media query),
numbers are bold in the text colour (the accent colour fails 4.5:1), and the
file picker has no `accept` because PrimeVue's filter rejects silently.

## Face-recognition suspicious-flag bypass (safety-critical — read before touching)

An approved, recognized household member can auto-clear a clip's
suspicious flag (`analyzer/base.py`'s `BaseAnalyzer._face_bypass_applies` /
`_personalize_summary`, wired into `_analyze_clip_locked` right after
`parse_response()`). This is deliberately **all-or-nothing per clip**: it
requires at least one approved match **and zero** unrecognized or
recognized-but-not-approved faces anywhere in the clip's sampled frames
(`vision/faces.py`'s `FaceRecognizer.recognize()` → `FaceRecognitionResult`, via
`_face_match_is_unambiguous`). A single stranger standing next to an
approved family member must still get flagged — **do not loosen this
condition** without equally strong justification; a false bypass here is a
missed genuine intrusion, not a cosmetic bug. `tests/test_analyzer.py`'s
adversarial "stays suspicious when a stranger is also present" tests exist
specifically to catch a regression here.

Since 6.0.7 the identity condition also counts people, not just faces:
`_unaccounted_people` withholds the bypass when object detection
confidently saw more people together in **one frame** than there are
approved names recognized — a stranger with their back to the camera has
no face to be "unrecognized", so faces alone called that clip "only Brian
here". `_people_in_one_frame` is tuned against the opposite mistake, a lone
resident miscounted as two, which costs them a bypass they should have
had: it counts only boxes at 0.5+ confidence, and not one mostly inside a
more confident person box (the same body boxed twice — the commonest
miscount), and takes the per-frame peak rather than track ids (tracking on
frames seconds apart splits one person into several). Measured with the
real detector on 100 real one-person scenes: counting every kept box
miscounted 10 by day and 7 at night; the tuned rule 2 by day (one a man on
a bus advert) and 0 at night, while still catching the second person in
66/50 of 100 real two-person scenes. Re-measure before changing either
constant. It sits inside `_face_match_is_unambiguous`, so the Library badge
and the known-person risk discount follow it too, and
`_personalization_names` applies the same count (the unseen face may be
whoever the summary describes). With detection off it counts 0 and the old
faces-only rule stands.

Since 6.3.0 (BCD-224) that count is **per stretch of the clip** by default
(`analyzer/people_check.py`): a run of sampled frames with somebody in view,
ended by a frame with nobody, needs its own allowed names, and a failed
detector (or one whose frames cannot be placed) means nothing is cleared. It is
never looser than the old whole-clip count (property-tested), which the
`strict_stranger_check` setting restores. Somebody swapping places with a
resident between two sampled frames is still not caught, and how many more
family-only clips stay flagged has not been measured. The same work added the
Biometrics tab's Detection settings window (`detection_settings.py`): the four
settings with an add-on option follow it until changed there
(`/data/detection_settings.json` holds only differences), and an unreadable
file turns clearing off until someone turns it back on there. With `face_bypass_enabled` off a recognized face may
change **no** verdict: no clear, no AI hint, no risk discount, no door
identity. Anything new that lets identity lower a verdict must respect it.

Since 6.0.0 there is a **second** condition: an event in
`security.BYPASS_BLOCKING_EVENTS` withholds the bypass even on a clean
identity match — a recognized person denting the car is still a dented car.
That set is deliberately narrow — `IMPACT_CANDIDATE` and the two heard
events above — and **must not be widened casually** (nor may impact be
enabled for marked assets, or `asset_disturbed`, which is a resident
collecting their own parcel, be added): `CONTACT_CANDIDATE` in particular is what a resident
opening their own car door produces several times a day, so adding it would
make routine household activity permanently suspicious — exactly the
false-positive problem the bypass exists to solve. See the set's own comment
for why each near-miss was excluded.

Since 6.1.1 there is one **opt-in, sanctioned exception** to "any face that
matches nobody blocks": `ai_face_recognition_ignore_unclear_faces` (off by
default; off, the code path is the old one and every strict-mode test pins
it). It lives entirely in `vision/faces.py` --
`FaceRecognizer.recognize(..., ignore_unclear=True)` and its helpers
`_account_unmatched`/`_available`/`_could_be`/`_each_has_their_own` -- and still just sets the
one `FaceRecognitionResult.unrecognized_present` flag that
`_faces_all_approved`, the Library badge, the known-person discount,
`_personalization_names` and the AI hint all read, **so no consumer grew a
branch for it and none should** (`unclear_faces` is a count for the bypass log
line and a yes/no for the hint, nothing else). A face that matched nobody is
set aside only if (1) it is at least `_MIN_JUDGEABLE_WIDTH` (50px) wide and is
a poor look (quality under 0.6, the Biometrics tab's "Good" line, or
`DetectedFace.cut_off`, which quality cannot see) or resembles an *available*
person at `_RESEMBLANCE_SIMILARITY` (0.55, short of the 0.75 match bar), and
(2) it can be assigned to a different recognized person matched in that
frame's neighbourhood (the frame before, itself, the one after) and not
already matched in the frame -- a real one-person-per-face assignment
(`_each_has_their_own`, a bipartite matching), not a head count: a poor look
could be any available person but a sharp, whole face only one it resembles,
so two sharp faces that both resemble only Amy are not both Amy (a count let
that through; `tests/test_vision.py` pins it, and a brute-force oracle written
from the rule's wording agreed with the code on every random clip it was
checked against). Each clause closes a leak that was measured, on
clips rendered from real LFW faces through H.264 and the real MTCNN + FaceNet,
not argued: without "a different person not already in the frame" a stranger
beside a resident cleared 6-12% of such clips; without the neighbourhood, one
arriving after the residents left 3%; a global head count instead of the
local assignment, one taking a resident's place beside the other 4%; without
the width floor a distant stranger beside residents is waved through. As shipped: 0 of 336 stranger clips cleared through the production code path at
each of 640, 960 and 1280px frames (and 0 of 672 more during design, at 1280px),
against resident-only clips going 9% -> 16% at the default 640px, 9% -> 49% at 960px
and 7% -> 62% at 1280px: the median resident face is 84px wide at 1280 and about
42px at 640, so 74% fall under `_MIN_JUDGEABLE_WIDTH` there. The docs say so and
tell users to raise `ai_face_recognition_resolution` with the option. **Re-measure
before changing a threshold or dropping a clause**; `tests/test_vision.py`'s
adversarial cases pin each clause, and a mutation run of the helpers found
every one caught. Privacy is unchanged and must stay so: the hint stays
nameless *and* countless (the extra NOTE is a yes/no), `unclear_faces` is never
sent or put in a prompt (the counts stored with an analysis are `FaceTally`'s:
numbers in this add-on's own database, never names), and
`test_the_prompt_stays_name_free_when_unclear_faces_were_set_aside` plus
`test_build_recognition_hint_says_when_a_face_was_too_unclear_to_identify`
hold that. The rule is *worked out for every clip* (so `FaceTally` can say what
the option would have done, which the Recognition results panel reports) but
only *decides* with the option on; with it off the verdict is the old
"any face that matched nobody, or any unexamined frame, counts", and
`test_the_option_never_changes_what_the_strict_rule_decides` checks that over
hundreds of random clips. Keep it that way: diagnostics must never move a
verdict.

Since 6.1.1 there is a **second clearing path that does not use identity**:
`BaseAnalyzer._routine_visit_clears` (`ai_routine_door_use_enabled`, off by
default, needs a door marked on the Assets tab). It lowers a flag the model
raised *while unsure* when the clip is nothing but one person's brief trip
through the marked door, and it is the only local adjustment that lowers a
verdict without knowing who the person was, so it is built to be harder to
satisfy than the bypass, not easier. Rules that must not be loosened casually:
it runs **after** the face bypass (a clip identity cleared is recorded as that,
`routine_visit_applied` stays false) and never when `risk_forces_alert`; the
model's confidence must be under `ROUTINE_VISIT_MAX_CONFIDENCE` (0.70, or 0.85
with an approved match, or with the camera having *learned* its visits from the
owner's verdicts: `routine.visits_learned`, 3+ visit-only clips marked Not a
threat and no door-visit clip confirmed suspicious, read by
`ClipDatabase.get_door_visit_feedback` and only queried when it could matter --
BCD-96, the 3 and the 0.85 are judgement calls, and learning widens nothing but
that cap) -- the prompt reserves 0.8+ for the plainest findings --
and must be one the model *reported* (`BaseAnalyzer._model_confidence`): the
figure `parse_response` makes up for a model that gives none (0.5, or 0.3 per
keyword) cleared "a person forces the door open" until that was caught;
without an approved match the camera's anomaly score must be under 0.35
(`ROUTINE_VISIT_MAX_ANOMALY`: its rarest two hour bands); both of those last
two face/hour conditions are applied in `_door_use_applies`, **before the model
is asked**, because a visit also reaches the prompt (`narrative._ROUTINE_VISIT_
NOTE` tells the model it is ordinary use of a door) and that would soften the
model's own verdict on a stranger or a 3am clip; and face evidence is
read by `face_outcomes.face_evidence`: a **clear** face that matched nobody
(`seen - matched - unclear`, the count the Recognition results panel calls
unfamiliar), a recognized-but-not-approved person or an unexamined frame always
vetoes -- in `_door_use_applies`, which stops the `DOOR_USED` event (and so the
prompt note telling the model it was ordinary use of a door) from existing at all,
not merely the clear -- while faces too hard to read (`unclear`, a face too small to judge among them) deliberately count for nothing
-- someone at a lock with their back half turned produces exactly those, and
vetoing on them would defeat the feature. The 12 s / 0.70 / 0.85 / 0.35 numbers
are judgement calls, not measurements (no real front-door corpus exists); say
so rather than presenting them as measured. `app.py`'s
`_routine_door_use_active` turns it off, with a warning naming the option, when
Enhanced Detection, the security layer or the temporal scan (`ai_temporal_
scan_frames` of 0 reports durations that are not real, which this rule's whole
test is) is off.

Separately, `ai_risk_alert_threshold` can flag a clip the model called
unremarkable. It is checked *before* the bypass so the two can never
contradict each other (a clip is never reported as both bypassed and
force-flagged), and it is strictly one-directional: it can raise a verdict,
never lower one.

A recognized person's **name never appears in any prompt sent to any AI
provider**, local or cloud (`vision/faces.py`'s `_build_recognition_hint` is
strictly name-free — only a count/fact). The name is only ever used
afterward, entirely locally, to personalize the human-facing summary text
(`_personalize_summary`) — this is what the Biometrics tab's privacy
banner promises, and the promise and the implementation must stay in sync.
`face_enrollments.approved` (per-enrollment, defaults `TRUE`) gates whether
a match counts toward the bypass at all; enrolling ≠ approving forever.
The Biometrics tab stores a small face crop per enrollment (`thumbnail`) —
also local-only, and the privacy banner and DOCS.md say so.

A frame face detection **could not examine** (models unavailable, an
undecodable frame, a model error) counts as `unrecognized_present` in
`FaceRecognizer.recognize` — it might have held anyone, so it can never help
vouch that everyone in a clip is known. `FaceEmbedder.detect()`
returns `None` for that case, never `[]`, precisely so callers can tell it
apart from "no face here"; keep that distinction.

Enrollment and recognition must work at the **same frame width**
(`ai_face_recognition_resolution` → `FACE_RESOLUTION_WIDTHS`, 640px by
default = `ffmpeg_output.ANALYSIS_FRAME_WIDTH`): a face enrolled at one size
matches poorly at another (measured: 2 of 30 recognized when the old picker
enrolled at 480px against 640px recognition, 20 of 30 at matching widths).
The clip scan reads the configured width from `MediaServer`, and each
enrollment records the width it came from (`frame_width`) so the tab can
flag photos a resolution change has left behind.

Personalization and bypass-eligibility are **deliberately different
widths**, both computed in `_analyze_clip_locked`: `_face_bypass_applies`
(approved-only, all-or-nothing) still gates the safety-critical suspicious-
flag clear, unchanged. `_personalization_names` is wider — approved *and*
recognized-but-not-approved names both count, as long as no genuinely
unrecognized face also appears — because rewriting "A person" to someone's
actual name is a cosmetic text rewrite, not a safety decision, so a
household member whose per-enrollment "Approved for bypass" is off (e.g. a
nanny) still gets named in their own routine clips. Do not collapse these
two into one condition again — that's the bug this distinction fixes.

## Tickets, commits and pull requests (Brian's rules — apply to every agent and skill)

These rules are the same for people, Claude sessions and every agent in `.claude/agents/`. The
`pr-reviewer` and `ticket-planner` agents check them; `.github/copilot-instructions.md` and
`CONTRIBUTING.md` repeat them in short.

- **A Jira ticket first.** Every branch, commit and pull request has a ticket in project BCD,
  created before the work starts. The key prefixes all three: branch `BCD-12-short-name`, commit
  subject `BCD-12 Short message`, PR title `BCD-12 Short title`. Jira's automation matches on the
  key, so a branch such as `claude/...` does not link.
- **A commit message is ONE line**, and it starts with the ticket key. No body, no paragraphs, no
  bullet lists, no trailers. A second sentence belongs in the pull request description, not in the commit.
- **Pull requests are independent unless the user says otherwise.** The user, not the agent, states
  whether work is grouped or stacked, and an agent never restructures, restacks, closes or redoes
  PRs without asking. Whatever the user says, **every PR is based on and targets the release branch**
  (`feature-version-X-Y-Z`), never `main` and never another PR's branch, so each one can be merged
  alone, then reviewed and CI-tested on the release branch. When the user asks for a group of related
  PRs, the group is still one independent PR per ticket, each created from the latest release branch
  and each targeting it, and none may need another one merged first to build or pass CI. Only the
  finished release branch gets a PR to `main`.
- **A branch that changes only documentation ends in `-no-ci`.** If every changed file is a Markdown file
  or is under `.claude/` or `docs/` (exactly what the `No-CI guard` allows), name the branch
  `BCD-12-short-name-no-ci` so CI is skipped; the pull request title and commits are unchanged. Never use
  the suffix for a branch that touches anything else, since the guard fails it.
- **History is linear.** No merge commits: rebase the ticket branch onto the release branch before
  the first push. Never copy a commit from another ticket's PR. Force-push only with the user's explicit yes.
- **Every user-facing change adds a changelog entry** so users can see what changed: a fragment
  `changelog.d/<KEY>.<feature|notice|improvement|bug|dependency|release>.md` (see **Changelog fragments** below). Never edit
  `CHANGELOG.md` in a pull request. Only a pull request that changes nothing but `.github/` files, or one
  labelled `skip-changelog`, is exempt.
- **An issue found during a review or while working gets a Jira ticket before it is fixed.** Create the
  ticket first, then fix it on its own branch (`<NEW-KEY>-...`, from the release branch) with its own
  PR; do not slip the fix into the current PR. If the user asked only for a review, report the finding
  with its ticket and leave the fix to that ticket's PR.
- **Done means green.** A ticket is not done until its PR is up, every CI check is green and every
  CodeQL / github-advanced-security comment is resolved; fix failures until they are.

## Development workflow

All commands assume you're in `blink_clip_downloader/` unless stated
otherwise. Install once per environment:

```bash
pip install -e ".[test]"
```

### Tests

```bash
python -m pytest -q                                              # quick run
python -m pytest --cov=blink_downloader --cov-report=term-missing # with coverage (what CI runs)
```

- `asyncio_mode = auto` (set in `pyproject.toml`/`pytest.ini`) — async test
  functions don't need `@pytest.mark.asyncio`.
- Coverage `fail_under = 80` (`pyproject.toml`), enforced in CI. As of v3.0.4
  the whole package is included (no per-file omits beyond `tests/*` and
  `__main__.py`) — don't add new omits to dodge coverage on a file, add tests
  instead.

### Lint / format

```bash
ruff format --check .
ruff check .
```

CI installs `ruff==0.17.8` (`.github/workflows/ci.yaml`, pinned since 5.2.0 —
it used to install unpinned and would periodically drift from whatever
version was installed locally, causing CI-only lint failures on rules like
import sorting that changed behavior between ruff releases with no config
change on our side). Match that version locally
(`pip install "ruff==0.17.8"`) rather than whatever `pip install ruff` pulls
latest — if you do need to bump it (e.g. to pick up a new rule on purpose),
bump both this pin and the CI workflow's in the same change, not just one.

### Type checking

Pyright config (`pyrightconfig.json`) lives at the **repo root**, not inside
`blink_clip_downloader/`, so it must be invoked from there:

```bash
cd /home/brian/ha-blink-clip-downloader
pyright --project pyrightconfig.json
```

### YAML lint

Also run from the repo root (uses the root `.yamllint`, line-length max 120):

```bash
cd /home/brian/ha-blink-clip-downloader
yamllint .
```

### Security scan (bandit)

Config lives in `[tool.bandit]` in `blink_clip_downloader/pyproject.toml`
(tests excluded; B101/B608 skipped with rationale documented there). Run from
the repo root, mirroring CI:

```bash
cd /home/brian/ha-blink-clip-downloader
bandit -c blink_clip_downloader/pyproject.toml -r blink_clip_downloader
```

Needs `pip install "bandit[toml]"`. For a genuinely-false-positive finding,
prefer a per-line `# nosec B<id>` with a brief comment; a config-level skip
is only for rules that can't be suppressed per-line (B608 on multiline SQL
f-strings) or are wrong for this project wholesale (B101 asserts).

### Before declaring any task done

Run, in this order, and fix everything before reporting completion:

1. `ruff format --check .` and `ruff check .` (from `blink_clip_downloader/`)
2. `yamllint .` (from repo root) — only relevant if YAML files changed
3. `pyright --project pyrightconfig.json` (from repo root)
4. `bandit -c blink_clip_downloader/pyproject.toml -r blink_clip_downloader`
   (from repo root)
5. `python -m pytest --cov=blink_downloader --cov-report=term-missing -q`
   (from `blink_clip_downloader/`)
6. `npm run lint` and `npm run format:check` (from `frontend/`) — ESLint and
   Prettier
7. `npm run type-check` (from `frontend/`)
8. `npm run test:coverage` (from `frontend/`) — Vitest; `npm test` is only a
   substitute for a quicker pass without coverage, not a replacement for this
   step

Always run all eight, not just the ones for whichever side you touched —
cheap enough to run every time, and it catches cross-side breakage (e.g. a
backend API shape change breaking a frontend type) that a "only run if X
changed" rule would miss.

This mirrors the `lint` and `test` jobs in `.github/workflows/ci.yaml` — if
these are clean locally, CI's lint/test jobs will pass. (CI also has `build`,
`smoke-test` and `signin-smoke-test` jobs that build/run the actual Docker
image — including the frontend build — and Playwright e2e smoke checks in
`e2e/`; those aren't
practical to run per-change but are worth being aware of if a change touches
`Dockerfile`, `rootfs/run.sh`, `frontend/vite.config.ts`, or add-on startup
behavior. The `build` job also Trivy-scans the built image on both arches,
gated to HIGH/CRITICAL vulnerabilities **with a fix available**. The
Dockerfile's OS-package layer (`apt-get update && apt-get upgrade -y &&
...`) re-runs against current Debian security patches at most once per
UTC day via its `APT_CACHE_BUST` build-arg (fed by a small step in both
`ci.yaml` and `build.yaml`) — without it, CI's Buildx cache (`type=gha`,
scoped only by architecture, shared across every branch/PR/release) would
otherwise reuse that layer's first-ever-build package versions forever,
since the RUN instruction's own text never changes. So a genuine Trivy
failure on an already-fixed CVE should now resolve itself on the next
build after a UTC day boundary with no action needed; only add a
`.trivyignore` entry as a last resort (no fix available yet upstream, or
a finding that's a genuine false positive) with a dated justification
comment.
CI also runs a `sonarqube` job (`SonarSource/sonarqube-scan-action`,
config at the repo root's `sonar-project.properties`) against SonarCloud —
which isn't practical to run locally since it needs a `SONAR_TOKEN` and
network access to sonarcloud.io; skipped automatically for PRs from forks,
which don't have repo secrets. The scanner only uploads its analysis, so a
second job, `SonarCloud Issues` (`sonarqube-issues`, which `needs` the scan and is
handed the scanner's `report-task.txt` as an artifact; `scripts/ci/sonar_new_issues.py`,
tested by `tests/test_sonar_new_issues.py`), waits for SonarCloud to process it,
lists the open issues on the new code (rule, `file:line`, message, link) in the
log, the job summary and PR annotations, and **fails for a pull request that has
any** (a push to `main` lists them without failing). It also lists, for fixing
along the way and without deciding the result, the security hotspots still to
review and the issues already open on the base branch (SonarCloud only analyses
`main`, so for a stacked PR that list is a notice that there is none). Read
that list instead of opening SonarCloud, and fix them before declaring a task
done. The quality gate's own conditions (coverage, duplication) are printed but
do not decide the job's result, and whether a red job blocks a merge is branch
protection's call.
Before pushing a follow-up you can read the same list yourself:
`https://sonarcloud.io/api/issues/search?componentKeys=brianbaggs35_ha-blink-clip-downloader&pullRequest=<n>&issueStatuses=OPEN,CONFIRMED&inNewCodePeriod=true`
(the project is public, so no token is needed for reading it).

Two more scanners run as their own workflows and report to Security > Code
scanning. `codeql.yaml` runs CodeQL (`security-and-quality`, no build) on the
`actions`, `javascript-typescript` and `python` languages, and prints what it
found in the log and summary through `.github/scripts/codeql-report.sh`; it
needs GitHub's *default setup* for code scanning to stay **off**, or the upload
is refused. `zizmor.yaml` audits `.github/workflows` and **fails on any
finding**: a new or edited workflow must pin every `uses:` to a full commit SHA
with the version after it (`@<sha>  # v1.2.3`, two spaces for yamllint), give
a checkout `persist-credentials: false`, set `permissions:` per job, and never
put a `${{ }}` expression inside a `run:` script (pass it through `env:`). Run
`pip install zizmor==1.34.0 && zizmor --offline .github/workflows` before pushing
a workflow change (CI also runs its online audits, which need a token). A
finding that is deliberate gets `# zizmor: ignore[<rule>] <why>` on its line,
as the pinned `npm install -g npm@...` steps do.

CI's `frontend-e2e` job runs `npm run test:e2e:coverage` (Playwright, see
**Web UI**'s E2E testing/E2E coverage bullets) — unlike `build`/
`smoke-test`, this one *is* practical to run locally (no Docker: just a
reachable Postgres, the same prerequisite `pytest` already needs) — worth
doing whenever a change touches Library, Vehicles, Status, AI, AI Usage,
Automations, Sync Module, or Models (their page components, their API
routes, or `media_server/`'s handlers for them), since that's this
suite's coverage so far. Plain `npm run test:e2e` (no coverage
instrumentation, and it reuses an existing `npm run build` instead of
always rebuilding) is faster for a quick local check; CI always runs the
coverage variant.

**A branch whose name ends in `-no-ci` skips CI and still reports it as passed**
(for example `BCD-99-add-agent-docs-no-ci`), for a PR that only changes documentation or agent files. Two
mechanisms, chosen by whether the job has a matrix. A job **without** a matrix (`frontend-e2e`, `sonarqube`,
both `signin-smoke-test` jobs, `ha-integration-test`, the sign-in UI e2e, `zizmor`, the Changelog check, the
Claude review) carries `if: ${{ !endsWith(github.head_ref || github.ref_name, '-no-ci') }}` at job level, and a
skipped job counts as passed for a required check. A job **with** a matrix (`lint`, `test`, `build`,
`smoke-test` in `ci.yaml`, `analyze` in `codeql.yaml`) must **not** be skipped at job level: GitHub reports
that under the unexpanded name (`Tests (${{ matrix.label }})`), which never satisfies the required
`Tests (3.13)` and shows up as a skipped placeholder on every normal PR too. (BCD-94's `skip-*` stand-in jobs
did exactly that; BCD-97 removed them.) Instead the workflow sets `NO_CI` in its top-level `env:` and **every
step** of those jobs carries `if: ${{ env.NO_CI != 'true' }}` (ANDed into an existing `if:`, e.g.
`failure() && env.NO_CI != 'true'`; `env` is not available in a job-level `if:`), so the job runs, passes in
seconds and has its real name. A step you add to one of those jobs needs the guard, and a job that `needs` one
of them must carry the job-level guard (otherwise it runs against artifacts that were never built). The ruleset
on `main` requires `Tests`/`Lint & Quality Checks` (3.13 and 3.14), `Build Add-on Image` (amd64, aarch64),
`Frontend E2E Tests (Playwright)` and `HA Supervisor Integration Test`; the other checks are not required.
Never name a branch this way when it changes code: since BCD-110 the `No-CI guard` workflow
(`no-ci-guard.yaml`, `scripts/ci/no_ci_guard.py`, tested by `tests/test_no_ci_guard.py`) fails a `-no-ci` pull
request that comes from a fork (the branch name is the fork author's to choose) or that changes any file other
than a Markdown file, something under `.claude/` or something under `docs/`. It is skipped on every other
branch and is not a required check, so it is Brian's call whether to make it one.

`claude.yml` (the `@claude` comment trigger) runs from the **default branch's** copy of the file, because
`issue_comment`, `issues` and `pull_request_review*` events always use `main`'s workflows, so a change to it
does nothing until it has reached `main` (with a release PR). It uses the `ANTHROPIC_API_KEY` repository
secret (not `CLAUDE_CODE_OAUTH_TOKEN`). **No code review runs from GitHub** (BCD-271 removed the
comment-triggered `claude-code-review.yml`; Brian asks for reviews in a Claude session instead), so don't add
a review workflow back without being asked. `claude.yml` also skips a pull-request comment that starts with
`@claude review`, so that comment starts nothing.

A separate workflow, `.github/workflows/ha-integration.yaml`, installs the
add-on into a *real* Home Assistant Supervisor + Core (the official
`ghcr.io/home-assistant/devcontainer` image, not just a bare `docker run`
of the built image) and drives the real ingress-proxied UI with
Playwright — the only CI coverage of the actual app↔Home Assistant
integration boundary (Supervisor discovery/build/install/start, the
ingress panel, real ingress routing, a real round trip through Home
Assistant's own API via the Automations tab's "Send test HA notification"
button, and Supervisor-captured logs rendering on HA's own Settings > Apps
> Log page — see `e2e/ha_integration_smoke.mjs`'s `checkHaNotification`/
`checkAddonSupervisorTabs`), which `build`/`smoke-test` above don't touch
at all. After those production-mode integration and durability checks, it
also seeds the same deterministic data used by `frontend/e2e/` and runs that
existing Playwright suite through the real ingress. A final, explicitly
CI-only service restart substitutes only the external Blink camera/auth/
Sync Module/Live View/face-model collaborators; the add-on's HTTP routes,
database, browser, Supervisor, and ingress remain real. The Direct Access
Sign-In spec targets the add-on's mapped direct port instead of ingress, so
it can verify the real Supervisor-backed sign-in gate; the
remaining interaction specs run through ingress. Three checks are worth
knowing about specifically, because each
guards something no other suite can see:
`checkMediaThroughIngress` (in the post-seed pass) asserts a **206 with a
correct `Content-Range`** for a `Range` request — the player needs that to
seek, and ingress silently dropping it would break scrubbing for everyone
while the clip still appeared to play; it needs the real files
`ha_integration_setup.sh seed-media` generates with the image's own ffmpeg,
since the seeded rows alone leave every media endpoint at 404.
`checkAppHeadersThroughIngress` asserts the CSP survives the proxy with
`worker-src 'self' blob:` intact — its absence once broke Live View with a
black frame and no error outside the console — and that `__HAROOT__` was
substituted. And `starAClipThroughIngress` + `assert-clip-starred` are one
pair: the first stars a clip in the real UI, the second reads that row back
*after* the container is recreated, which is the only assertion anywhere
that a change **a user made** survives an update (the other two durability
checks re-read a settings file and rows the job inserted itself).
`restart` also checks the stop's log (app first, then a completed fast
PostgreSQL shutdown), and `assert-backup-restores` takes a real Supervisor
backup, changes the database and restores it — the only checks of
`config.yaml`'s backup settings and of the services' shutdown order.
Deliberately separate from `ci.yaml` and
informational-only (not required/blocking), since it depends on
Supervisor/devcontainer infrastructure this repo doesn't control — see
that workflow file's own header comment for the specific known upstream
risks it's built to tolerate. AppArmor confinement itself is deliberately
**not** exercised here — the job installs a separate copy of the add-on
(under `github.workspace`, deliberately **not** `runner.temp`) with
`apparmor: false` forced into that copy's `config.yaml`
(`prepare-addon-copy`), never the real repo files. This was a deliberate
retreat, not a shortcut taken casually: a real, ecosystem-standard fix
(`network unix stream,` etc., matching Supervisor's own reference profile)
for a genuine confinement failure (s6-ipcserver-socketbinder denied)
didn't resolve it on a real run, pointing at this nested Docker-in-Docker
CI environment not faithfully reproducing real HAOS AppArmor enforcement
rather than an actual bug in the add-on's profile — see the workflow
file's header comment and `blink_clip_downloader/apparmor.txt`'s git
history around 2026-09-08 before attempting this again; don't re-edit that
file for a CI-only problem without a real HAOS host (or at least a kernel
with `CONFIG_SECURITY_APPARMOR` actually enabled — this dev sandbox's
doesn't, confirmed via `/sys/module/apparmor/parameters/enabled`) to
validate against, and prefer extending the CI-only bypass over touching
the production profile again on circumstantial evidence alone.
`scripts/ci/ha_integration_setup.sh`'s subcommands (`prepare-addon-copy`/
`wait-docker`/`serve-local-image`/`wait-core`/`discover`/`install`/`start`/
`restart`/`assert-clean-log`/`assert-persisted`/`assert-version`/
`assert-backup-restores`/
`enable-ingress-panel`/`configure-frontend-e2e-options`/
`seed-frontend-e2e`/`enable-frontend-e2e-fixtures`/`diagnostics`) can each
be run independently against an already-running container for local
debugging, and
`scripts/run-act-ha-integration.sh` runs the whole workflow locally via
`act`, mirroring `scripts/run-act.sh`'s conventions for `ci.yaml` but with
one addition specific to this job: `--bind`, required because
`prepare-addon-copy` creates a new directory mid-job that a later sibling
`docker run` needs to see on the real host — `act`'s default checkout
(a one-time `docker cp` snapshot into its own job container) doesn't
give it that visibility, `--bind` (a live two-way mount of the working
directory) does. See the "Prepare CI-only add-on copy" step's own comment
in `ha-integration.yaml` for the full mechanism if this ever needs
revisiting — confirmed the hard way over several act runs each leaving a
phantom empty host directory behind, not guessed. Slow
(~15–20 min, dominated by Supervisor building the add-on's own image) and
not something to run per-change. If this workflow ever needs modifying,
re-derive nothing by guesswork — bring the environment up by hand first
(`docker run` the devcontainer image, `bash devcontainer_bootstrap`,
background `supervisor_run`, then poke at it with `ha --raw-json`/curl/a
throwaway Playwright script) and confirm each command actually works
before touching the workflow YAML; several of its details (Supervisor's
real entry point is container port 80, not Core's own 8123; a freshly
installed add-on's ingress panel is not automatically added to the HA
sidebar; the sidebar panel link needs an unscoped `page.getByText()`
click, not a forced click on the `<a>`) came from exactly that kind of
hands-on discovery and aren't documented anywhere upstream.

## Versioning

The add-on version appears in **seven places** (the last of which is several
npm files) that must all be updated together for any user-facing change
(bug fix, feature, dependency bump):

1. `blink_clip_downloader/config.yaml` — `version: "vX.Y.Z"`
2. `blink_clip_downloader/pyproject.toml` — `version = "X.Y.Z"`
3. `blink_clip_downloader/blink_downloader/__init__.py` — `__version__`
4. `blink_clip_downloader/blink_downloader.egg-info/PKG-INFO` — regenerate by
   re-running `pip install -e ".[test]"` after bumping the other files, don't
   hand-edit
5. `blink_clip_downloader/CHANGELOG.md` — **never edited by a pull request**
   (since BCD-82; see **Changelog fragments** below) with one exception
   (BCD-135): the version-bump change runs `python3 scripts/ci/changelog_fragments.py
   start` from the repo root, which adds an empty `## X.Y.Z` heading above the newest
   one (a second run does nothing), so the section exists from the moment the version
   moves and the release gate can never fail for a missing heading. The bump also adds
   a fragment saying so; `build` writes the entries into that heading at release time.
6. `blink_clip_downloader/frontend/src/components/layout/AppSidebar.vue` —
   the About dialog's `header="About Blink Clips X.Y.Z"`. **Hardcoded**, not
   read from any of the above, and it is the version a user actually sees in
   the UI — 6.0.1 found it still advertising 6.0.0. `e2e/app-sidebar.spec.ts`
   asserts the dialog by that exact name, so it has to move with it.
7. `blink_clip_downloader/frontend/package.json` and the repo root's
   `e2e/package.json` — `"version"`, plus the self-version each one's
   `package-lock.json` carries twice (its own lines 3 and 9, never a
   dependency's). Kept in step with the rest purely so they never
   disagree; nothing reads any of them at runtime. The root `e2e` one
   only joined the list in 6.0.5, which is why older tags still show it
   at `1.0.0`.

Missing any of these breaks Docker image tagging or version sync between the
add-on manifest and the Python package.

**Exception:** changes that only touch CI/workflow files or pinned action
versions (`.github/workflows/*.yaml`) do not need a version bump or
CHANGELOG entry — nothing user-facing changed.

### Changelog fragments (BCD-82 — read before adding a changelog entry)

Every pull request used to add its bullet under the same `## X.Y.Z` heading in
`CHANGELOG.md`, so each merge made the next pull request conflict. (A
`.gitattributes` merge driver cannot fix that: GitHub's merge button and "update
branch" ignore them.) Now **a pull request adds one small file under
`changelog.d/` and does not touch `CHANGELOG.md`**:

- Name: `<TICKET>.<type>.md`, e.g. `changelog.d/BCD-82.bug.md`; `<type>` is, in
  the order the sections appear, `feature` (New features), `notice` (Before you
  update), `improvement` (Improvements), `bug` (Bug fixes), `dependency`
  (Dependency Updates) or `release` (Release Workflow). A second entry of the
  same type for one ticket is `BCD-82.bug.2.md`.
- **One line, at most 220 characters, saying what a user notices** (BCD-211: the
  6.3.0 section was 127 paragraph-long bullets with the new features lost among
  the fixes). The detail belongs in the pull request. Leave out the leading `- `
  and the ticket key: `build` writes `- text (KEY)`. Start with `**Area**: ` so
  entries about one thing sit together; a `feature` must. At release time, merge
  lines about the same area by hand where the section is long, as 6.3.0's were.
- `scripts/ci/changelog_fragments.py` (standard library only; tested by
  `tests/test_changelog_fragments.py`) has `check` (validate), `require` (the
  pull-request gate) and `build [--version X.Y.Z]`. **`build` runs once, at
  release time, on the release branch**: it writes the fragments into
  `CHANGELOG.md` under `## <version>` (version from `config.yaml` unless given;
  it adds to the section if it exists, in ticket order, creating only the
  subsections it needs) and deletes the fragment files. Commit that as its own
  change. `changelog.d/README.md` is the contributor-facing version of this.
- `.github/workflows/changelog.yaml` (`Changelog fragment`) runs `check` on
  every pull request and `require` on every one: a pull request into a
  `feature-version-*` branch that adds no fragment fails, unless it changes
  only files under `.github/` (the exception above), carries the
  `skip-changelog` label, or deletes fragments (the release assembly). A pull
  request into `main` (the release PR) is not asked for one.
- **Assembling is a release step, and it is checked (BCD-119).** Home Assistant shows
  `CHANGELOG.md`, never `changelog.d/`, so a fragment that is not built into it is
  invisible to users — 6.2.4 was published with 20 of them (BCD-74 to BCD-114) still in
  the directory, and they were written into `## 6.2.4` afterwards by BCD-119. `changelog_fragments.py
  release [--version X.Y.Z]` is the gate: it fails while any file other than `README.md`
  is left in `changelog.d/`, and unless the **first** `## ` section of `CHANGELOG.md` is the
  `config.yaml` version and holds a bullet. `build.yaml`'s first job runs it (strict) before an
  image is built, so a release cut from a branch that skipped `build` stops there. **On the
  release pull request (base `main`, never any other) `changelog.yaml` runs it with
  `--advisory` (BCD-143)**: fragments that merged after the last `build` are the normal state
  of a release branch and used to turn the PR red every time (BCD-119/131/134/137/139/142 were
  all "assemble again" PRs), so `--advisory` tries `build` in memory and only warns
  (`::warning`) with the exact command; it still fails for what `build` could not fix (a
  malformed or already-written fragment, a missing or empty section). Pull requests into
  `feature-version-*` are untouched by it. No workflow pushes the assembly (`GITHUB_TOKEN`
  pushes do not start CI). **Release checklist:** (1) bump `config.yaml` and run `start`;
  (2) once the last PR has merged into the release branch, run `build`, then `release` and
  `versions`, and commit it as its own change; (3) open the release PR to `main` (a
  `::warning` there means step 2 was skipped or went stale); (4) publish the release. Rerun
  step 2 if anything merges after it. A release branch that bumps its version *after* a fragment has
  been built writes the entries under the old heading, so build last. (BCD-131)
  `release`'s message now gives the exact `build --version X.Y.Z` to run, and `versions`
  (run beside it by both workflows) fails when `pyproject.toml`, `__version__`, the About
  dialog or any of the four npm files disagrees with `config.yaml`, the one version the
  gate and `build` read.
- **Assembling can be done from a comment, or by hand (BCD-144).** Comment exactly
  `@claude assemble the changelog` on the release pull request (`feature-version-X-Y-Z` into
  `main`, open, from this repository) and `.github/workflows/assemble-changelog.yaml` builds the
  fragments into `CHANGELOG.md` and pushes **one commit** (`BCD-144 Build changelog fragments into
  X.Y.Z`) to that branch, then answers on the pull request. No AI runs: it is
  `scripts/assemble_changelog.py` (the same script a person runs by hand, below), and the decision
  whether a comment may act is its `gate` subcommand, tested in `tests/test_assemble_changelog.py`.
  Rules that must not erode: the comment is **never** run or interpolated into a shell (it reaches
  the script in an environment variable and is compared whole against the phrase; anything else
  is ignored in silence, and `claude.yml` skips this phrase so the AI workflow does not answer
  it too); only an `OWNER`/`MEMBER`/`COLLABORATOR` whose permission is write or higher, on an
  open PR into `main` from a same-repository branch matching `feature-version-N-N-N`, gets
  anything; the job's **write token only ever runs the default branch's copy of the script**,
  pointed at a checkout of the release branch (`--root branch`), never a script from that branch;
  the push is not forced, so a branch that moved since the comment fails and loses nothing. Like
  every `issue_comment` workflow it runs from `main`'s copy, so it does nothing until it has
  reached `main`. **A push with `GITHUB_TOKEN` starts no workflows**, so the workflow's last step
  starts `ci.yaml`, `ha-integration.yaml` and `signin-ui-e2e.yaml` on the branch with
  `workflow_dispatch` (an event `GITHUB_TOKEN` may create; the sonar scan skips such runs, they have
  no pull request). Required checks are matched by name on the commit, so those runs satisfy
  them; the `Changelog fragment`, CodeQL and zizmor checks have no dispatch and do not appear on
  the new commit (none is required; the script runs the same `release`/`versions` checks itself).
  A token other than `GITHUB_TOKEN` (a PAT or GitHub App) would start every workflow natively but
  is a secret to create and rotate, so none is used. **By hand:** from any checkout of the
  release branch (or a branch cut from it), `python3 scripts/assemble_changelog.py` lists the
  fragments found (count, and per type each ticket with the start of its entry), asks before
  building, runs `release` and `versions` afterwards, and with `--commit` commits just the changelog
  paths as one line (refusing on `main`, without a ticket key, or over uncommitted changelog
  work); `--dry-run` only lists, `--yes` skips the question (required without a terminal).
  Push that branch and merge it into the release branch as any other PR.
- **The version heading is created when the version moves (BCD-135).** The 6.2.5 release
  PR failed `release` because the bump (BCD-118 era) never created `## 6.2.5`, and nothing
  asked it to. `changelog_fragments.py start [--version X.Y.Z]` is the bump step's answer
  (empty heading above the newest, idempotent; `build` already fills an existing heading),
  and `heading --base BRANCH --previous-config FILE` is the check behind it: for a pull
  request into a `feature-version-*` branch whose `config.yaml` version differs from the
  base branch's, it fails unless `CHANGELOG.md` has that version's `## ` heading. It
  keys on the version *changing*, so no later pull request is red for a bump it did not
  make, and a pull request into `main` is left to `release`. `changelog.yaml` runs it
  after `require`. An empty heading alone still fails `release` ("no entries"), by
  design: it is the entries, not the heading, that users must see. Only a script run can
  create the heading: a workflow that pushed it would use `GITHUB_TOKEN`, whose pushes
  do not trigger CI.
- Entries already in `CHANGELOG.md` stay where they are. Fragments for a
  release whose section already exists are appended to it by `build`, each
  bullet after a blank line like the ones already there.
- **An entry lives in one place.** `check` (and so `build`) fails for a
  fragment whose first line, `- KEY: text`, is already a line of
  `CHANGELOG.md` (BCD-98: BCD-74 and BCD-84 "moved" their entry to a fragment
  but left the bullet behind, so the release build would have written both
  twice). Moving an entry into a fragment means deleting its bullet from
  `CHANGELOG.md` in the same change.

### Release ordering (since `config.yaml` gained an `image:` key)

`config.yaml` names a published image (`image:
"ghcr.io/brianbaggs35/blink_clip_downloader"`), so **Supervisor pulls
`<image>:<version>` rather than building the add-on locally** — there is no
build fallback if that tag is missing. `build.yaml` publishes it on
`release: published`, and takes ~15-30 minutes for both architectures.

So the version in `config.yaml` on the branch users' add-on store reads
must never be newer than the image tag that actually exists on ghcr: a user
who refreshes the repository in that window gets a pull failure with no way
forward. Publish the GitHub release (and let `build.yaml` finish) before
the bumped `config.yaml` reaches the branch the add-on repository points
at. Confirm with:

```bash
TOKEN=$(curl -s "https://ghcr.io/token?scope=repository:brianbaggs35/blink_clip_downloader:pull" | jq -r .token)
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $TOKEN" \
  https://ghcr.io/v2/brianbaggs35/blink_clip_downloader/manifests/vX.Y.Z
```

200 means the tag is there (and it should be an OCI index covering
linux/amd64 *and* linux/arm64 — `arch:` promises both, and `image:` carries
no `{arch}` placeholder, so one multi-arch manifest is what makes both
work).

## Conventions worth knowing

- Two toolchains, not one: Python (`blink_clip_downloader/`, ruff/pyright/
  pytest) and the Vue frontend (`frontend/`, its own eslint/prettier/vue-tsc/
  vitest) — see **Web UI** above. Neither ships the other's tooling into the
  final Docker image (Node/`node_modules` never land in it; only the built
  static output does).
- **Retention deletes only what the add-on wrote** (BCD-150): `download_path`
  may be a whole share. `StorageManager` deletes a file only when its clip is
  recorded by a download (`get_recorded_clip_times`, which leaves out the library
  scan's `import-` rows) or matches `resolve_path`'s layout with a known camera,
  and removes only folders its own clips emptied. Never go back to a plain glob
  by age, and keep anything new that deletes by walking the tree to the same rule.
- **Protected clips** (BCD-153, `clip_protection.py`): `ClipProtection` is the
  one answer to "may cleanup delete this?", for retention (`keep=`) and for
  `storage_full_action: delete_oldest`. Starred always; suspicious with
  `retention_keep_suspicious` (latest verdict, a person's feedback winning, see
  `database/protection.py`); a pending Drive upload while Drive is connected or
  needs signing in again. Making room also spares held clips. It is by **file**,
  so one protected record keeps a video two records share. `delete_oldest` is off by default, needs the
  clip library, and **deletes nothing when deleting everything unprotected would
  still leave the folder at the limit**. Anything new that deletes clips on its
  own must ask here.
- `ai_car_cameras` empty = "applies to all cameras" is intentional, documented
  behavior, not a bug — see **AI provider architecture** above.
- The anomaly score's baseline (`camera_baselines`) is kept in **local** hours
  (BCD-165) and a clip is added to it at download, before anything analyzes it.
  So `record_clip_baseline` first scores the clip against what came before and
  keeps that on `clips.arrival_anomaly_score` (NULL below 30 events of history);
  `compute_anomaly_score` uses it, and otherwise calls `get_anomaly_score(...,
  counted=True)` to take the clip back out. `app._record_baselines` runs oldest
  first, before anything is queued. `hour_basis` defaults to `'utc'` on purpose:
  rows from before 6.3.0 (an upgrade, or an older backup) are shifted once by
  `database/core.py`'s `relabel_utc_hours`, and every insert names `'local'`.
  An hour is ordinary only once seen on three different local days (BCD-198,
  `day_count`/`last_day`, `learning._HABIT_DAYS`), since one visit is several
  clips; `day_count` is NULL on older rows and falls back to `count`.
- Two coordinate spaces exist and must not be mixed: **normalized** (0-1, how
  user-drawn zones and learned vehicle signatures are stored, so they survive a
  resolution change) and **pixel** (what the detector returns).
  `security/geometry.py`'s `Zone` owns the conversion; every `box_*` helper is
  scale-independent but requires both arguments in the *same* space.
- `detected_objects` rows are **per box per sampled frame**, so counting
  them is never the answer to "how many were there" — one parked car across
  twelve frames is twelve rows. `get_detected_objects_summary`'s `count` is
  distinct `track_id`s (the same identity `security/tracks.py` groups its
  `ObjectTrack`s by, so the chips and the security events can never
  disagree about how many people were in a clip), floored by the per-frame
  peak so rows stored with no `track_id` still count. `detections` keeps
  the raw box total. The counting is `object_counts.py`, not SQL, because
  of one correction (6.1.8): for any label except `person`, track ids whose
  boxes overlap at `SAME_PLACE_IOU` (0.5, a judgement call) and that never
  share a frame are one object left where it was — the tracker renames a
  parked car it lost and found again, which showed 8 cars for 6. It is for
  the chips only: never merge people there (the "N separate people" events
  count the same ids) and never feed it back into `security/tracks.py`.
- Distance has two meanings in this codebase and they answer different
  questions: `box_gap` is outline-to-outline (negative when boxes overlap) and
  is what contact rules need; `ground_gap` is feet-to-ground-line with vertical
  separation weighted for perspective, and is what proximity/approach rules
  need. Using the former for proximity is what made a pedestrian walking in
  front of a parked car read as "inches from the vehicle".
- Docstrings in this codebase are typically one-line-to-short-paragraph
  descriptions of behavior (see existing methods in `analyzer/base.py`,
  `config.py`) — match that style rather than terse or absent docstrings on
  public classes/methods, but don't add commentary the code already makes
  obvious.
