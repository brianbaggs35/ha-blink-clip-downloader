Backend Coverage - [![codecov](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader/graph/badge.svg?token=66T4D63JFM&flag=backend)](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader?flags%5B0%5D=backend)

Frontend Coverage - [![codecov](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader/graph/badge.svg?token=66T4D63JFM&flag=frontend)](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader?flags%5B0%5D=frontend)

Combined Coverage - [![codecov](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader/graph/badge.svg?token=66T4D63JFM)](https://codecov.io/github/brianbaggs35/ha-blink-clip-downloader)

Sonarqube Scan - [![Quality gate status](https://sonarcloud.io/api/project_badges/measure?project=brianbaggs35_ha-blink-clip-downloader&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=brianbaggs35_ha-blink-clip-downloader)

CI - [![CI/CD Pipeline](https://github.com/brianbaggs35/ha-blink-clip-downloader/actions/workflows/ci.yaml/badge.svg)](https://github.com/brianbaggs35/ha-blink-clip-downloader/actions/workflows/ci.yaml)

CD - [![CI/CD Pipeline](https://github.com/brianbaggs35/ha-blink-clip-downloader/actions/workflows/build.yaml/badge.svg?event=release)](https://github.com/brianbaggs35/ha-blink-clip-downloader/actions/workflows/build.yaml)

Current Version - ![GitHub release](https://img.shields.io/github/v/release/brianbaggs35/ha-blink-clip-downloader.svg)

Add app repo to home assistant with one click (Note: You must have your home assistant URL set in settings):

[![Open your Home Assistant instance and show the add app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbrianbaggs35%2Fha-blink-clip-downloader)

<div align="center">

## ❤️ Support This Project

If this project helps you, consider supporting its development.

<a href="https://github.com/sponsors/brianbaggs35">
<img src="https://img.shields.io/badge/GitHub%20Sponsors-Support%20Me-ea4aaa?logo=github" />
</a>

<a href="https://buymeacoffee.com/brianbaggs">
<img src="https://img.shields.io/badge/Buy%20Me%20A%20Coffee-Support%20Me-ffdd00?logo=buymeacoffee" />
</a>

</div>

# For Users Without Home Assistant OS

I have created a standalone platform for any users who don't use home assistant but still want the same capabilities for their
blink cameras. The repo can be found here - https://github.com/brianbaggs35/blink_downloader but please note that the app that
can be found with that link is not nearly as actively developed as this home assistant one and the home assistant one has more
features.

It uses the same blinkpy package and python/vue/typescript and also uses sonarqube and all other linters and tools to keep
code quality high. If you have any issues, create an issue for it and anyone is welcome to contribute as well just open a
pull request for review.

# Home Assistant Blink Clip Downloader

A Home Assistant OS add-on that continuously downloads Blink camera clips to your
local hard drive using [blinkpy](https://github.com/fronzbot/blinkpy).

# Note About Installation On aarch64

This image takes anywhere from 5 to 20 minutes to be built depending on your device speed. Please be patient when installing updates and rest assured it will give you an error if it fails. Before the progress just went from 0% to 100% but now it looks like that might be
fixed.

## Information and Documentation

### [Blink Clip Downloader](blink_clip_downloader/DOCS.md)

Periodically polls the Blink API for new clips and saves them to `/share/blink-clips`
(or a path you configure). Supports per-camera organisation, retention policies, storage
quotas, Home Assistant notifications, per-camera battery monitoring with low-battery
alerts (and each camera's temperature on the Status tab), and much more. When the storage
quota fills up, downloading pauses and Home Assistant gets one notice saying what fills the
folder. You can instead have the oldest unprotected clips deleted to make room
(`storage_full_action`, off by default). The folder is counted now
and then and kept as a running total between, so a large library does not slow each check for new
clips.

Cleanup never deletes a starred clip, a clip still waiting for its Google Drive upload or,
if you choose, a suspicious one (its Drive backup included), and the Storage tab shows what is
protected.

A housekeeping step that fails, such as archiving to an offline share, no longer stops
clips from downloading (see
[When a housekeeping step fails](blink_clip_downloader/DOCS.md#when-a-housekeeping-step-fails)).

Retention only ever deletes the clips and thumbnails the add-on downloaded, so other videos
and photos kept in the same folder are safe.

A failed Blink sign-in or a pending 2FA code, which both stop downloads, raises a
Home Assistant notification even with routine notifications off, and goes out on your
alert channels. The code is entered in the web UI, in six boxes that take a pasted
or suggested code in one go. Turn on the add-on's Watchdog switch to have a stuck
add-on restarted. If Blink drops out just after accepting your 2FA code, the new
sign-in is kept and no second code is needed. If nobody enters a 2FA code, the add-on
sends at most three and then waits until you press **Send a new code**.

The Status tab shows which cameras and Sync Modules are offline or have weak Wi-Fi, a
`sensor.blink_camera_health` sensor counts them, and an alert can be turned on for a problem
that lasts.

A clip that fails to download is asked for again until it arrives, so a network blip, a
busy burst of motion or a full `max_clips_per_poll` never silently drops footage. Clips waiting on a retry, and the rare clip that is still failing after six hours
and is given up on, are shown on the web UI's Status tab.
Clips from a Sync Module's USB drive follow the same camera, time window, length and
per-poll settings as cloud clips.
With AI analysis on, every recent clip is analyzed, however many arrive at once. Only an older backlog (a first run, or catching up after downtime) is limited, and the AI tab says how many clips that left out. The newest recording is analyzed first, so a new alert does not wait behind that backlog, and the backlog still gets turns.
A downloaded clip that could not be recorded or queued for analysis, for example while
the database was restarting, is finished on the next poll.
If AI analysis stops working, for example after an expired key or a provider outage, you
are told after an hour (`ai_outage_alert_minutes`), and again when it recovers.

With Home Assistant's own Blink integration set up, the add-on does not wait for its next
poll: when one of the integration's motion sensors turns on, it fetches the new clip
(`watch_ha_events`, on by default; see
[event-driven download](blink_clip_downloader/DOCS.md#event-driven-instant-download)).

Time settings, such as the download window and the daily digest time, are 24-hour local
times (`7:00` and `07:00` both work). One that cannot be read is named in the log and
ignored (see [Filtering](blink_clip_downloader/DOCS.md#filtering)).

## System Requirements

Runs on any **Home Assistant OS or Supervised** install (not Core-only —
this add-on needs the Supervisor). Supports **amd64** and **aarch64**,
verified via a real build-and-boot check against both architectures.

|                    | Minimum                                   | Recommended |
|--------------------|--------------------------------------------|-------------|
| **CPU**            | 2 cores                                     | 4 cores (Raspberry Pi 5 or better) |
| **RAM**             | 2 GB free                                   | 4 GB+ free — 8 GB total on the host (e.g. Pi 5 8GB) if you'll also enable the optional computer-vision pipeline below |
| **Disk (add-on)**   | ~4.2 GB for the Docker image alone          | Add 100 MB–800 MB+ if you enable the optional computer-vision pipeline (object detection, depth estimation, face recognition, audio analysis — downloaded once, on first use), plus ~430 MB if you use the local Moondream AI provider |
| **Disk (clips)**    | Governed entirely by your own `retention_days`/`max_storage_gb` settings | A USB SSD or NVMe HAT rather than a microSD card — this add-on's continuous polling and clip downloads generate meaningful sustained write load |
| **Architecture**   | amd64 or aarch64                            | — |

The baseline (Blink polling, clip download, web library, single-tier AI
analysis) is comfortable on the minimums above, on **any** aarch64 board
including a Raspberry Pi 4. The optional **Enhanced Detection & Tracking**
pipeline (YOLO object detection, Depth Anything V2, SAM2 contact
segmentation) is what actually needs the recommended tier — it's off by
default and analysis works identically without it. In order to use all of
the advanced features, I would recommend a raspberry pi 5 8gb or similar
device, or a mini-PC with at least an intel N100 and 8gb of ram, if you
want to run all of the advanced features. It might run on a less powerful
device, but it hasn't been tested as far as I know.

> ℹ️ **Raspberry Pi 4 or older:** the Enhanced Detection & Tracking pipeline
> depends on PyTorch, which has long-standing, still-unresolved crashes on
> the Pi 4's Cortex-A72 CPU (missing ARM instructions PyTorch's official
> builds assume are present). This add-on detects that at startup and
> automatically disables just the affected stages — a hardware-level crash
> isn't something Python can catch after the fact, so the add-on checks
> *before* ever attempting the risky import, rather than relying on you to
> know not to enable it. Everything else (clip downloading, the web
> library, single-tier AI analysis) is unaffected. Raspberry Pi 5's newer
> CPU doesn't have this limitation.

See the [full documentation](blink_clip_downloader/DOCS.md#disk-space) for
a detailed disk-space breakdown.

## Installation

1. In Home Assistant go to **Settings → Apps → Install App**.
2. Click the three-dot menu (⋮) → **Repositories**.
3. Paste `https://github.com/brianbaggs35/ha-blink-clip-downloader` and click **Add**.
4. Search for **Blink Clip Downloader** and click **Install**.
5. Fill in your Blink credentials and click **Save**, then **Start**.

### Opening the web UI

Open **Blink Clips** from the Home Assistant sidebar — Home Assistant has
already signed you in, so it never asks for anything. The same UI is also on
the direct-access port (`http://<ha-ip>:8099`), which since 6.0.8 asks for your
**Home Assistant** username and password first, so nothing else on your
network can use it. Home Assistant's own cameras and scripts that call that
port use an access token, which the Automations tab adds to the YAML it
generates. See [Direct access sign-in](blink_clip_downloader/DOCS.md#direct-access-sign-in)
for the details, including how to turn it off. To use another port, change it
under **Network** on the add-on's Configuration tab (see
[Changing the direct port](blink_clip_downloader/DOCS.md#changing-the-direct-port)).
Optional HTTPS on port 8100
reuses Home Assistant's existing `/ssl/fullchain.pem` and `/ssl/privkey.pem`
by default; use a hostname covered by that certificate. See
[HTTPS on the direct port](blink_clip_downloader/DOCS.md#https-on-the-direct-port).

It opens on the **Dashboard**: today's clips, what needs a look, activity by hour
and every camera's state. The menu has Dashboard at the top and is grouped into **Watch**, **Security**, **System**, **Artificial Intelligence** and
**Storage**, with **Settings** below them. Each heading opens and closes its section, on a phone too.

After a reinstall, clips still in the download folder are added back to the library, each
at the time in its file name, read in your Home Assistant time zone. Other videos kept in
that folder are left alone.

The Library tab opens on **This week**. If nothing was recorded in that range, or any
filter matches nothing, it says how many clips the library holds and when the newest one
is from, and offers **Show all time** and **Clear all filters**. Clicking a day on the
Status tab's activity chart opens that day's clips here, marked by a date chip you can
remove. Pick one camera from the list
beside the search box; the counts there always count every clip, whatever the other filters are. Clips moved into a monthly ZIP are
listed too (marked **Archived**) and play from there. Archiving groups old clips into one file per
month; it does not make them smaller. Deleting the last clip of a ZIP deletes the ZIP too, and a
ZIP the Library has no clips for is listed on the Storage tab so you can delete it. Archives are kept for ever unless you set an age limit on the
Storage tab, which shows what it would delete and then removes a month once all of it is older than
that, except months holding starred (or, if you keep those, suspicious) clips. The Storage tab lists the clips inside each
ZIP 50, 100 or 200 to a page. Archiving is safe to interrupt, and a ZIP
that will not open is reported and kept rather than deleted. A clip that cannot be added to
its ZIP is kept until it can, even past `retention_days` (see
[ZIP Archiving](blink_clip_downloader/DOCS.md#zip-archiving)). If the newest clip is older than you
expect, the add-on has not stored a newer one: the Status tab warns, and Home Assistant gets a
notification, when Blink lists no new clip for 12 hours.

Your footage stays yours: clips and pictures are sent as private to your browser, so a proxy or
CDN in front of Home Assistant is told not to keep them, and deleting a clip also deletes the
copy made to play it from a ZIP. Deleting a whole monthly archive also removes its clips'
thumbnails.

**Select** lets you star or unstar, tag, delete, analyze or download several clips at once. A ZIP
holds up to 100 of them, archived ones included, and a bulk download or delete says how many worked and
why any did not.

A network drop or a Blink outage doesn't sign you out. The add-on keeps your saved sign-in
and tries again by itself; see
[When Blink can't be reached](blink_clip_downloader/DOCS.md#when-blink-cant-be-reached).

### Updating from 4.0.2 or earlier

Expect this specific update to take roughly **10-20 minutes**, well beyond
the usual under-a-minute add-on restart — the Supervisor is pulling a
genuinely new ~4.2 GB image from scratch, not an incremental diff, since
4.0.2 and earlier ran on Alpine and this release switched to Debian (no
shared image layers between the two) and also added a bundled PostgreSQL
server plus the always-installed computer-vision pipeline dependencies.
This is a one-time cost of crossing that version boundary; updates after
that are back to normal. See the [CHANGELOG](blink_clip_downloader/CHANGELOG.md)
for details.

## AI Provider Setup

The add-on can analyse each downloaded clip using an AI vision model to detect
suspicious activity. Enable this by setting `ai_analysis_enabled: true` and choosing
a provider below.

A JSON reply that gives no yes or no verdict, such as an empty object, an error
message or a description alone, is never recorded as a clear clip. It is flagged if it
uses one of your suspicious keywords, and otherwise the analysis fails and is retried.

### Ollama (Local LAN)

Runs a vision model on a machine inside your network — no cloud fees.

1. Install [Ollama](https://ollama.com) on a PC or server on your LAN.
2. Pull a vision-capable model, e.g. `ollama pull llama3.2-vision`.
3. In the add-on settings set:
   - `ai_provider: ollama`
   - `ollama_url: http://<your-ollama-host>:11434`
   - `ollama_model: llama3.2-vision` (or use **Fetch Models** in the web UI to pick one)
4. Raise Ollama's context length (`OLLAMA_CONTEXT_LENGTH=16384`, or the slider in the Ollama
   app). Its default of 4,096 tokens on smaller GPUs can be too little for a clip's prompt and
   frames; see [the documentation](blink_clip_downloader/DOCS.md#ollama-locallan--ollama).

Some local models write their verdict as a word: `"yes"` or `"true"` flags the clip,
`"no"` or `"false"` does not.

### Ollama Cloud

Uses the hosted [Ollama Cloud API](https://ollama.com/cloud) — no local GPU required.

1. Sign up at <https://ollama.com/cloud> and generate an API key.
2. In the add-on settings set:
   - `ai_provider: ollama_cloud`
   - `ollama_cloud_api_key: <your-api-key>`
   - `ollama_model: llama3.2-vision` (or another vision model available on the cloud)

You can get some free usage but you will hit your limit fairly quickly if you have an
active camera. Clips that arrive once the limit is reached stay queued and are analyzed
after it resets.

### Moondream Cloud

Uses the [Moondream Cloud API](https://moondream.ai) — a lightweight, low-cost
cloud vision model.

1. Sign up at <https://moondream.ai> and generate an API key.
2. In the add-on settings set:
   - `ai_provider: moondream_cloud`
   - `moondream_api_key: <your-api-key>`

No model selection is needed; the cloud always uses the latest Moondream model. To use a
model you have fine-tuned, **Activate** it on the AI tab's Fine-Tuning panel (the
`moondream_finetune_model` option applies only until you first do).

Moondream is asked about each frame in turn. A frame it could not be asked about, or
whose answer was cut off before its verdict, cannot be cleared by the other frames: the
analysis is retried, unless another frame has already shown something suspicious.
A frame showing only another vehicle beside your protected one is not flagged, even if
the answer was cut off after saying it was suspicious.

### Moondream Local

Downloads and runs the Moondream 0.5B INT8 model (~430 MB) directly on the device
running Home Assistant. No API key or internet connection is required after the
first download.

1. In the add-on settings set:
   - `ai_provider: moondream_local`

The model is downloaded automatically on first use and cached for subsequent starts.
Performance depends on your hardware; a CPU-only host will be slower than one with
a GPU.

### Anthropic Claude

Uses the [Anthropic Claude API](https://console.anthropic.com) — a highly capable
cloud vision model. Requires an Anthropic account and API key; usage is billed per
token.

1. Sign up at <https://console.anthropic.com> and create an API key.
2. In the add-on settings set:
   - `ai_provider: anthropic`
   - `anthropic_api_key: <your-api-key>`
   - `anthropic_model: claude-haiku-4-5` (most cost-effective; use **Fetch Models**
     in the web UI to see all available models)

**Cost tip:** `claude-haiku-4-5` ($1/$5 per 1M tokens) is the most affordable option
and works well for security-camera analysis. `claude-opus-4-8` ($5/$25 per 1M tokens)
gives the best accuracy for complex scenes.

### OpenAI

Uses the [OpenAI Chat Completions API](https://platform.openai.com) — supports GPT-4o,
GPT-4.1, and other vision-capable models. Requires an OpenAI account and API key;
usage is billed per token.

1. Sign up at <https://platform.openai.com> and create an API key.
2. In the add-on settings set:
   - `ai_provider: openai`
   - `openai_api_key: <your-api-key>`
   - `openai_model: gpt-4o-mini` (most cost-effective; use **Fetch Models**
     in the web UI to see all available vision models)

**Cost tip:** `gpt-4o-mini` ($0.15/$0.60 per 1M tokens) is the most affordable option
and performs well for security-camera analysis. `gpt-4o` ($2.50/$10 per 1M tokens)
offers higher accuracy, while `gpt-4.1-nano` ($0.10/$0.40 per 1M tokens) is the
lowest-cost option available.

### Hugging Face

Uses [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers):
one token, and any vision model the providers behind it currently serve (Qwen,
Gemma, GLM and more). Billed per token to your Hugging Face account — see its
[pricing page](https://huggingface.co/docs/inference-providers/pricing), which
at the time of writing lists no monthly credit for free accounts.

1. Create a fine-grained token with **Make calls to Inference Providers** at
   <https://huggingface.co/settings/tokens>.
2. In the add-on settings set:
   - `ai_provider: huggingface`
   - `huggingface_api_key: <your-token>` (left blank, `hf_token` is used)
   - `huggingface_model:` an `org/name`, optionally ending `:cheapest` — use
     **Fetch Models** in the web UI for the models available now, with prices.

The same token can also run object detection on Hugging Face instead of on the
device (`ai_vision_backend: huggingface`) — see the
[documentation](blink_clip_downloader/DOCS.md#running-object-detection-on-hugging-face)
for what that uploads and what it cannot replace.

### Replicate

Uses [Replicate](https://replicate.com)'s official vision models (Gemini, GPT,
Claude and more) — see its [documentation](https://replicate.com/docs/get-started/python)
and [pricing](https://replicate.com/pricing). Billed to your Replicate account.

1. Create an API token at <https://replicate.com/account/api-tokens>.
2. In the add-on settings set:
   - `ai_provider: replicate`
   - `replicate_api_key: <your-api-token>`
   - `replicate_model:` an official model such as `openai/gpt-4o-mini` (the
     default) or `google/gemini-2.5-flash`.

A model that takes one image per request (Claude) is asked about each frame of a
clip in turn. If any frame gets no verdict, the other frames cannot clear the
clip and the analysis is retried. A frame answered in plain text that uses one
of your suspicious keywords flags the clip, even if the other frames are clear.

## A quick web page

Each tab is downloaded the first time you open it, and the video player follows
once your clips are showing, so the page appears after downloading about a third
of what it used to (233 kB compressed instead of 738 kB). Your browser keeps the
files until an update, and a page you are not looking at stops polling the
add-on. See [Web UI
Access](blink_clip_downloader/DOCS.md#web-ui-access).

## Protecting your car

With AI analysis on, the **Vehicles** tab is where you tell the add-on which
vehicle to protect: describe it, tick the cameras that can see it, and draw a
zone around where it parks. The AI model is then instructed to flag a person
touching, reaching into or lingering at that vehicle, or an animal jumping up
on it, and to leave people who simply walk past alone. The zone matters even
with one car in view, since it is how the add-on knows which car is yours.

With two-tier escalation on (`ai_escalation_enabled`), cameras that can see the car
are double-checked even when the first model sees nothing, and if either model
reports suspicious activity, in the JSON asked for or in plain text, that wins. On
any camera, a second answer that gives no verdict never clears a flagged clip.

Turn on **Enhanced Detection & Tracking** (`ai_enhanced_detection_enabled`,
off by default) and code measures the same things too. Object detection and
tracking, depth estimation and contact segmentation work out who was at the
car and whether they touched it. A touch those stages confirm raises an alert
even when the AI model called the clip unremarkable. Without depth and
segmentation, for example on a low-powered device, an outline overlapping the
car in the image can't be told apart from someone walking past in front of
it, so that call is left to the AI model. Face recognition on the
**Biometrics** tab can clear the routine clips of household members you
enroll, such as getting in or out of their own car. It never clears a
possible impact, a clip with someone it doesn't recognize, or evidence
strong enough to raise an alert on its own. The settings button on that tab
sets whether a recognized face clears clips at all, how strict that is, and when
alerts are sent. If the recognition models can't
be loaded, the Biometrics tab says why and that nothing is being recognized
until it's fixed; the AI tab does the same for any optional vision model (object
detection, depth, pose, contact segmentation, audio) that couldn't be loaded.
The object and pose models are YOLO26. A configuration still naming a
deprecated YOLO11 model keeps working: the add-on loads the YOLO26 model of the
same size instead, and keeps using an already downloaded YOLO11 file if the new
one cannot be fetched.
Clips whose analysis failed, during a provider outage say, can be retried one
at a time or all at once from the AI tab. A clip that no picture can be read from
is reported as a failed analysis with the reason, never as clear. Upgrading also
removes the "clear" verdicts older versions saved for such clips and lists those
with video to retry under Failed Analyses.
Recognition uses facenet-pytorch by default; an experimental, opt-in OpenCV
backend (`ai_face_recognition_backend: opencv`, YuNet + SFace, no PyTorch)
is available for installs that would rather not depend on it. The two cannot
be compared, so people are enrolled again after switching, and OpenCV's
thresholds are not yet measured on camera footage.

Details are in the docs:
[Vehicles tab](blink_clip_downloader/DOCS.md#vehicles-tab--protected-vehicle-monitoring),
[Structured Security Analysis](blink_clip_downloader/DOCS.md#structured-security-analysis),
and
[running it on a low-powered device](blink_clip_downloader/DOCS.md#running-it-on-a-low-powered-device).

## Audio Analysis (optional, off by default)

Blink cameras record sound, and the frames an AI provider sees are silent. Turn on
**Enable Audio Analysis** in the add-on's Configuration tab and the add-on also
classifies what a clip *sounds* like — breaking glass, a raised voice, a car alarm, a
door, footsteps, a power tool, a dog — and passes that to the AI as one more piece of
evidence to reconcile against the frames. Clips from a camera with no microphone, or
with it switched off, are skipped. What it heard shows up as chips under
**What was heard** in the Library clip modal's AI panel. A general "animal" label on its
own is never reported, because the classifier can rate it above its floor on a clip with
no animal in it; a dog, a cat or a bark is.

**It classifies sound and never transcribes speech.** There is no speech-to-text model
anywhere in this path, no transcript is produced or stored, and the sound labels are the
only thing that reaches the prompt. Classification runs locally on CPU, so the audio
itself is never uploaded — not to Hugging Face, and not to whichever AI provider you
configured, which receives the labels as text. A raised voice outside at 3am is security
evidence; a readable transcript of your neighbours' conversation is surveillance, and
this add-on will not produce one.

Breaking glass, gunfire and alarms go further than a hint: they become real
security events, scored and shown on the Security Events tab, and glass or gunfire
alone is enough to flag a clip **even when nothing at all was visible** — which is
the point, since a camera cannot see round a corner or in the dark. Everyday sounds
(speech, footsteps, a dog, a door, a power tool, an alarm clock) stay hints and raise
nothing, and so does glass that only clinks: the classifier has to hear it shatter or
break.

Nothing is uploaded, so it costs almost nothing. The frames a clip already sends run
350-425 tokens each; the audio line is 96 tokens of text, and absent entirely when
nothing was heard. It never delays a verdict either — the model loads in the
background on first use, and clips analyzed while it downloads are simply analyzed
without an audio hint rather than waiting for it. A camera with audio recording
switched off in the Blink app is detected and skipped without troubling the model.
Full details in [the docs](blink_clip_downloader/DOCS.md#audio-analysis-and-privacy).

## Alerts you can act on from your phone

A suspicious-activity alert on the Home Assistant companion app, by email or on
Discord shows the clip's key moment (the frame where the person is, not the empty
scene before they walked in) and says when the clip was recorded in your own time
zone. Tapping it opens that clip in the add-on's panel, through Home Assistant, so it
works away from home without opening any port. On the phone, **Not a threat**
dismisses a false alarm and teaches that camera the same way the Library's
thumbs-down does. With `ai_routine_door_use_enabled` on and a door marked on the
Assets tab, that same tap also teaches the camera your routine: once three clips
that were nothing but someone going through the door have been marked
**Not a threat**, a somewhat surer flag on another such clip is cleared too, and
one door-visit clip you confirm as suspicious switches that off again (see
[routine door use](blink_clip_downloader/DOCS.md#routine-door-use--coming-and-going-through-a-marked-door)).
An hour a camera has only seen activity on one or two days still counts as unusual
for it, so one night's visit does not make 3 a.m. ordinary.
Home Assistant's own persistent notifications stay text only.
Turn the pictures off with `alert_include_image`. Details are in
[the docs](blink_clip_downloader/DOCS.md#what-a-suspicious-activity-alert-carries).

An alert that cannot be sent, because your network or a mail server is down, is kept
and [tried again](blink_clip_downloader/DOCS.md#when-an-alert-cannot-be-sent) for up to
about two hours, one channel at a time on its own schedule, and it survives a restart.
The **Automations** tab shows what went wrong last on each channel.

## Quiet hours, home/away and mutes

The **Settings** tab decides when a suspicious-activity alert is sent: quiet hours, only
when nobody is home (from your Home Assistant people), and a minimum severity, for all
cameras or one at a time. **Mute** silences a camera for a while, also from a button on the
phone alert. Every rule starts off, mutes end by themselves, critical alerts still get
through unless you say otherwise, and a held clip is still analyzed and listed. See
[Quiet hours, home/away and mutes](blink_clip_downloader/DOCS.md#quiet-hours-homeaway-and-mutes).

## One alert per incident

Several cameras and several clips of one visit make one alert. The first flagged clip
alerts at once, later ones update that notification without a sound, and it sounds again
only if the security analysis rates something more severe. **Security Events** lists each
incident with its clips across the cameras and plays them in order. The **Settings** tab
changes how close together clips must be, or turns this off. See
[One alert per incident](blink_clip_downloader/DOCS.md#one-alert-per-incident).

## Scheduled arming

The **Sync Module** tab can arm or disarm your whole system, or just one sync module, on a
schedule: every night at 22:30, weekdays at 07:00, whatever suits the house. A schedule
runs at most once a day, only close to its time, and the tab shows what each one last did.
If Blink refuses the request the add-on retries for a few minutes and then tells you with a
Home Assistant notification; if the add-on was not running at that time it does not run
late. See [Scheduled arming](blink_clip_downloader/DOCS.md#scheduled-arming).
If a change to arming or to a schedule is refused or cancelled, its switch keeps showing
what is really set.

The tab also shows whether each module and camera is online. A Blink Mini or doorbell with
no Sync Module is judged by what Blink reports for the device itself, and reads **Status
unknown** where Blink does not say.

## Sensors in Home Assistant

The add-on publishes a sensor for its connection to Blink, counts of clips waiting for or
failing AI analysis, and for each camera a **suspicious** sensor that stays on for a set
time after a suspicious clip, the time of its last verdict and, with MQTT set up in Home
Assistant, the last key frame as an image. Where a Sync Module reports how full its USB
drive is (seen so far on the Sync Module 2), the **Sync Module** tab shows it, a
`sensor.blink_usb_storage` sensor carries it, and you are told when the drive is nearly
full. The **Automations** tab has automations and a
dashboard card that use them. See
[the docs](blink_clip_downloader/DOCS.md#sensors-for-the-connection-and-each-camera).

## AI Usage charts

The **AI Usage** tab charts the last 14 days: analyses per day by camera, what each
model costs, and the cost per day. See [the docs](blink_clip_downloader/DOCS.md).

## Monthly AI budget

Set a monthly limit for a paid AI provider on the **AI Usage** tab. You are warned
at 80% and 100% of it, and you can choose to pause automatic analysis once it is
used up; paused clips wait to be analyzed rather than being marked clear. Costs are
estimates, and include what analyses that failed were billed. The AI Usage tab keeps counting what was spent on
a clip after the clip is deleted, until you press **Clear Stats**. See [Monthly AI budget](blink_clip_downloader/DOCS.md#monthly-ai-budget).

## Cached prompts/tokens

Only OpenAI and Anthropic support this. This is enabled by default and helps with the
cost.

## OpenAI free daily tokens

If you want to get access to 2.5 million free tokens per day for certain models and
you don't mind sharing your data to allow OpenAI to train their models with your data,
check out this wiki page:

https://github.com/brianbaggs35/ha-blink-clip-downloader/wiki/Free-AI-Analysis-using-OpenAI-Shared

## Model Testing Status

The following providers/models have been tested and are working or were fixed:

| Version         | Working (Tested)   |
| ----------------| -------------------|
| GPT-4o-mini     | :white_check_mark: |
| GPT-5 models    | :white_check_mark: |
| Moondream cloud | :white_check_mark: |
| Anthropic models| :x:                |
| Ollama models   | :x:                |
| Moondream local | :x:                |
| Hugging Face    | :x:                |
| Replicate       | :x:                |

## Google Drive Backup Setup

The add-on can optionally back up clips to Google Drive as an extra copy,
alongside local storage. It's fully optional and, unlike the options above,
configured entirely from the **Storage** tab in the web UI rather than
`config.yaml`.

Google requires every application to register its own OAuth client, so
there's a one-time setup step in [Google Cloud
Console](https://console.cloud.google.com/):

1. Create a project (or reuse one), enable the **Google Drive API**, and
   configure the OAuth consent screen (External is fine for personal use).
2. Create an **OAuth client ID** of type **"TVs and Limited Input devices"**
   — this add-on signs in via Google's device-flow (a short code you enter
   at `google.com/device`), since it runs behind Home Assistant ingress with
   no fixed redirect URL for a standard sign-in button.
3. Copy the **Client ID** and **Client Secret** into the Storage tab's
   **Google Drive Setup** card, click **Save Setup**, then **Connect Google
   Drive** and follow the on-screen code.

Once Drive is connected, the **Refresh** button at the bottom of the Google
Drive card re-reads the account, the quota and the folder list, so a folder
created in another open tab appears without reloading the page.

Uploads interrupted by a network outage or a temporary Drive error stay queued
and are retried on their own; a clip that cannot be uploaded is listed on the
card with its reason and announced in a notification.
A date or camera folder that already exists is used again, however many folders
the backup folder holds.

A full Drive pauses uploads until you press **Resume Uploads**. It raises a
notification that does not depend on `notify_ha`.

Deleting a monthly archive moves its clips' backups to Drive's trash before the
ZIP goes, so one a restart interrupted stays listed to delete again. The dated
folders stay, even when empty, because the add-on cannot see files you put in
them yourself.

The **Backup Cleanup** card can delete backups older than a number of days and
limit how much space they use, either by pausing uploads or by deleting the
oldest first. Both limits are off until you set them, apply only to the clips
the add-on uploaded to the backup folder, and never delete a starred clip's
backup, nor a suspicious one's while `retention_keep_suspicious` is on. See [Keeping backups in
check](blink_clip_downloader/DOCS.md#keeping-backups-in-check-retention-and-quota).

See [Storage Tab — Google Drive
Backup](blink_clip_downloader/DOCS.md#storage-tab--google-drive-backup) for
the full walkthrough — including moving the OAuth consent screen to
production (recommended; otherwise Google expires the connection weekly),
choosing a backup policy, and exactly what does and doesn't get uploaded.

If Google stops accepting the saved sign-in, the add-on sends a **Google Drive
Disconnected** notification, keeps your queued clips and backup folder, and
retries quietly; if it never recovers, press **Reconnect Google Drive** on the
card (see [When Google stops accepting the
sign-in](blink_clip_downloader/DOCS.md#when-google-stops-accepting-the-sign-in)).

## Searching your clips

Type **white van** or **package** into the Library's search box to find clips by what
the AI saw: descriptions, detected objects, security events, tags and camera names.
Put words in quotes for a phrase, and sort by **Relevance** to see the best match
first. It runs on the device and makes no AI request. See
[Searching your clips](blink_clip_downloader/DOCS.md#searching-your-clips).

## Evidence export

After a break-in or a scrape on the car, select the clips and press **Export evidence** for
one ZIP to give the police or an insurer: the original videos, a still from each, a report
that opens offline, and SHA-256 checksums. AI descriptions and household members' names are
left out unless you tick them. See
[Evidence export](blink_clip_downloader/DOCS.md#evidence-export).

## Insights

The **Insights** tab shows on one page how much of the set-up is done, who and
what the AI watches for, whether the AI is answering, and what each camera does,
with switches for AI analysis and watching the car. See
[Insights](blink_clip_downloader/DOCS.md#insights).

## Security Assistant

The **Security Assistant** tab is a chat that answers questions about your security
system in plain language: what was flagged last night, which cameras have low
batteries, whether the system is armed, what face recognition has been doing. It reads
the add-on's own records (clips and their AI summaries, security events, battery
health, camera and sync-module status, and face-recognition *counts*) and links the
clips it mentions. You can keep several named chats, rename and delete them.

- **The provider is the one you set in the Configuration tab** (`ai_provider`), never
  the escalation provider. The **model** is chosen separately, from the gear on the
  tab, out of the list the provider reports, so it can differ from the model that
  analyzes your clips. Anthropic, OpenAI, Hugging Face and Ollama can answer;
  Moondream and Replicate cannot.
- **No picture ever leaves the device for it**, and neither does a face photo or an
  enrolled person's name: questions are text, enrolled names are replaced with "a
  household member" before anything is sent, and face recognition reaches it only as
  counts.
- **It searches for what you ask about.** A question that names a camera, a time
  (*yesterday*, *last night*) or what happened (*package*, *dog*) also searches the
  stored AI descriptions and detected objects of your clips, locally and at no cost,
  and the clips found are added to what the model sees.
- What it costs shows on the AI Usage tab, and chats and that spend are part of a
  backup.

See [Security Assistant](blink_clip_downloader/DOCS.md#security-assistant) for what it
sees, its limits and how its cost is counted.

## Backup & Restore

Everything the add-on has learned lives under `/data`, which Home Assistant
removes when the add-on is uninstalled. The **Backup & Restore** tab saves it
into one ZIP — the clip library and its AI analysis, Security Assistant chats,
enrolled faces (optional), what each camera has learned, and your settings — to download, or into your
Google Drive once that is connected. Restoring shows you exactly what is in the
file and what it will do before anything changes, *adds* what is missing and
never duplicates what you have (so it is safe to run twice), and checks its own
result afterwards. The one thing it replaces without being asked is learned
camera history built from fewer clips than the backup's.

Home Assistant's own backups include the add-on's data as well: the add-on is
stopped for the moment it takes to copy it, so the database is copied whole, and
clips recorded meanwhile are downloaded once it is back.

The add-on's own settings files are each saved whole or not at all, so a power
cut or a full disk during a save leaves the previous settings in place.

A backup made on the tab never contains a password or sign-in, and it does not
contain the clip videos, which are too large for it. See [Backup &
Restore](blink_clip_downloader/DOCS.md#backup--restore) for what is and is not
included, how restoring treats clips whose video is not on the device, and when
to restart the add-on afterwards.

## Testing and Code Quality

I have setup an extremely thorough CI pipeline that should catch most problems before
they get merged. The CI pipeline includes:

- ESlint
- Pyright
- Home Assistant Addon Linter
- YAMLlint
- Ruff
- Bandit security scans
- Prettier
- Vue/Typescript type checks
- Pytest (100% backend coverage)
- Vitest (100% frontend coverage)
- Playwright e2e (97% of lines and 93% of branches covered as of Dec. 25th, 2026, but always adding more)
- Sonarqube scans (a pull request with new SonarCloud issues fails CI, and the issues are listed in the job log and summary)
- CodeQL code scanning (Python, TypeScript and the workflows)
- zizmor audit of the workflow files, with every action pinned to a commit SHA
- Codecov coverage reports
- Built addon images and trivy scans
- Build provenance attestations for each published addon image
- Smoke tests on the addon containers built and scanned with trivy
- Full home assistant supervisor container that installs and runs the app and then
verifies it

If any one of those checks fail, the entire PR fails. I use claude code to help with the
development so I also built a very thorough CI pipeline to detect any issues or mistakes
made by the AI.

## Support

Open an issue at <https://github.com/brianbaggs35/ha-blink-clip-downloader/issues>.

## Feature Requests

Have an idea for a new feature? Please create an issue at
<https://github.com/brianbaggs35/ha-blink-clip-downloader/issues> and use the
**Feature Request** label so it can be tracked and prioritised.

Looking for what is possible? [docs/blinkpy-unused-features.md](docs/blinkpy-unused-features.md)
lists the Blink features the add-on's Blink library offers that are not used yet.

## Note

I pay for my Claude subscription out of pocket and that helps me develop and fix bugs quicker. If you want to
help contribute, click the buy me a coffee link. Thank you!
