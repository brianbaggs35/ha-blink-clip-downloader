# Blink Clip Downloader — Documentation

## Overview

This add-on continuously polls the Blink API for new camera clips and saves them to
your local storage (under `/share/blink-clips` by default). It includes a built-in
web library UI, PostgreSQL clip database, event-driven instant download, daily digest
notifications, ZIP archiving, full Home Assistant integration, and an AI video
analysis engine that automatically flags suspicious activity.

---

## Installation

1. In Home Assistant go to **Settings → Add-ons → Add-on Store**.
2. Click **⋮** (top-right) → **Repositories** → add
   `https://github.com/brianbaggs35/ha-blink-clip-downloader`
3. Refresh the page; find **Blink Clip Downloader** and click **Install**.
4. Open the **Configuration** tab, fill in your Blink credentials, and save.
5. Click **Start**.

### Web UI Access

After starting, the clip library is accessible two ways:

- **HA Sidebar** — a **Blink Clips** panel appears automatically (powered by HA
  ingress; no extra port or sign-in needed).
- **Direct URL** — `http://<ha-ip>:8099` (requires the `8099/tcp` port mapping to
  be forwarded). Asks for your Home Assistant username and password — see
  [Direct access sign-in](#direct-access-sign-in). Port 8099 is plain HTTP; to
  sign in over an encrypted connection too, see
  [HTTPS on the direct port](#https-on-the-direct-port).

On a phone, the introduction at the top of a tab is cut to three lines. Press
**Show more** to read the rest of it.

The page first downloads only what it shows: each other tab is fetched the first
time you open it, and the video player just after your clips appear. Your
browser then keeps these files until an update replaces them. While the page is
out of sight (another browser tab, a minimised window, the Home Assistant app in
the background) it stops asking the add-on for new figures and catches up as
soon as you return. Two things carry on: a Live View you have left running, and the check for new clips when you
have turned on browser notifications.

If a tab says it **could not be loaded**, the add-on was probably updated while
the page was open. Press **Reload the page**.

### Changing the direct port

If something else on your Home Assistant host already uses port 8099, or you
want the direct URL on a different port, open the add-on's **Configuration**
tab, and under **Network** change the number next to `8099/tcp` (the HTTPS
port, `8100/tcp`, is changed the same way), then save and restart. The sidebar
panel is not affected. Clearing the number closes the direct port and leaves
the sidebar panel working. Anything you pointed at the old port, such as YAML
copied from the Automations tab, needs the new number.

The `media_server_port` option used to look like a way to do this, but it only
moved the add-on's own web server, while the sidebar panel and the port
mapping kept pointing at 8099, so any other value left both with nothing to
reach. It is deprecated: a saved value is ignored, and a value other than 8099
logs a warning at start-up. Remove it from the configuration to clear the
warning. It is still accepted so that an existing install keeps starting.

### Direct access sign-in

The sidebar panel is protected by Home Assistant itself: nobody reaches it
without signing in to Home Assistant first. The direct port is different —
anything on your network can reach it, and before 6.0.8 it answered
everything, including changing settings, disarming cameras and writing
automations into Home Assistant. With **Direct Access Sign-In** on (the
default since 6.0.8):

- **Opening the web UI on port 8099 shows a sign-in page.** Use the same
  username and password you use for Home Assistant — the add-on asks Home
  Assistant to check them, so there is no separate password to set up. You
  stay signed in on that browser for 30 days, or until you press the sign-out
  button at the bottom of the sidebar. Any Home Assistant user can sign in,
  not only administrators, so anyone you have given a Home Assistant login can
  use the add-on this way too.
- **The sidebar panel never asks.** Home Assistant has already signed you in.
- **Changes only come from the add-on's own page.** A web page on some other
  site cannot use your signed-in browser to send commands to the add-on.
- **Home Assistant's own calls carry an access token.** Generic Camera
  snapshot URLs and the Sync now, Arm/Disarm and Archive scripts are called by
  Home Assistant itself, which cannot sign in. The Automations tab adds the
  token to the YAML and URLs it generates, and shows it (with a
  **Regenerate** button) at the top of the tab. The token only opens those few
  endpoints — never the library, the settings, or anything else.
- **Five wrong passwords from one address** make that address wait 15 minutes
  before trying again.

**After updating from 6.0.7 or earlier**, anything that already pointed Home
Assistant at port 8099 needs its YAML or URL copied from the Automations tab
again, because it has no token yet. Home Assistant shows a one-time
notification saying so. A Security Feed iframe card only needs you to sign in
inside the card once.

To keep the old open behavior — for example, a wall tablet that cannot type a
password — turn off **Direct Access Sign-In** (`direct_access_login`) in the
add-on's Configuration tab. Only do that if you trust every device that can
reach the port.

### HTTPS on the direct port

Port 8099 speaks plain HTTP, so on it the sign-in password crosses your network
unencrypted — and typing `https://<ha-ip>:8099` into a browser shows an SSL
error, because nothing on that port speaks TLS. It has to stay plain HTTP: the
sidebar panel (ingress) reaches the add-on on that same port, over HTTP.

To get an encrypted sign-in, turn on **HTTPS for Direct Access** (`ssl`) in the
add-on's Configuration tab and restart the add-on. It serves the same web UI a
second time over HTTPS on port **8100** (`8100/tcp`, published by default; you
can change which host port it maps to under the add-on's **Network** section).

- **It needs a certificate.** The add-on reads the pair Home Assistant keeps in
  its `/ssl` folder — `fullchain.pem` and `privkey.pem`, which is what the
  Let's Encrypt and DuckDNS add-ons write there — so if your Home Assistant
  already has HTTPS, there is nothing else to set up. For a different pair in
  that folder, set `certfile` and `keyfile` (file names inside `/ssl`).
  Restart the add-on after the certificate is renewed.
- **Signing in moves to HTTPS.** With it on, opening
  `http://<ha-hostname>:8099` while signed out sends you to
  `https://<ha-hostname>:8100` to sign in. Use a hostname covered by the
  certificate; an IP address may not match it. A password posted to the
  plain port is ignored. Everything that already gets in without signing in
  is untouched: the sidebar panel, a browser that is already signed in, and
  Home Assistant's own calls with the access token (which keep using
  `http://` and port 8099).
- **A bad certificate never takes the web UI down.** If the files are missing
  or do not match, the add-on log says so (look for `HTTPS is turned on (ssl)
  but cannot start`), the web UI keeps working on plain HTTP, and nobody is
  redirected anywhere.
- **Without a certificate**, you can make a self-signed one and put it in
  `/ssl` (for example with the Samba or SSH add-on) — browsers will warn that
  it is not trusted until you accept it, but the connection is still
  encrypted:

  ```bash
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -days 825 -keyout /ssl/blink-clips.key -out /ssl/blink-clips.crt \
    -subj "/CN=homeassistant.local" \
    -addext "subjectAltName=DNS:homeassistant.local,IP:<ha-ip>"
  ```

  and set `certfile: blink-clips.crt` and `keyfile: blink-clips.key`.
- **Behind a reverse proxy that already does HTTPS**, leave this off: the
  proxy reaches the add-on over plain HTTP, and would be sent to port 8100.

### Verifying the release image

Each release image is published with a build provenance attestation: a signed record of the repository, commit and workflow that built it. To check that a release came from this repository's release workflow, install the [GitHub CLI](https://cli.github.com/) and run the following, replacing `v6.1.8` with the version you want to check:

```bash
gh attestation verify oci://ghcr.io/brianbaggs35/blink_clip_downloader:v6.1.8 --owner brianbaggs35
```

If no attestation matches the image, the command fails and says so. Releases published before the release workflow attested them have none. An attestation shows where an image was built. It does not vouch for what the code does.

---

## Disk Space

This add-on can use noticeably more disk space than a typical add-on, mostly driven
by what you enable. Actual measurements from a real running install:

| What | Size | Notes |
|---|---|---|
| Docker image | ~4.2 GB | Bundles PyTorch, OpenCV, and the rest of the optional computer-vision stack (see below) whether or not you ever turn it on — the image size itself doesn't shrink if you leave those features off, only their runtime CPU/RAM/model-download cost does. |
| PostgreSQL database (`/data/postgresql/`) | ~50 MB baseline, grows slowly | Mostly fixed overhead (system catalogs, indexes) at small clip counts, not a strict per-clip cost — expect gradual growth as your clip/analysis history accumulates, not a runaway one. |
| Downloaded clips (`/share/blink-clips/`) | Depends entirely on your cameras and settings | Individual clip sizes vary by resolution and motion duration — a real account's recent clips ranged roughly 0.2–14 MB each, a few MB on average. Total storage is governed by `retention_days` and `max_storage_gb` (see **Retention & Quota** below); this is the number that grows unbounded if you don't set a quota. |
| Computer-vision models (`/data/model_cache/`), only if `ai_enhanced_detection_enabled` is on | 100 MB–800 MB+ combined | Downloaded once, on first use, and cached — see **Computer-Vision Enhancement Pipeline** below for which model sizes correspond to which detection-model choice. |
| Moondream local model, only if `ai_provider`/`ai_escalation_provider` is `moondream_local` | ~430 MB | Downloaded automatically on first health check. |

**Practical takeaway:** the Docker image itself is the one cost every install pays
regardless of configuration (~4.2 GB) — budget for that plus whatever clip storage
your `max_storage_gb` quota allows, and add the CV model sizes above only if you
turn on those specific features. A boot medium recommendation from Home Assistant's
own installation docs applies here as much as anywhere: pair a Raspberry Pi with a
USB SSD or NVMe HAT rather than a microSD card, both for the extra room this add-on
needs and because microSD cards are not recommended for production Home Assistant
installs generally (wear-induced failures under sustained write load, which this
add-on's continuous polling and clip downloads generate a fair amount of).

---

## Uninstallation

1. Go to **Settings → Add-ons → Blink Clip Downloader → Uninstall**.
2. The supervisor removes the add-on container and its `/data/` directory
   (auth tokens, database, tracker, manifest) automatically.
3. Downloaded clips in `/share/blink-clips/` are intentionally **not** deleted —
   your recordings are kept. Remove them manually if no longer needed.

> **Note:** Uninstalling the add-on has no effect on Home Assistant itself.
> The `sensor.blink_downloader_status` entity becomes unavailable after the add-on
> stops and disappears from the entity registry once HA next restarts.

---

## Using alongside the HA Blink Integration

This add-on is **fully compatible** with the built-in Home Assistant Blink integration
(`Settings → Devices & Services → Blink`). You can and should run both at the same time:

| | HA Blink Integration | This Add-on |
|---|---|---|
| **Purpose** | Live camera view, motion sensors, arm/disarm | Clip archiving, library & playback |
| **Auth storage** | HA's own credential storage | `/data/auth_credentials.json` |
| **API session** | Independent | Independent |
| **HA entities** | A motion sensor per camera, such as `binary_sensor.front_door_motion`, and more | `sensor.blink_downloader_status` |

Each authenticates with Blink separately and holds its own session token.
They do not share state and cannot interfere with each other.

> **Tip:** If you want automations that react to motion *and* archive clips, the
> recommended setup is: let the HA Blink integration own the motion sensors and
> keep `watch_ha_events` on in this add-on, so that when a motion sensor turns on
> the add-on polls Blink for the new clip without waiting for its next regular
> poll (see **Event-Driven Instant Download** below).

> **API rate limits:** Both systems make independent API calls to Blink.  With default
> settings (`poll_interval: 300`) the combined traffic is well within Blink's rate
> limits, but if you drop `poll_interval` below 60 seconds you may occasionally see
> transient authentication errors on one or both.

---

## Changing Sync Modules or Adding Cameras

The add-on discovers the Blink account's sync modules and cameras from the Blink
cloud API rather than storing a fixed hardware list. This supports replacing a
sync module, including moving to a **Sync Module XR+**, and adding **Blink Outdoor
4** cameras alongside existing cameras. Outdoor 4 devices are handled through
blinkpy's normal camera API; no model-specific option is required.

After the change:

1. Finish onboarding the XR+ and Outdoor 4 cameras in the Blink app first.
2. Leave `camera_filter` empty (the default) if newly added cameras should be
   downloaded automatically. If a whitelist is configured, add each new camera's
   exact Blink name to it.
3. The add-on refreshes the account topology periodically while it is running.
   A restart is not required, although restarting after hardware changes is
   reasonable if you want the new camera list immediately.

An offline camera or sync module remains represented using blinkpy's reported
offline state. It is not removed just because its batteries are dead or its
power/network connection is unavailable. Removal is only applied after a
successful available-topology response no longer lists the device.

Existing clips, tracker entries, camera configurations, and the library database
are keyed by clip/camera names and are not deleted when a sync module is replaced.
If the new cameras use new names, they initially use the normal defaults in the
web UI; configure their per-camera AI or vehicle settings after they appear.

If `download_local_storage` is enabled, the add-on enumerates every currently
available sync module on each local-storage pass. A replaced module's old USB
manifest is not reused, and the new module's manifest is discovered after the
topology refresh.

---

## Two-Factor Authentication (2FA)

If your Blink account has 2FA enabled, an **input overlay** appears automatically
in the **Blink Clips** web panel the first time the add-on needs a verification code.
Enter the 6-digit code from your authenticator app or SMS directly in the browser —
no SSH or file editing required.

The code has one box per digit, and a phone shows its number keypad for them. You
can also paste the whole code into any box, spaces and all, or tap the code your
phone or keyboard suggests.

The overlay dismisses automatically once the code is accepted and the library loads.
If Blink asks for another code later, the overlay comes back ready for it, with no
page reload needed.
Home Assistant also shows a notification saying a code is wanted (see
[Problems that are always reported](#problems-that-are-always-reported)).

### If nobody enters the code

Each new code means signing in to Blink again, so the add-on doesn't keep sending
them. The overlay waits 10 minutes, then the add-on sends a second code. After
another hour with no answer it sends a third, and then no more. The overlay stays
open, and a code you type is still tried at once.

Press **Send a new code** in the overlay whenever you want another one, for
example when the last one has expired. Restarting the add-on also sends one.

After a successful login, auth tokens are cached in `/data/auth_credentials.json`
and reused on subsequent starts. They are saved again each time Blink renews
them, even when there are no new clips. You will only be prompted for 2FA again if the
refresh token expires (typically after 30+ days with the add-on stopped).

> **Legacy fallback:** You can still write the code to `/data/two_fa_code.txt` via
> SSH if the web UI is unavailable:
> ```bash
> echo "123456" > /data/two_fa_code.txt
> ```

### When Blink can't be reached

A network drop, a timeout, a Blink outage or "too many requests" while signing
in does not count against your saved sign-in. The add-on keeps the cached
tokens, says it can't reach Blink, and tries again by itself: after 1 minute,
then 2, 4 and 8, and every 10 minutes from then on. You don't need to restart
it or enter a new 2FA code.

The same applies if Blink fails just after accepting your 2FA code: the add-on
keeps the new sign-in, says it can't reach Blink, and connects by itself
without asking for another code. If Blink fails before the sign-in is complete,
the overlay stays open and asks you to enter the code again.

Only when Blink turns the sign-in down does the add-on clear the saved tokens.
If it turns down the username and password too, the add-on stops trying, so the
account isn't locked, and asks you to fix them and restart.

---

## Configuration Options

### Credentials

| Option | Default | Description |
|--------|---------|-------------|
| `username` | _(required)_ | Blink account email |
| `password` | _(required)_ | Blink account password |

### Storage

| Option | Default | Description |
|--------|---------|-------------|
| `download_path` | `/share/blink-clips` | Absolute path for saved clips, normally a sub-folder under `/share/` (see below) |
| `organize_by_camera` | `true` | Create a sub-folder per camera name |
| `organize_by_date` | `true` | Create a sub-folder per recording date (`YYYY-MM-DD`) |
| `filename_format` | `{camera}_{timestamp}` | Clip filename template (see tokens below) |

Give the add-on its own sub-folder, such as `/share/blink-clips`. Pointing
`download_path` at a whole Home Assistant folder (`/share`, `/media`,
`/config`, ...) works and logs a warning at start-up: everything in that folder
then counts towards `max_storage_gb`. A system folder (`/`, `/data`, `/etc`,
`/usr`, `/var`, `/ssl` and the like) or a relative path is refused with an error
in the log, and `/share/blink-clips` is used instead.

#### Filename format tokens

| Token | Example | Meaning |
|-------|---------|---------|
| `{camera}` | `Front_Door` | Camera name (special chars replaced with `_`) |
| `{timestamp}` | `20240615_083000` | `YYYYMMDD_HHMMSS` in local time |
| `{date}` | `2024-06-15` | Date part only |
| `{time}` | `083000` | Time part only |
| `{id}` | `99001` | Blink clip ID |

Two different clips are never merged because of their names. When a name is
already another clip's (`{camera}_{date}` names every clip of a day alike), the
later clip gets its Blink ID added, for example
`Front_Door_2024-06-15_id99002.mp4`.

A clip that is already on disk is not saved a second time. If the add-on has no
record of an existing file (after a reinstall, say) and its name does not say
which clip it is, the clip is downloaded once to compare the two, and the new
copy is removed when they are identical.

### Polling

| Option | Default | Description |
|--------|---------|-------------|
| `poll_interval` | `300` | Seconds between regular polls (30–3600) |
| `max_clips_per_poll` | `50` | Maximum clips downloaded in one cycle, from the cloud and [Sync Module local storage](#sync-module-local-storage) together |

On a first-ever poll (fresh install, or reconnecting the Blink account after
`/data` was wiped — e.g. an uninstall/reinstall), the initial download window
looks back **6 hours**, not further — a normal restart or upgrade always
resumes from wherever the last real poll left off instead. Which of the
downloaded clips are analysed by AI is described next.

#### Which clips are analysed automatically

With AI analysis enabled, **every clip recorded in the last hour (plus one
`poll_interval`) is queued**, however many arrive together. Older clips are a
backlog, for example on a first run or after the add-on or Blink was down: of
those, only the **5 most recent** of each download batch are queued, so a
reconnect can't silently spend API tokens on hours of old footage. The others
download and appear in the library as usual. The AI tab's Queue Status card says
how many clips were left out this way, and any of them can be analysed with
**Analyze Now** (or **Bulk select → 🔬 Analyze selected** for several at once).
Cameras with automatic analysis switched off, and Live View recordings, are never
queued and are not counted.

#### Which clip is analysed next

An analysis cut off by the add-on stopping (a restart or an update) starts again at
the next start. After three times in a row the clip is listed under **Failed
Analyses** instead, since it may be what stops the add-on; retry it from there.

When more than one clip is waiting, **the most recently recorded one goes
first**, so an alert about something happening now does not wait behind a
backlog. A clip that arrives while the queue is working is analysed next. So
that a busy camera cannot hold the older clips back for ever, after every three
new clips (recorded within the last hour) the longest-waiting one has a turn.
The AI tab's Queue Status card says how long ago that longest-waiting clip was
recorded.

A backlog clip still sends its alert if it is found suspicious. The alert says
when the clip was recorded, and how many hours later it was analysed. What a
camera learns about its view and about your car follows recording time, so an
old clip analysed late does not undo what newer clips taught it. The AI tab's
Suspicious Activity Feed lists and filters clips by when they were recorded.
It lists each clip once, by its latest analysis, and the analyzed and
suspicious counts on the AI and Status tabs count clips the same way, so
analyzing a clip again does not add it twice.

#### How a clip is never skipped

Each poll asks Blink for the clips listed since a bookmark, then moves the
bookmark forward for the next poll. The bookmark only moves as far as is
safe:

- It moves to **ten minutes before this poll asked Blink for its list**, not
  to when the downloads finished. Blink lists a clip only once it has
  finished recording and uploading, so a clip that shows up while a poll is
  still downloading is picked up by the next one. The overlap just repeats a
  few clips that are already downloaded, which are skipped.
- It never moves past a clip that is **still owed a download**: one that
  failed (every `retry_attempts` retry used up, or no video link yet), one
  left for a later poll by `max_clips_per_poll`, or one the storage quota
  stopped. The next poll asks for that clip again.
- If Blink's list stopped partway on an error, the bookmark stays where it
  was, since the missing pages could have held anything.

A failed clip is tried again a minute later, then after 2, 4, 8 minutes and
so on, never more than an hour apart, and clips that have never been tried
always go first. So a clip that keeps failing doesn't slow the download of
new clips (or their alerts) on every poll. It is given up on only once it
has failed at least **5 times** *and* its first failure is at least
**6 hours** old, so a short outage never loses footage and one clip that
will never download (broken on Blink's side) can't hold the bookmark back
forever. A clip deleted in the Blink app drops out on its own. Giving up
is logged as a warning naming the clip, its camera and when it was
recorded. The Status tab's Blink Connection card shows
**Retrying downloads** (clips that failed on the latest poll and will be
asked for again) and **Downloads given up (7 days)** whenever either is
above zero.

#### When a step after a download fails

A downloaded clip still has to be added to the library, announced (the
`blink_clip_downloaded` event and your webhook), queued for AI analysis and,
with the `all_clips` backup policy, queued for Google Drive. The add-on keeps
the clip on a to-do list until this has worked, so a database that is
restarting or a full disk delays a clip instead of losing it: the next poll
finishes what is left, also after a restart. A clip is never announced twice,
and one clip's failure doesn't hold up the others. A clip whose video has
been deleted in the meantime is taken off the list.

#### When a housekeeping step fails

A poll also checks batteries and camera health, archives and deletes old clips,
sends the daily digest and updates the Home Assistant sensors. Each of these runs
on its own: if one fails, for example because the archive folder is on a network
share that is offline, the log names it and the rest of the poll, downloading
included, still happens. A step that keeps failing is logged when it starts and
then once an hour, and again when it works.

One step waits for another. When `archive_after_days` is lower than
`retention_days`, **retention is skipped on a poll whose archiving run failed**,
so an archive folder that is away does not get clips deleted unarchived. The
download folder then keeps growing until archiving works again, and the storage
limit applies as usual.

A single clip that cannot be archived, for example because the archive disk is
full, is logged and kept in the same way: retention leaves that clip alone until
it has been archived, and deletes the other expired clips as usual. The
storage limit's `delete_oldest` can still remove it, so that downloads go on.

### Retention & Quota

| Option | Default | Description |
|--------|---------|-------------|
| `retention_days` | `30` | Auto-delete clips older than N days (0 = keep forever) |
| `max_storage_gb` | `10.0` | The size limit of the download folder in GB (0 = unlimited) |
| `retention_keep_suspicious` | `false` | Never delete clips flagged as suspicious, by age or to make room, nor their Google Drive backups |
| `storage_full_action` | `stop` | At the limit, `stop` pauses downloading; `delete_oldest` deletes the oldest unprotected clips |

**By default, reaching the limit only pauses downloading.** The daily digest,
battery alerts, archiving, retention, AI analysis and the Home Assistant sensors
carry on, and nothing is deleted to make room. Home Assistant gets one **Blink
Downloader: Storage Full** persistent notification (sent even with `notify_ha`
off) that says how much of the folder is clips and other files, how much is
monthly archives and how much is protected. Downloads resume as soon as the
folder is under the limit, and the notification is dismissed once it is under
95% of it.

#### How the folder's size is kept

The add-on counts the folder once, when it needs the figure after starting, and
then keeps a running total: every clip and thumbnail it downloads, deletes or
archives is added or taken off as it happens. It walks the whole folder again
once an hour, and after the start-up library scan, so that checking a large
library does not slow each poll down on an SD card or a network share.

A file you copy in or delete **by hand** is therefore noticed within an hour.
At the storage limit it is quicker: before downloading stays paused, or a clip
is deleted to make room, a count older than five minutes is taken again.

#### Protected clips

Neither `retention_days` nor `delete_oldest` deletes a protected clip:

- **starred** clips, always (star a clip in the Library);
- clips **flagged as suspicious**, with `retention_keep_suspicious` on. The
  latest analysis of a clip decides, unless you answered it: a clip you marked
  **Not a threat** is no longer kept for that verdict, and one you reported as a
  missed threat is. The Google Drive [Backup
  Cleanup](#keeping-backups-in-check-retention-and-quota) rules keep these
  clips' backups too;
- clips **still waiting for their Google Drive upload**, while Drive is
  connected or waiting to be signed in again. An upload that failed for good
  does not keep its clip, and neither does a disconnected account.

The **Protected Clips** card on the Storage tab shows how many clips each rule
is keeping and how much space they use. Archived clips are not counted there:
of the cleanup rules, only the [archive age limit](#archive-age-limit) deletes
monthly ZIPs. Protection needs the clip library (`enable_library_db`).

#### Deleting the oldest clips to make room

With `storage_full_action: delete_oldest`, when the folder reaches
`max_storage_gb` the add-on deletes the oldest unprotected clips (and their
thumbnails), one at a time, until it is under the limit, and downloading carries
on. **A clip deleted this way is gone for good**, even if it had not been
archived yet, so with Drive backing up archived clips only, it never reaches
Drive. Copies already on Google Drive are not touched. The folder then stays
close to the limit, which any "storage nearly full" automation of yours will see.

- Only clips the add-on downloaded are deleted, as with
  [retention](#what-retention-deletes). Monthly archives and other files in the
  folder count toward the limit but are never deleted for it.
- If deleting every unprotected clip would still leave the folder at the limit
  (protected clips, archives or other files fill it on their own), **nothing is
  deleted**, downloading pauses and the notification says so.
- It needs the clip library (`enable_library_db`); without it the add-on only
  pauses.
- A limit set well below what the folder already holds deletes clips right away,
  so check the Storage tab's figures before turning it on.

The monthly ZIPs in `archives/` count toward the limit, and `retention_days`
does not remove them. To free that space, delete a whole monthly archive on the
Storage tab, or set an [archive age limit](#archive-age-limit); deleting single
archived clips does not shrink the ZIP, though deleting the last one
[removes it](#deleting-archived-clips).

#### What retention deletes

Retention skips [protected clips](#protected-clips). Otherwise it only deletes
clips this add-on downloaded, and their thumbnails.
Other videos and photos under `download_path` are left alone, as are your own
folders, including empty ones. A file counts as the add-on's when:

- the clip library has a record of downloading it, or
- it has no record (`enable_library_db` off, or files left over from an earlier
  install) but sits where the add-on puts clips and is named the way it names
  them: `filename_format` (or the default) with a date and time, a camera on your
  account in the name or the folder (the two must match when there are both),
  and a date folder that matches the name. The `_id<number>` ending added to
  keep two clips' names apart is allowed for.

A clip's age is counted from **when it was recorded**, not from when the file
was written, so copying or restoring a clip does not restart its time. A clip
that is already older than `retention_days` when it is downloaded (for example
from a Sync Module's local storage) is deleted at the next check.

A file that cannot be identified is kept. That can happen to a leftover clip
with no record if `filename_format` has changed since it was saved, or has no
date and time in it (`{id}` alone, for example). Delete such files yourself.

#### Videos the add-on did not download

After a reinstall, the add-on adds the clips still under `download_path` back to
the library. It does this at start-up, and again once signed in to Blink, when it
knows your camera names. It takes only files that pass the test above for a clip
with no record. Other videos in the folder, including ones you copy there
yourself, are not listed, archived or given a thumbnail.

Releases up to 6.2.5 added every `.mp4` there. Those entries stay in the
library, but their files are no longer archived or given thumbnails. Deleting
one in the Library still deletes the file, and backing up all clips to Google
Drive still includes it. A video that was archived before is in one of the
`download_path/archives/blink_archive_YYYY-MM.zip` files, ready to be copied
back out.

The Status tab's Storage card and the Library's storage figure show how much the clips use in MB while it is under 1 GB and in GB, to two decimals (for example `14.21 GB`), from 1 GB up, the same unit as the Free and Quota figures beside it. When a storage limit (`max_storage_gb`) is set, the card also shows **Free (quota)**, how much more the clips can use before that limit is reached, below **Free (disk)**.

### Filtering

| Option | Default | Description |
|--------|---------|-------------|
| `camera_filter` | `[]` | Only download from these cameras (empty = all) |
| `motion_only` | `false` | Skip clips not triggered by a PIR motion sensor |
| `time_window_start` | `""` | `HH:MM` — only download clips recorded at or after this time |
| `time_window_end` | `""` | `HH:MM` — only download clips recorded at or before this time |
| `min_clip_duration` | `0` | Skip clips shorter than N seconds (0 = keep all). Blink's clip list does not report a duration for every account or clip type; a clip whose length it does not report is kept rather than dropped, since the real duration is only knowable after downloading the file. |

**Time options.** `time_window_start`, `time_window_end`,
[`digest_time`](#daily-digest), `ai_schedule_start` and `ai_schedule_end` take a 24-hour
local time, and `7:00` means the same as `07:00`. Both window options may be used alone,
and a start later than the end runs overnight (`22:00` to `06:00`). A value that is not a
time, such as `25:99` or `7pm`, does not stop the add-on: the log names the option at
start-up, and the option is treated as not set. That side of the download window then has
no limit, the digest goes out at 08:00, and the AI schedule, which needs both ends, does
not restrict analysis.

### Download Options

| Option | Default | Description |
|--------|---------|-------------|
| `download_thumbnails` | `false` | Save a JPEG thumbnail (first frame, via ffmpeg) alongside each clip. Enabling this also gradually backfills thumbnails for clips downloaded earlier and for clips re-imported after an uninstall/reinstall (a few per poll cycle until the library is fully covered). A video no thumbnail can be made from is tried three times, then once an hour, so thumbnails missed while the disk was full are made later. |
| `concurrent_downloads` | `3` | Parallel downloads (1–10) |
| `retry_attempts` | `3` | Retries per failed download within one poll. A clip that still fails is asked for again on later polls — see [How a clip is never skipped](#how-a-clip-is-never-skipped) |
| `retry_delay` | `5.0` | Base seconds between retries (multiplied by attempt number) |

### HA Notifications

| Option | Default | Description |
|--------|---------|-------------|
| `notify_ha` | `false` | Send a persistent HA notification when new clips arrive (also covers the daily digest and system events — 2FA/auth). The [Storage Full](#retention--quota) notice is sent even when this is off. Off by default: a continuously-syncing account can download clips every poll cycle, and a notification per download quickly becomes noise. See `notify_ha_suspicious` below for an alert scoped to suspicious clips only. |
| `ha_notification_title` | `"Blink Clip Downloaded"` | Title for HA notifications |

### Problems that are always reported

A sign-in or 2FA problem stops new clips being downloaded, and a full Google
Drive stops them being backed up, so none of these waits for `notify_ha`. Each
raises one Home Assistant notification and takes it down again when the problem
ends:

| Problem | Cleared when |
|---------|--------------|
| Blink rejected the username or password, or the add-on configuration has an error | You fix it, restart, and the add-on signs in |
| The add-on has failed to sign in to Blink five times in a row (about 15 minutes) | It signs in |
| Blink wants a 2FA verification code | The code is accepted |
| Google Drive is full, so [backups to Drive](#storage-tab--google-drive-backup) are paused | You press **Resume Uploads**, or disconnect Google Drive |
| Backups to Drive have reached the [size limit you set](#keeping-backups-in-check-retention-and-quota), so new ones are waiting | There is room again, you change the limit, or you disconnect Google Drive |

Each one also goes out once on whichever [alert channels](#ai-alerts-extended-notifications)
you have turned on (mobile push, email, Discord), with no AI analysis needed.

### Health check and watchdog

`/health` answers on port 8099 without signing in:

```json
{"status": "ok", "sign_in": "connected", "last_poll_age_seconds": 42}
```

`sign_in` is `connected`, `authenticating`, `needs_2fa`, `error` or
`disconnected`. `last_poll_age_seconds` counts from the last poll that finished
without an error (`null` before the first one). It names no camera and no
account.

The add-on's container health check asks `/health` every 30 seconds. Turn on
**Watchdog** on the add-on's page to have Home Assistant restart it when the
check fails three times in a row. A running add-on fails it only by not
answering at all or by answering
`"status": "stalled"` (HTTP 503): the signed-in poll loop has made no progress
for an hour. Being signed out, waiting for a 2FA code and a Blink outage all
answer 200, so they never cause a restart loop. With the web UI turned off, port
8099 still answers `/health` and nothing else.

### Extra Features

| Option | Default | Description |
|--------|---------|-------------|
| `webhook_url` | `""` | POST clip metadata to this URL after each download. A failed call logs only the server's address, never the path or query, which often hold a secret |
| `create_clip_manifest` | `true` | Append metadata to `/data/clip_manifest.json`; clips that have been deleted are cleared out of it within an hour. Nothing is cleared while the library is empty and none of the listed videos can be found, as with a network share that is not mounted |

### Home Assistant Entities

| Option | Default | Description |
|--------|---------|-------------|
| `ha_camera_entities` | `true` | Publish the [sensors for each camera](#sensors-for-the-connection-and-each-camera). Turning it off removes them; the connection and analysis count sensors stay. |
| `ha_suspicious_minutes` | `10` | How long a camera's suspicious sensor stays on after a suspicious clip (1 to 1440). |
| `ha_entity_names` | `false` | Put the names of recognized people in the summaries those sensors carry. Off, they read "a household member". Home Assistant keeps entity attributes in its history. |

### Clip Library Database

| Option | Default | Description |
|--------|---------|-------------|
| `enable_library_db` | `true` | Store clip metadata in a PostgreSQL database. Required for the web UI and AI analysis. |

### Web Library UI

| Option | Default | Description |
|--------|---------|-------------|
| `enable_media_server` | `true` | Start the built-in web UI |
| `media_server_port` | *(unset)* | **Deprecated and ignored.** The web UI always listens on port 8099, see [Changing the direct port](#changing-the-direct-port) |
| `direct_access_login` | `true` | Ask for a Home Assistant username and password on the direct port. The sidebar panel never asks. See [Direct access sign-in](#direct-access-sign-in). |
| `ssl` | `false` | Also serve the web UI over HTTPS on port 8100 and move direct-port sign-in there. Needs a certificate in `/ssl`. See [HTTPS on the direct port](#https-on-the-direct-port). |
| `certfile` | `fullchain.pem` | Certificate (chain) file name inside `/ssl`. Only used with `ssl` on. |
| `keyfile` | `privkey.pem` | Private key file name inside `/ssl`. Only used with `ssl` on. |

#### The Dashboard

The add-on opens on the **Dashboard**, the first link in the menu. It shows:

- How many clips today, against yesterday; how many were flagged; how many had
  people in them; and what the AI has cost against your budget, or how much
  storage the clips use.
- **Needs your attention**: today's and yesterday's flagged clips, cameras that
  are offline or have weak Wi-Fi, and low batteries. **Review** opens the clip.
- **Today's clips** as a ring of verdicts, and **Activity by hour** for the past
  24 hours, split into people, vehicles, animals and other.
- Every camera with its last clip and state.

The **Armed** label at the top only shows the state; arm and disarm on the Sync
Module page. **Download now** checks Blink for new clips. The flagged count and
the ring need AI analysis turned on, and people, vehicles and animals also need
object detection. A link to a clip, such as the one in an alert, still opens it
in the Library.

#### The menu

The menu on the left has **Dashboard** at the top and is grouped into sections:

| Section | Links |
|---------|-------|
| Watch | Library, Live View, Security Feed |
| Security | Security Events, Security Assistant, Vehicles, Assets, Biometrics |
| System | Status, Sync Module, Automations, Insights |
| Artificial Intelligence | AI, AI Usage, Models |
| Storage | Storage, Backup & Restore |

**Settings** sits on its own below them. Select a section's heading to close or
open it; your browser remembers which ones you closed. A closed section that
holds the page you are on keeps its heading highlighted. The button at the
bottom collapses the menu to icons only: every link is then shown, and pointing
at an icon tells you its name. On a tall enough screen the connection status and
buttons stay in view while the links scroll.

#### Insights

**Insights** puts what the AI knows about your home on one page:

- **Set-up** shows what is done out of: connecting the AI, describing every
  camera it looks at, describing and marking your car, and adding a face. Each
  step opens the page where you do it. Adding faces is left out where face
  recognition cannot run.
- A card each for **People** (the household members who can clear a clip),
  **Vehicles**, **Assets** and the **AI model**, which says whether the AI is
  answering. Each has a link to its own page.
- **What each camera does** switches **AI analysis** and **Watch the car** on or
  off for a camera. A switch saves at once, and it is the same setting as on the
  AI and Vehicles pages. With no camera chosen for the car, it is watched for on
  all of them.

#### On a phone

On a narrow screen, such as the Home Assistant app on a phone, the sidebar
becomes one bar at the top: the name of the tab you are on, the connection dot,
**Refresh**, **Sync** and a menu button. The menu button opens every tab by
name, in the same sections, then the theme, shortcuts, notification, About and sign-out
buttons. Choosing a tab closes it, as does Escape.

#### Choosing a camera

The Library's camera list sits beside the search box, with each camera's clip count and
**All cameras** at the top. On a phone it is inside **Search & Filters**, and a chosen camera is
named above the clips with a button that goes back to all of them.

#### An empty Library

The Library tab opens on **This week**, and its **Today**, **This week** and
**Recognized** numbers and the counts in the camera list are worked out separately from
the filters, so a filter can match nothing while the camera list still counts every clip. When the
grid is empty and the library is not, it explains why: how many clips the library holds,
which date range is empty and when the newest clip is from (`newest_clip_at` on
`/api/stats`), with **Show all time** and **Clear all filters** buttons. If you have not
touched the filters and **This week** is empty, the Library shows older clips instead and says
so, rather than opening on an empty grid. The list is paged on the server (48 clips at a time,
**Load more…** for the next page), so a library of tens of thousands of clips opens as quickly
as a small one. Clips that have moved into a monthly ZIP (see `archive_after_days`) are listed
too, marked **Archived**; opening one takes it out of its ZIP into `/data/archive_cache` (the
20 most recently opened are kept) and plays it from there, so archiving never makes the Library
look empty. Deleting a clip, or its whole monthly archive (by hand or by the
[archive age limit](#archive-age-limit)), deletes that copy too, and the folder is emptied each
time the add-on starts. The Storage tab still manages the ZIPs. Reconnecting Google Drive does not change
which clips the Library lists. If the newest clip is older than you expect, the add-on has not
stored a newer one: the Status tab shows the newest clip's date, and a warning when Blink has
listed no new clip for 12 hours (the add-on also sends a Home Assistant notification, once
until clips start arriving again). See [Blink stops listing new clips](#blink-stops-listing-new-clips).

#### Blink stops listing new clips

In late November 2026 Blink's cloud stopped returning new recordings from the clip list that
older versions of the `blinkpy` library read (`/api/v1/accounts/<id>/media/changed`): the request
succeeds with an empty list, so nothing looks wrong, but nothing new is downloaded
([blinkpy issue 1354](https://github.com/fronzbot/blinkpy/issues/1354)). Add-on versions
6.2.3 and later read the newer clip list (`/api/v4/accounts/<id>/media`) that the Blink app
uses: 6.2.3 made that request itself, and from 6.2.4 on the add-on uses `blinkpy`'s own
(`blinkpy` 0.27.0 or newer). There is no fallback to the old list any more. Clips you already
have are never touched. If Blink lists nothing new for 12 hours, the Status tab and a Home
Assistant notification say so; check that clips appear in the Blink app, then look for
`Blink has listed no new clips` in the add-on log.

### Event-Driven Instant Download

| Option | Default | Description |
|--------|---------|-------------|
| `watch_ha_events` | `true` | Fast-poll when a Blink motion sensor in Home Assistant turns on |
| `fast_poll_duration` | `120` | Seconds to stay in fast-poll mode after a motion event |
| `fast_poll_interval` | `15` | Poll interval (seconds) while in fast-poll mode |
| `post_motion_delay` | `30` | Seconds to wait after motion clears before polling (5–300) |
| `event_cameras` | `[]` | Only fast-poll for motion from these cameras (empty = all) |

The motion sensors are the ones Home Assistant's own
[Blink integration](https://www.home-assistant.io/integrations/blink/) creates. The add-on finds
them in Home Assistant's entity registry, so it does not matter what they are called: a renamed
sensor still works, and a motion sensor from another integration is ignored. A sensor of your own
named `binary_sensor.blink_<camera>_motion` (a template sensor, say) counts too. The add-on log says
how many it found (`Watching 3 Blink motion sensor(s)`), or warns that it found none.

The integration itself only asks Blink for news every few minutes, so its motion sensor turns on no
sooner than that. To react faster, have an automation refresh the integration's entities more often
(the `homeassistant.update_entity` action), at the cost of more calls to Blink.

> **Tip:** Blink typically takes 15–60 seconds to encode and upload a clip after
> motion ends. The default `post_motion_delay` of 30 s is a good starting point;
> increase it if clips are missing from the first fast poll.

### Daily Digest

| Option | Default | Description |
|--------|---------|-------------|
| `digest_enabled` | `true` | Send a daily HA notification with a download summary. Needs `notify_ha` on; with it off the log says the digest was not sent |
| `digest_time` | `"08:00"` | Local time to send the digest (24-hour, e.g. `"08:00"`) |

Each digest covers the time since the previous one (the last 24 hours for the first):
the clips added to the library in that time, how many of the clips first analyzed then
are flagged suspicious, and each camera's new clips beside its week. A clip is counted
when it is downloaded, so one that arrives just after a digest is in the next one. The
library total includes archived clips. A digest Home Assistant does not accept (while it
is restarting, for example) is tried again on each poll until it does.

### ZIP Archiving

| Option | Default | Description |
|--------|---------|-------------|
| `archive_enabled` | `false` | Group old clips into monthly ZIP files |
| `archive_after_days` | `21` | Clips older than N days are archived (1–365) |

**Archiving does not make clips smaller.** Video is already compressed, so the
clips are stored in the ZIP as they are. Archiving keeps old months tidy, one
file each, but the space they use still counts toward `max_storage_gb`. ZIPs
made by earlier releases used compression and keep working, also when new clips
are added to them.

**`archive_after_days` must be lower than `retention_days`** (see
[Retention & Quota](#retention--quota) above, default `30`). Retention
deletes a clip's file — and its database row — outright once it crosses
`retention_days`, with no regard for whether it's been archived yet; if
`archive_after_days` isn't comfortably below that, retention deletes most
clips before archiving ever gets a chance to preserve them, and little to
nothing reaches your ZIP archives (or Google Drive, under the
`archived_only` backup policy) no matter how long the add-on runs. A
startup log warning calls this out if your configuration has it backwards.
If archiving fails altogether, retention waits for it (see
[When a housekeeping step fails](#when-a-housekeeping-step-fails)).

Eligibility is per clip, not per month: a clip is swept in the moment it
turns `archive_after_days` old, checked once per poll cycle. A practical
effect of this is that a given month's archive can appear to fill in
gradually over the following weeks, rather than all at once — the 1st of
the month crosses the age threshold roughly a month before the 28th–31st
does, so a mid-month check of that month's ZIP will often show it still
short a few of the month's later days. This is expected behavior for
age-based retention, the same way it would work anywhere else clips age out
on a rolling basis — it is not a sign anything is stuck. If you want
everything currently eligible archived immediately rather than waiting for
it to trickle in over the rest of the poll cycle's schedule, use **Run
Archiving Now** on the Storage tab's Archived Clips section, which sweeps
the full current backlog on demand.

#### Deleting archived clips

Deleting one archived clip removes its Library record; its video stays inside the
month's ZIP. When you delete the **last** clip the Library has in a ZIP, the ZIP
is deleted too.

Deleting a whole archive removes its Google Drive backups first, then the ZIP and
the Library records. If the add-on restarts part way, the archive stays listed
and you can delete it again. A clip archived meanwhile goes into a numbered ZIP
beside it.

A ZIP in `download_path/archives/` that the Library has no clips for, such as one
emptied this way by an earlier release, or one kept from before a reinstall, is
listed on the Storage tab as **No clips in the library** when no filter is set.
The add-on never deletes it on its own, because it cannot tell what is inside: copy
it somewhere else if you might want it, then delete it from the list. New clips
are not added to such a ZIP; they go into a numbered one beside it
(`blink_archive_YYYY-MM_2.zip`).

#### Archive age limit

Monthly archives are kept for ever unless you set an age limit on the Storage
tab, under **Archived Clips** (not on the add-on's Configuration tab). With a
limit of 1 to 3650 days, each check for new clips deletes the monthly ZIPs whose
**whole month** is older than that, together with their clips' Library records
and thumbnails. With `30`, January's archive goes early in March, 30 days after
the month ended, so a clip can be kept up to a month longer than the number
says. **Clips deleted this way are gone for good.**

Before a limit that would delete something is saved, the page shows how many
archives and clips it covers and asks you to confirm. Nothing is deleted at that
moment: it happens at the next check for new clips, so setting the limit back to
`0` before then keeps everything. The card also says how many older months are
being kept, and why. A change takes effect without a restart. The limit is not
part of a [backup](#backup--restore), so set it again after restoring onto a
new install.

A month is kept, whole, while its ZIP holds any of these:

- a **starred** clip;
- a clip flagged as **suspicious**, with `retention_keep_suspicious` on;
- a clip still **waiting for its Google Drive upload**;
- a clip restored from a backup without its ZIP, until the file is back.

The same rules decide what [counts as protected](#protected-clips). Copies
already on Google Drive are not touched (Drive has its own limits on the Storage
tab). A clip that was never queued for Drive is not waited for, so use **Back Up
Existing Clips Now** first if you want copies. Only ZIPs the add-on made, in
`download_path/archives/`, are deleted; an archive the Library has no clips for
is left alone. The age limit works on existing archives also with
`archive_enabled` off, and needs the clip library (`enable_library_db`).

**Stopping the add-on while it is archiving is safe.** A power cut, an update
or a restart part way through costs no clip: the month's ZIP is put back as
it was at the next start, and the clip that was being added is archived again.
For this, a small `.journal` file sits beside a ZIP while a clip is being
added to it (and a `.part` file while a new ZIP is being made). Leave them
there; the add-on removes them.

**A damaged archive is reported, never deleted.** If a ZIP cannot be opened
(a failing disk, an incomplete copy), Home Assistant shows a notification
naming it. The file and the Library records of its clips are kept, but those
clips will not play until you restore the file from a backup, or repair it
with `zip -FF`, under the same name. Meanwhile, new clips from that month go
into a numbered ZIP beside it (`blink_archive_2026-09_2.zip`). Deleting the
archive on the Storage tab still removes it and its records.

### Google Drive Backup

Everything about connecting an account, choosing a backup folder, and picking a
backup policy is done from the **Storage** tab in the web UI, not here — see
[Storage Tab — Google Drive Backup](#storage-tab--google-drive-backup) below
for setup steps. These two options are the only Google Drive knobs that live
in the add-on's own configuration, matching how `ai_batch_size`/
`ai_check_interval` work for the AI analysis queue:

| Option | Default | Description |
|--------|---------|-------------|
| `gdrive_batch_size` | `5` | Clips uploaded to Drive per check cycle (1–50) |
| `gdrive_check_interval` | `300` | Seconds between upload-queue checks (30–3600) |

### Sync Module Local Storage

When a USB drive is plugged into a Blink Sync Module, the module records clips to it
in addition to the cloud. Enabling this option instructs the add-on to also fetch those
locally-stored clips each poll cycle.

| Option | Default | Description |
|--------|---------|-------------|
| `download_local_storage` | `false` | Download clips stored on the USB drive attached to the Blink Sync Module |

**How it works:** After every normal cloud download the add-on checks each Sync Module
for a connected USB drive, fetches the clip list via the Blink cloud API (no direct LAN
access is required), and downloads any new clips into the same folder structure as cloud
clips. Local-storage clips are indexed in the database with `source = "local_storage"`.

**Which clips on the drive are downloaded:** the same settings as for cloud clips, with two
differences that come from the drive's clip list saying little about each clip:

- `camera_filter`, `time_window_start` and `time_window_end` apply as they do to cloud
  clips. A clip they leave out stays on the drive, so it is downloaded if you later change
  the setting to include it.
- `min_clip_duration` is checked after downloading, because the list has no durations. A
  clip that is too short is deleted from the add-on's folder again (never from the drive)
  and is not downloaded a second time, even if you lower the setting.
- `motion_only` cannot apply, because the list does not say what triggered a clip.
- `max_clips_per_poll` counts cloud and drive clips together. Cloud clips go first, then
  drive clips, newest first; the rest follow on later polls, so the first sync of a full
  drive is spread over several polls.

A drive clip that fails to download is retried with the same growing delay as a cloud clip
(see [How a clip is never skipped](#how-a-clip-is-never-skipped)) and does not hold up the
others. After it is given up on, it is tried again a week after its first failure, since it
is still on the drive. A clip you remove from the drive is no longer tried.

**A full USB drive:** when Blink reports a Sync Module's drive as full, the **Sync Module**
tab shows **Local Storage full** with a warning. Blink may not save new clips to a full
drive, so free up space or format it in the Blink app. With `download_local_storage` on, the
add-on also logs one warning and still asks for the clips already on the drive, downloading
them if Blink allows it; that part has not been tried with a real full drive.

**How full the USB drive is:** where a Sync Module reports it, the **Sync Module** tab
shows **USB drive 42% used**, and Home Assistant gets
[`sensor.blink_usb_storage`](#sensors). At 90% full, and again if Blink reports the drive
as full, the add-on creates one Home Assistant notification (even with `notify_ha` off),
which it takes down once the drive is below 85%. The figure is read about every 15 minutes
and nothing on the drive is changed. It does not need `download_local_storage`.

Blink does not document this reading. It has only been seen to work on a Sync Module 2.
If your Sync Module does not report it, you see no percentage, no sensor and no
notification, and nothing else changes; the add-on asks again once a day.

### Logging

| Option | Default | Description |
|--------|---------|-------------|
| `log_level` | `info` | `debug`, `info`, `warning`, or `error` |

---

## AI Video Analysis

The add-on can automatically analyse every downloaded clip for suspicious activity and
send alerts via the HA mobile app, email, or Discord. AI analysis is **disabled by
default**; set `ai_analysis_enabled: true` to turn it on.

### Enabling AI Analysis

| Option | Default | Description |
|--------|---------|-------------|
| `ai_analysis_enabled` | `false` | Enable AI clip analysis |
| `ai_provider` | `"ollama"` | Which AI backend to use (see providers below) |
| `ai_batch_size` | `10` | Maximum clips to analyse per batch run |
| `ai_check_interval` | `60` | Seconds between analysis batch runs |
| `ai_schedule_start` | `""` | Only run analysis after this time (`HH:MM`; empty = always) |
| `ai_schedule_end` | `""` | Only run analysis before this time (`HH:MM`; empty = always) |
| `ai_outage_alert_minutes` | `60` | Say so when analysis has not worked for this many minutes (see [When analysis stops working](#when-analysis-stops-working); `0` = off) |

### When analysis stops working

An expired API key, a provider outage or an empty balance leaves clips waiting or
marked failed, and suspicious-activity alerts stop. After
`ai_outage_alert_minutes` of that, one notice says so: a Home Assistant
notification (even with `notify_ha` off), plus the mobile app, email and Discord
channels that are turned on. Another follows once a clip is analyzed again, and it
replaces the first in Home Assistant.

The notice goes out when, for that long:

- the provider has not answered, or has refused requests (a rate limit or an
  empty balance), with clips waiting; or
- at least three clips have failed and none has been analyzed.

Only time when analysis was meant to run counts. Nothing is counted or sent
outside `ai_schedule_start` / `ai_schedule_end`, with AI analysis turned off, or
while the [monthly budget](#monthly-ai-budget) has paused it, which has a notice
of its own. Clips marked failed stay that way until you retry them on the AI tab.

### AI Providers

Eight providers are supported. Set `ai_provider` to one of the values below:

#### Ollama (Local/LAN) — `ollama`

Sends frames to an Ollama server running a vision model on your local network.
Free and fully private — no data leaves your home.

| Option | Default | Description |
|--------|---------|-------------|
| `ollama_url` | `""` | URL of your Ollama server, e.g. `http://192.168.1.10:11434` |
| `ollama_model` | `""` | Vision model to use (e.g. `llava:7b`, `llama3.2-vision:11b`). Use **Fetch Models** in the web UI to browse available models. |

**Give the model a larger context.** A clip's prompt and its frames can be longer
than the context Ollama gives a model by default, which is 4,096 tokens with less
than 24 GiB of video memory. Ollama may then cut the request short without an
error, so an answer can ignore your camera description or instructions. Raise it
on the Ollama server: set `OLLAMA_CONTEXT_LENGTH` (for example
`OLLAMA_CONTEXT_LENGTH=16384 ollama serve`), or move the context length slider in
the Ollama app's settings. A larger context uses more memory. `ollama ps` shows
what a loaded model was given. See Ollama's
[context length](https://github.com/ollama/ollama/blob/main/docs/context-length.mdx)
page.

The local model picker lists all installed models, with vision-capable models
first. The Cloud picker lists available vision models only and marks the top
two recommendations: [Gemma 4 31B](https://ollama.com/library/gemma4) and
[GLM-5.3-Flash](https://ollama.com/library/glm-5.3-flash). These Cloud models
are confirmed vision-capable by Ollama's model details API; the recommendations
are informed by their published vision benchmarks, not guessed from model
names.

#### Ollama Cloud — `ollama_cloud`

Uses the [Ollama Cloud API](https://ollama.com) instead of a local server. It
uses the same chat API format as local Ollama, so model selection and token
counting work the same way.

| Option | Default | Description |
|--------|---------|-------------|
| `ollama_url` | `""` | Leave empty to use the default Ollama Cloud endpoint |
| `ollama_model` | `""` | Model name (same as local Ollama) |
| `ollama_cloud_api_key` | `""` | API key from [ollama.com/settings/keys](https://ollama.com/settings/keys) |

When Ollama reports a usage or rate limit (HTTP 429), or that usage credit has run
out or a payment failed (HTTP 402), queued clips wait: the queue pauses its batch,
uses none of a clip's retries, and tries again at its next check. Analysis carries
on by itself once the limit has reset or the account has been topped up.

#### Moondream Cloud — `moondream_cloud`

Sends frames to the [Moondream Cloud API](https://docs.moondream.ai/api). Billed per
request; reasoning mode is enabled by default for better spatial analysis.

A request that fails is never read as "nothing there". If Moondream cannot detect or
answer on a frame (a rejected key, a rate limit, a server error, a timeout or an
unreadable reply), the clip is not marked as clear: the analysis fails, is retried like
any other provider failure, and shows the reason under **Failed Analyses** if it keeps
failing. An answer for a frame that was cut off before its verdict counts the same way.
A suspicious result from another frame of the same clip is still reported. All of this
applies to Moondream Local too, when the model fails on a frame or cuts off its answer.

With a protected vehicle, a frame showing another vehicle beside it and no person or
animal is not flagged, whether Moondream's answer is whole or cut off after saying it is
suspicious. Cars parking near yours are routine.

| Option | Default | Description |
|--------|---------|-------------|
| `moondream_api_key` | `""` | API key from moondream.ai |
| `moondream_finetune_model` | `""` | A fine-tuned checkpoint to use instead of the base model. Leave it empty and use **Activate** on the AI tab's [Fine-Tuning](#moondream-fine-tuning) panel: once a checkpoint has been activated there, the add-on uses the panel's choice and ignores this option. |

#### Moondream Local — `moondream_local`

Runs Moondream directly on the host device via the **Install** button in the AI tab.

> **Hardware note:** as of the `moondream` package's 1.x line, on-device inference
> requires an NVIDIA CUDA or Apple Silicon GPU — pure-CPU inference is no longer
> offered by the package. Most Home Assistant OS hosts do not have a GPU passed
> through to the add-on container, so this provider will report itself as
> unavailable on them, on **both** amd64 and aarch64; use `moondream_cloud` or
> `ollama` instead. (Before 4.1.0 this provider was amd64-only — the add-on's
> Alpine base image had no wheels for moondream's dependencies on aarch64; the
> 4.1.0 switch to a Debian base image removed that constraint.)

#### Anthropic (Claude) — `anthropic`

Uses the Anthropic Claude API for high-quality vision analysis. Billed per token.

| Option | Default | Description |
|--------|---------|-------------|
| `anthropic_api_key` | `""` | API key from [console.anthropic.com](https://console.anthropic.com) |
| `anthropic_model` | `"claude-haiku-4-5"` | Claude model to use. Use **Fetch Models** in the web UI to browse available models. |

Claude 5 models (Opus, Sonnet, Haiku 5.5, Fable) think before they answer, and that
thinking is billed as output tokens. The add-on leaves them extra room for it, so a
clip the model thinks hard about still gets its verdict; only tokens the model actually
uses are billed.

Claude models receive a dedicated system prompt that separates role/format instructions
from user content, improving JSON compliance. `claude-haiku-4-5` is the default as
the most cost-effective option.

#### OpenAI (GPT) — `openai`

Uses the OpenAI API for vision analysis. Billed per token. Any OpenAI vision model is
supported (GPT-4o, GPT-4.1, GPT-4-Turbo, GPT-5, and variants).

| Option | Default | Description |
|--------|---------|-------------|
| `openai_api_key` | `""` | API key from [platform.openai.com](https://platform.openai.com) |
| `openai_model` | `"gpt-4o-mini"` | GPT model to use. Use **Fetch Models** in the web UI to browse available models, newest first. |

GPT models use `response_format: json_object` to guarantee valid JSON output, and
`"high"` image detail for better scene analysis. `gpt-4o-mini` is selected by default
as the most cost-effective option. The o1/o3/o4-mini reasoning models and the entire
GPT-5 family use `max_completion_tokens` instead of the legacy `max_tokens` parameter;
this is handled automatically based on the model name.

Reasoning models think before they answer, and that thinking is billed as output
tokens. The add-on leaves them extra room for it, so a harder clip still gets its
verdict; only tokens the model actually uses are billed.

#### Hugging Face — `huggingface`

Uses [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers):
one token, and any vision model the providers behind it (Novita, Together,
DeepInfra, Scaleway and others) currently serve — Qwen, Gemma, GLM and so on.
Billed per token to the Hugging Face account the token belongs to.

| Option | Default | Description |
|--------|---------|-------------|
| `huggingface_api_key` | `""` | Hugging Face token with the **Make calls to Inference Providers** permission ([create one](https://huggingface.co/settings/tokens/new?ownUserPermissions=inference.serverless.write&tokenType=fineGrained)). Left blank, the add-on uses `hf_token` instead, so one token can serve both. |
| `huggingface_model` | `"google/gemma-4-26B-A4B-it"` | A model as `org/name`, optionally with a routing suffix: `:cheapest` (the least expensive provider), `:fastest` (the default if you add nothing) or a provider's name such as `:novita`. Use **Fetch Models** in the web UI to see the vision models available right now, cheapest first, with their price per million tokens. |

**What it costs — read this before choosing it for "free".** Hugging Face's
[pricing page](https://huggingface.co/docs/inference-providers/pricing) says
free accounts get no monthly Inference Providers credit: a free account must buy
credits, PRO includes a small monthly amount, and usage beyond it is
pay-as-you-go. Hugging Face adds no markup, so the price of a request is the price
the serving provider lists for the model. When the balance runs out, requests
fail with HTTP 402; the add-on reports that plainly, stops working through the
queue, and keeps the clips queued so topping up resumes them. Terms change, so
check the pricing page rather than relying on this paragraph.

**Models that think first.** The answer limit leaves room for a model's thinking,
which is billed as output tokens only when used. A provider that refuses the
larger limit is asked again with a smaller one.

**Notes**

- The default model was picked from the live catalog (a mixture-of-experts model
  served by several providers at a low price), **not from a benchmark on security
  footage**. The catalog changes weekly; treat the default as a starting point and
  judge a model on your own clips.
- The router passes your request to whichever provider serves it, and providers
  differ. If the provider rejects a response schema, the add-on asks for JSON in
  the prompt alone from then on. When a provider's error says a model accepts only
  one image per request, the log says so and names the fix: set
  `ai_frame_strategy` to `sequential`.
- Many models in the catalog think before they answer, and what they think about
  counts against the 1,024-token allowance for each reply. An answer that is cut
  off by that limit is treated as a **failed call**, not a verdict: the log says so
  and the clip is retried, because reading half of a JSON reply as "not suspicious"
  would hide an event. If it happens on every clip, choose a model that answers
  directly. (A complete answer that merely ends at the limit is kept.)
- Costs on the AI Usage tab are **estimates** from the rate listed for the
  provider that would have been chosen (a provider currently running a model free
  of charge counts as $0). Your Hugging Face billing page has the actual figure.
- The health check asks the Hub's `whoami` endpoint, which Hugging Face rate-limits
  on purpose, so a good result is reused for ten minutes; a failure is rechecked
  after thirty seconds.
- The clip frames are sent to Hugging Face and on to the provider serving the
  model, as they would be for any cloud provider.

#### Replicate — `replicate`

Uses [Replicate](https://replicate.com)'s **official** vision models (Gemini, GPT,
Claude and others) through its prediction API. See Replicate's
[documentation](https://replicate.com/docs/get-started/python) and
[pricing](https://replicate.com/pricing). Billed to the Replicate account the API
token belongs to. Replicate's documentation says official models are billed by
their output or input rather than by run time, and the language models by token.

| Option | Default | Description |
|--------|---------|-------------|
| `replicate_api_key` | `""` | API token from [replicate.com/account/api-tokens](https://replicate.com/account/api-tokens) |
| `replicate_model` | `"openai/gpt-4o-mini"` | An official model written `owner/name`. **Fetch Models** lists the official vision models; community models (which are called by version id) are not supported. |

**How it adapts to a model.** Every Replicate model names its own inputs — Gemini
takes `images`, the GPT models `image_input`, Claude a single `image` — so the
add-on reads the model's published input schema once and arranges the clip to
fit it, which is how a vision model Replicate publishes later works without a new
release. A model that takes a list of images gets the whole clip in one request. A
model that takes **one** image (Claude) is asked once per frame and the most
alarming answer is kept, which costs more requests and more input tokens than a
single call; seeing several requests for one clip is expected, not a fault. If any frame
gets no verdict (an empty answer, or one cut off before it), the other frames cannot clear
the clip: the analysis fails and is retried like any failed one, unless a frame has
already shown something suspicious. A model with no
image input, or none for a prompt, is rejected with a message saying so.

**Usage and cost.** Replicate's API carries no prices; each official model's page
shows its own. The AI Usage tab estimates cost from per-token rates copied from
those pages (checked 2026-10-12), so they can drift — Replicate does not promise
they stay fixed, and your Replicate dashboard has what you have actually spent.
`openai/gpt-5.6-sol` is not priced: its page describes a promotion that has ended
and its billing data disagrees with that text, so there is no figure to trust,
and it shows tokens and no cost. Token counts come from the prediction's
`metrics`, which Replicate lists as optional per model; a model that reports none
shows no tokens (the log says so once) rather than an estimate. Frames are sent
as base64 data URIs, which Replicate recommends for files under 1 MB; an analysis
frame is a 640-pixel JPEG. Each prediction is created with a four-minute
`Cancel-After`, so a request this add-on stops waiting for is not left running
indefinitely (Replicate's billing documentation notes that a cancelled run of an
official model may still be charged).

Replicate lowers the rate it allows an account as its credit runs low and limits
an account with credit but no payment method to six requests a minute; either
shows up as rate-limit warnings, and the clips stay queued.

#### Two-tier escalation (any provider)

Most motion clips are not suspicious, so paying for a strong model on every clip is
wasted spend or wasted time. When `ai_escalation_enabled` is on, every clip is first
analyzed with the normal `ai_provider`/model (tier 1). Only clips tier 1 flags as
suspicious are re-analyzed by `ai_escalation_provider` (tier 2) for a closer second
opinion, and the tier-2 verdict — not tier 1's — is what gets recorded and alerted on.
If tier 2's answer is not the JSON asked for, or does not say whether the clip is suspicious
(an empty object or an error, for example), tier 1's verdict is kept.

Cameras that view your [protected car](#vehicles-tab--protected-vehicle-monitoring) or a marked asset
are checked harder: a clip tier 1 calls quiet is double-checked too, and if either model
says it is suspicious, that wins. A plain-text answer (or JSON cut off after its verdict)
that reports suspicious activity counts, but it can never clear a flag.

| Option | Default | Description |
|--------|---------|-------------|
| `ai_escalation_enabled` | `false` | Master on/off switch for two-tier escalation. When off, `ai_escalation_provider`/`ai_escalation_model` below are ignored entirely and analysis runs on tier 1 alone. |
| `ai_escalation_provider` | `"ollama"` | Tier-2 provider, only used when `ai_escalation_enabled` is on: `"ollama"`, `"ollama_cloud"`, `"moondream_cloud"`, `"moondream_local"`, `"anthropic"`, `"openai"`, `"huggingface"`, or `"replicate"`. May be a **different** provider than `ai_provider` (e.g. tier 1 = `openai`, tier 2 = `moondream_cloud`) — it reuses that provider's own credential fields already configured above, no separate API key needed. This field always has a value (its dropdown can't be left blank) — `ai_escalation_enabled` is the actual disable switch. |
| `ai_escalation_model` | `""` | Model ID for the escalation provider (e.g. `"gpt-4o"`, `"claude-opus-4-5"`, or a Moondream fine-tune ID). Leave empty to use that provider's default/base model. Not applicable to `moondream_local`, which has no selectable model. |

Recommended pairings: `gpt-4o-mini` + `gpt-4o`, `gpt-5.4-nano` + `gpt-5.4`, or an
inexpensive tier 1 escalating to a more capable tier 2 of a *different* provider
entirely. Tier-1 and tier-2 token usage are tracked separately — the AI Usage tab
shows the escalation model as its own row (priced at its own rate) plus a running
count of how many clips were escalated.

The AI tab's Fetch Models picker works for the escalation model too, once
`ai_escalation_enabled` is on and `ai_escalation_provider` is connected — fetch,
pick from the list, and copy the id to paste into `ai_escalation_model`, the same
copy-to-clipboard flow the tier-1 model picker already uses.

> **Removed in 6.3.0:** the `openai_escalation_model` option, deprecated since
> 5.0.0 (and replaced by the three options above in 4.0.0). There is nothing to
> do if you still have it saved: at its first start the add-on turns it into
> the three options above and takes it out of your saved configuration. If
> `ai_escalation_enabled` is already on, or `ai_provider` is not `openai` (the
> old option did nothing then), your settings are left as they are and only the
> old option is taken out. Home Assistant may log that the old option "does not
> exist in the schema" during the update. If the add-on cannot save the change,
> its log says so; escalation still works, and it tries again at the next start.

#### Prompt caching (Anthropic and OpenAI)

Both paid providers bill a repeated prompt *prefix* at a large discount, and
this add-on sends a very repetitive prompt: the analysis rules and the
camera's own description are identical for every clip on that camera. That
reusable part is sent ahead of the frames so it can be matched, and no
configuration is needed to turn any of this on.

Whether it actually saves anything depends on one thing: **the reusable
prefix has to be long enough for the model to cache it.** It is the
configured `ai_prompt` plus that camera's description — roughly 1,400 tokens
with the shipped default prompt — and each provider sets its own minimum:

- **Anthropic** publishes a per-model figure: 512 tokens on
  `claude-opus-5`, 1,024 on Sonnet-class models and `claude-opus-4-8`,
  2,048 on `claude-opus-4-7`, and 4,096 on `claude-haiku-4-5` (the default)
  and `claude-opus-4-6`. The shipped prefix clears the first two groups and
  not the last two.
- **OpenAI** does not publish one for the models its Chat Completions API
  reaches, and places the boundary itself at fixed intervals. Measured on
  `gpt-5.4-nano` with this add-on's request shape, the first boundary falls
  just under 1,900 tokens — so the shipped default prompt lands a little
  short of it and nothing is cached. `gpt-5.6`-tier and `gpt-6` models
  cache nothing here at all: their prompt caching is a feature of OpenAI's
  newer Responses API, which this add-on does not use.

A longer `ai_prompt` — your own house rules, extra examples, a fuller camera
description — crosses those thresholds on its own and caching starts
working with no other change. There is no need to guess whether it has: each
analysis logs `cache=<read>r/<written>w` on its summary line, and if three
requests in a row cache nothing the add-on says so once, in plain terms,
naming the model and the size of the prefix.

The prompt is **not** padded automatically to reach a threshold. The only
blocks big enough to move are the protected-vehicle rules and the output
rules, and re-ordering those changes how clips are judged — not a trade
worth making for a few cents a month.

### Monthly AI budget

The **AI Usage** tab has a **Monthly Budget** card for paid providers. Enter an
amount in US dollars (0, the default, is off) and choose what happens when it is
used up:

- **Only warn me** (default): a notice goes out and analysis carries on.
- **Pause automatic analysis**: the add-on stops making paid calls of its own
  until the next month or until you raise the budget.

You are notified at 80% and at 100%, once each per month and budget amount, as a
Home Assistant notification (even with `notify_ha` off) and on the alert
channels you have set up (phone, email, Discord).

While paused:

- New clips are still downloaded and stay **waiting** for analysis. They are not
  marked clear, so no alert is raised for them either. The AI and Status tabs say
  so, and how many are waiting.
- **Analyze Now**, **Test Analysis** and bulk analyze still work after you
  confirm, and Security Assistant questions are still answered. Both count toward
  the month.
- When analysis resumes, clips that arrived in the last 24 hours are analyzed.
  Older ones are moved to the AI tab's **Failed Analyses** list with that reason,
  where you can retry any or all of them. This keeps a long pause from delaying
  new alerts or using up the new month's budget on old footage.
- If your first model is local (Ollama or Moondream Local) and only the
  [escalation](#two-tier-escalation-any-provider) model is paid, clips keep being
  analyzed by the first model and only the second one is held back.

The figures are **estimates**: the tokens each request reported, at the
provider's list price. The provider's billing page has the actual charge.

- A month is a calendar month in Home Assistant's time zone.
- Deleting clips or pressing **Clear Stats** does not give money back to the
  budget.
- A model the add-on has no price for (Ollama Cloud, or an unlisted model name)
  cannot be budgeted, and the card says so instead of showing $0.
- An analysis that fails counts for the tokens its requests reported before it
  failed, and so does every retry.
- Not counted: a request that got no reply, so no token count (a timeout, for
  instance), object detection run on Hugging Face, and Moondream fine-tuning.
- Local providers cost nothing and are never paused.

### Analysis Prompt & Behaviour

| Option | Default | Description |
|--------|---------|-------------|
| `ai_prompt` | _(see config.yaml)_ | Global prompt sent to the AI for each clip. Must request a JSON response with `"suspicious"`, `"confidence"`, and `"description"` keys. |
| `ai_car_description` | `""` | Description of a vehicle to protect (e.g. `"Silver Kia Forte, parked in the driveway"`). When set, the AI applies strict distance rules and flags anyone within ~2 feet of the vehicle as suspicious. |
| `ai_car_cameras` | `[]` | Camera names for which car-proximity rules apply. Must match your Blink camera name (capitals are ignored). Leave empty to apply to all cameras. Cameras not listed focus only on their own description, preventing false positives on cameras that cannot see the car. Easier to set via the **Vehicles** tab in the web UI, which lists your actual cameras instead of requiring you to type the name. |
| `ai_min_confidence` | `0.5` | Minimum confidence threshold (0.0–1.0) for sending suspicious-activity alerts. Clips are still analysed and stored; only alert dispatch is gated. The default matches the confidence floor the AI prompt itself uses for a genuine suspicious verdict, so low-confidence hedges don't spam notifications. Set to `0.0` to send alerts for every result, or higher (e.g. `0.7`) to only alert when the AI is very certain. It can also be changed in the Biometrics tab's [Detection settings](#detection-settings) window, which then wins over this option. |
| `ai_suspicious_keywords` | _(list)_ | Words that trigger a suspicious flag when an AI plain-text response uses them (the fallback when the AI does not return valid JSON). See [Answers that are not valid JSON](#answers-that-are-not-valid-json). |

#### Answers that are not valid JSON

Small local models sometimes answer in prose, and any model's answer can be cut
off by its token limit. The add-on reads such an answer in this order:

1. **The verdict it states.** A `suspicious` value that can still be read in
   broken JSON, or on a line of its own such as `Suspicious: no`, is used, with
   the confidence and description if those are there too.
2. **A failed analysis**, when the answer was meant to be JSON and no verdict can
   be read from it: cut off or broken, or whole but saying neither yes nor no,
   such as an empty object, an error message or a description alone. It is
   retried, and the clip is marked failed if it keeps happening, instead of being
   recorded as clear or given a guessed verdict. A whole JSON answer with no
   verdict is still flagged if it uses one of your suspicious keywords: in its
   description when it has one, or under other field names when it does not.
3. **The suspicious keywords**, for prose. A keyword the answer denies does not
   count: "not suspicious", "no signs of theft or vandalism" and "nothing
   suspicious" raise no flag. Only plain denials are recognised, so an unusual
   wording still counts.

JSON that gives a verdict but no description is accepted, and the clip's summary
says that the model gave none. A verdict written as a word is read too: `"yes"`
or `"true"` flags the clip and `"no"` or `"false"` does not.

This also holds when a clip is analyzed one frame at a time (the `sequential`
frame strategy, a one-image Replicate model, and the Moondream providers). A
frame answered in prose that uses a suspicious keyword flags the clip, even if
the other frames are clear.

### Frame Extraction

| Option | Default | Description |
|--------|---------|-------------|
| `ai_max_frames` | `5` | How many frames are **sent to the AI** for a clip of 30 seconds or less (1–100). This is the number that drives API cost. It is not how many are extracted — see below. |
| `ai_max_frames_long_clips` | `0` | How many frames are sent for a clip **over 30 seconds** (0–120). `0` sends twice `ai_max_frames`. |
| `ai_frame_interval` | `2.0` | The **widest** gap between the frames ffmpeg extracts (0.5–30). This sets how dense the pool of *candidates* is, not how many reach the AI. A clip too short to fill that pool at this spacing is sampled more often instead — never less. |
| `ai_frame_strategy` | `"adaptive"` | How the frames that are sent get chosen out of that pool (see below). |

The frame counts and the interval do different jobs, and it is worth being
precise because guessing wrong here is how people end up paying for frames they did not need.

**Extraction** pulls one frame every `ai_frame_interval` seconds, for enough
frames to cover a whole 60-second clip — at the defaults that is 30 frames, and
it does not depend on `ai_max_frames` in any ordinary configuration. **Selection**
then picks `ai_max_frames` of those to actually send (on a longer clip, the
long-clip number below). So raising
`ai_max_frames` buys you a denser sample of the clip, never a *longer* stretch of
it: coverage is already the whole clip.

A **short clip is sampled more often than `ai_frame_interval` asks for**, because
otherwise there would be nothing for selection to do. ffmpeg can only produce
`duration ÷ interval` frames, so at the defaults a 10-second clip yields exactly
5 candidates for a 5-frame budget — every strategy then sends all 5 and behaves
identically — and a 5-second clip sends 3 frames when you asked for 5. Most Blink
clips are 10–20 seconds long, so the add-on tightens the spacing until the pool is
full again (down to a 0.5-second floor). Nothing about this costs more: how many
frames are *sent* is still `ai_max_frames`. The one exception is `"sequential"`,
which sends one request per frame and on a very short clip was previously sending
fewer than the budget you configured.

**Clips over 30 seconds have their own number**, `ai_max_frames_long_clips`
(Blink clips run up to 60 seconds). Left at `0` they get **twice**
`ai_max_frames` — 10 rather than 5 at the defaults — because one budget spread
over 60 seconds samples half as densely as the same budget over 30. Set it to
spend more or less than that on long clips, without changing what a short clip
costs. **More frames cost more**: at `20`, a long clip costs about twice what it
does at `10`. The add-on's log says at start-up how many frames a short and a
long clip send, and so does the **Current Provider** card on the AI Usage tab.

When you set a number here, the add-on extracts frames closely enough to supply
it, down to one every half second, so a 40-second clip can supply at most 80. A
larger setting sends every frame the clip has. It also means more frames for
ffmpeg and the computer-vision stages to work through. A clip whose length is
unknown is sampled every `ai_frame_interval` seconds, so it sends no more than
that yields.

#### Frame Strategies

`"adaptive"`, `"smart"` and `"uniform"` all send the same number of frames in a
single request, so **they cost exactly the same** — there is no cheaper option to
trade accuracy for. The two frame counts are the only levers on token cost.
`"sequential"` is the expensive one: it re-sends the whole prompt with every
frame, roughly 2.6× a single call at the defaults.

| Value | Behaviour |
|-------|-----------|
| `"adaptive"` | **(Default since 6.0.6 — recommended.)** Spends the budget on the clip's one busiest stretch rather than spreading it. `"smart"` enforces a minimum gap between picks so they cover the whole timeline, which means a six-second event inside a 60-second clip gets **exactly one frame** — and stays at one however high the frame count goes, so the larger budget a long clip receives buys no extra look at what actually happened. This one takes the peak-motion frame, the first and last for context, then works outward from the peak through the event before spending anything elsewhere. If a clip has no single concentrated event — steady wind, a slow pan, or two separate bursts several seconds apart — it falls back to `"smart"` and picks identically, so it is never the worse choice, only a different one when there is something to aim at. |
| `"smart"` | Ranks the extracted pool by inter-frame motion-diff (PIL) and sends the peak-motion frame, the first frame and the last frame, then fills any remaining budget by motion score while enforcing a minimum spacing so the picks spread across the clip instead of clustering on one burst. When the budget is smaller than three the peak wins first — a single frame of the scene *before* anything happened is rarely worth sending. It also asks ffmpeg for 2× as many candidates as the clip will send — which raises the pool above the 60-second coverage floor only if `ai_max_frames` is above 15 at the default interval, but is also what decides how finely a short clip gets sampled. Best accuracy for a given number of API calls. |
| `"sequential"` | Chooses frames exactly as `"smart"` does, then sends each one as its own AI call and keeps the most alarming answer (suspicious beats non-suspicious; higher confidence breaks a tie). Useful when a model reads one image better than a batch — but note it costs one request per frame rather than one per clip. If any frame gets no answer (a failed request, or an answer cut off before its verdict), the other frames cannot clear the clip: the analysis fails and is retried like any failed one, unless a frame has already shown something suspicious. Works with all eight providers. |
| `"uniform"` | Skips motion analysis entirely and spaces the frames it sends evenly across the whole extracted pool. Pick this only if you specifically want sampling that ignores what is happening: because it never looks at motion, it can send the AI **no frames of the event at all** when that event was brief. On the same set of simulated clips used to compare the others, that happened on 2 of 14 — a car passing early in the clip, and someone arriving near the end. Kept for existing configurations. |

### Per-Camera Configuration

You can set a description and a custom prompt for each camera without editing YAML —
use the **Camera Configurations** section in the web UI **AI tab**. It lists your
actual Blink cameras so you can't mistype or mismatch a name, and changes are saved
to `/data/camera_configs.json` and take effect immediately without restarting the
add-on. This is the recommended way to configure per-camera settings.

You can also configure these in `config.yaml` for YAML-based setups, but the `camera`
value in each entry must exactly match your Blink camera's name (case-sensitive) —
the add-on has no way to validate a typo against your actual cameras from the options
form, and a mismatched name silently fails to apply:

| Option | Default | Description |
|--------|---------|-------------|
| `ai_camera_descriptions` | `[]` | Per-camera descriptions. Example: `[{camera: "Driveway", description: "Points at driveway; silver Kia Forte parked left"}]` |
| `ai_camera_prompts` | `[]` | Per-camera prompt overrides. Example: `[{camera: "Driveway", prompt: "Focus on vehicle proximity."}]` |

### Vehicles Tab — protected-vehicle monitoring

Everything about protecting a specific vehicle lives in its own **Vehicles**
nav tab (moved out of the AI tab in 5.0.0, since it's a distinct concern from
per-camera AI prompt tuning):

- **Protected Vehicle Description** — describe the vehicle (make/model/color)
  so the AI can identify it. This is now editable directly from the web UI
  (previously only settable via the add-on's Configuration tab as
  `ai_car_description`) and takes effect immediately, no restart needed.
- **"Protected vehicle visible from this camera"** — per camera, enables
  car-proximity rules for that camera without editing `ai_car_cameras` in the
  add-on options. Has no effect until the description above is also set — the
  AI needs to know *what vehicle* to protect, not just which camera can see
  it; the tab shows a warning banner until both are set.
- **Visual car-zone picker** — once a camera is checked, pick one of its
  recent clips and either click-drag a rectangle over where the vehicle
  normally sits (drag the corner handles to resize, drag the body to move),
  or switch to **Freeform** and trace a lasso outline around the vehicle's
  actual silhouette — release the pointer anywhere to auto-close the shape,
  no need to trace precisely back to the start point. Freeform is worth
  reaching for when a rectangle would necessarily include a lot of
  neighboring pavement/another vehicle (e.g. a car parked at an angle, or
  tightly boxed in). Clicking **Save zone** captures a still reference image
  of the exact frame the zone was drawn on alongside it: once saved, the tab
  always shows that frozen snapshot with the zone overlaid, not whatever
  clip happens to be newest whenever you revisit it later — so a car, person,
  or anything else that shows up in a *newer* clip never appears to overlap
  a zone that was set before it arrived. Click **Edit zone** to redraw from a
  fresh frame (always one of that camera's own clips — a zone cannot be saved
  against another camera's picture), or **Clear zone** (with a confirmation prompt) to remove it
  and its reference image entirely. Since a Blink camera doesn't move, the
  zone itself is stable ground truth that doesn't depend on any single
  clip's object detection succeeding: it sharpens accuracy in two ways — a
  code-computed "zone motion" signal (what share of the clip's overall
  motion happened inside the zone vs. elsewhere, using true point-in-polygon
  matching for freeform zones) is added to the AI's evidence, and for
  Moondream providers it's used as a fallback proximity reference when a
  clip's vehicle detection finds nothing at all. With the enhanced
  detection pipeline on, the zone is also how the structured security layer
  knows **which** car is yours (see [Which car is
  yours](#which-car-is-yours)) and where "entered the protected zone"
  begins — so it is worth drawing even with a single car in view. Clear the
  zone to skip it; the AI prompt's distance rules and description-based
  disambiguation work the same either way.

> **Priority:** `camera_configs.json`/`vehicle_settings.json` (both set via
> the web UI) are the primary source for descriptions, custom prompts,
> car-camera flags, zones, and the protected-vehicle description.
> `ai_camera_descriptions`/`ai_camera_prompts`/`ai_car_description` in
> `options.json` serve as fallbacks for cameras/settings not yet configured
> in the web UI.

### Assets Tab — marking the things you want protected

The **Assets** tab (between Vehicles and Biometrics) is for everything
*else* on the property you want watched most closely: a front door, the spot
where parcels are left, a mailbox, a gate, a garage door, a window, a bike,
a barbecue or generator. Each camera gets a card; mark an asset by choosing
what it is, giving it a name, and drawing it on that camera's frame — a
rectangle, or a freeform outline traced like the Vehicles tab's lasso. A
camera can hold up to twelve, a camera that sees the protected vehicle can
have assets too, and every camera keeps its own.

**It is entirely optional.** A camera with nothing marked is analysed
exactly as it always was — same prompt, same frames, same protection. Marking
assets adds to that; it never replaces it, and nothing outside a marked zone
is judged any differently. What marking one adds, for that camera only:

- **The AI is told what and where each asset is** — by the name you gave it,
  what kind of thing it is, where it sits in the frame ("in the lower left
  of the frame"), and the optional "what it looks like" description — along
  with what counts as suspicious at that kind of thing and what is routine.
  A door is walked up to all day, so knocking, ringing and deliveries are
  routine while trying the handle or lingering is not; a bike or barbecue
  is something nobody else should be handling at all. The model is asked to
  name the asset in its description, so a notification reads "a person is
  standing at the mailbox" rather than "a person is near the house".
- **The frames it is shown are chosen for activity at your assets**, rather
  than for whatever moved most anywhere in view — a car driving past on the
  street no longer crowds out the moment someone reached the parcel spot —
  and the prompt says which assets the clip's motion was concentrated at.
- **A quiet verdict gets a second look.** With a second-opinion model set up
  (`ai_escalation_provider`), a clip the first model called quiet is
  double-checked on these cameras, as it already is on protected-vehicle
  ones.
- **The short-clip and calm-background hints no longer argue against a quick
  grab.** Carrying off a parcel takes seconds, so "brief means routine" is
  withheld at marked assets.
- **With Enhanced Detection on, each asset gets the security layer's own
  checks** (see [Structured Security Analysis](#structured-security-analysis)):
  someone entering its area, standing at it, lingering, reaching for or
  touching it, and — new — the asset's own area **looking different after
  someone was at it** (`asset_disturbed`), which is the only evidence a
  camera has that a parcel or a bike went missing. Every such event names the
  asset, and the Security Events timeline shows which asset each clip was
  about. Touching a door, gate, garage door, mailbox or parcel spot is its
  ordinary use, so those never produce a contact event; contact with a bike,
  window, piece of equipment or anything else is reported. A possible impact
  remains a protected-vehicle event only — knocking on a door is exactly a
  raised arm at a confirmed touch, and an impact withholds the face bypass.

An approved household member recognized on the Biometrics tab is routine at
any asset, exactly as they are elsewhere: collecting your own parcel does
not raise an alert.

Each card shows the camera's frame with every asset outlined, how many clips
this week had an event at each, and a switch to stop watching one without
deleting it. Names must be unique on a camera, because the name is how the
analysis and every security event refer to it. Assets live in
`/data/protected_assets.json` and follow a camera rename.

### Smart Security Brain (Anomaly Detection)

The add-on builds a behavioural baseline for each camera over time, recording per-camera
hourly event frequency and average clip duration in the clip library database with every
download. This
data powers an **anomaly score** (0.0–1.0) computed for every clip that goes through AI
analysis.

A clip is scored against what the camera saw **before** it, so the first clip ever
recorded in an hour gets the highest score for that hour (0.5). One visit is
usually several clips, so an hour is not ordinary just because it has some
history: until the camera has seen it on **three different days**, it scores at
least 0.35 (very rare). A camera upgraded from 6.2.5 or earlier has no record of
days, so each clip it had already counted stands in for one. The score is kept
with the clip when it is downloaded, so analyzing it again later gives the same
figure. Hours are your local ones, so a daily routine stays at the same hour when
the clocks change. When you update from 6.2.5 or earlier, the history already
learned (which was kept in UTC) is moved once to local hours using the current
time difference; the part recorded under the other daylight saving setting lands
one hour out and evens out as new clips arrive. A backup made by 6.2.5 or earlier
is moved the same way the next time the add-on starts after restoring it.

- **Anomaly score 0.0–0.5:** Normal activity for this camera and time of day.
- **Anomaly score ≥ 0.6:** The AI prompt automatically includes a **BEHAVIOR ALERT**
  flag, telling the model to apply heightened scrutiny.
- **Activation threshold:** The system activates after approximately 30 events per
  camera to avoid false positives on new installs.

Every AI call also includes the clip's local time label ("early morning", "evening",
"night", etc.) derived from the clip timestamp, so the model can calibrate what
constitutes suspicious behaviour for that time of day.

The `anomaly_score` is stored in the `analysis_results` table and returned by the
`/api/ai/results/{clip_id}` endpoint (and as part of each clip's data from
`/api/clips`) so you can query and filter by it.

### Visual Scene Baseline

Blink cameras are fixed in place, so a given camera's clips almost always frame the
same porch, driveway, or yard. The add-on takes advantage of this: alongside the
time-of-day/frequency anomaly score above, it also learns what each camera's
background normally looks like.

- Each analysed clip's opening frame is reduced to a small grayscale thumbnail and
  blended into a running per-camera baseline — two of them, in fact: one for
  daylight colour frames and one for the monochrome infrared frames a Blink camera
  switches to after dark. The same view by day and under infrared is two different
  pictures, and a single average of both (as before 6.0.7) made most night clips read
  as "differs from its usual background". Each builds its own history, so the night
  baseline starts reporting once it has 20 night clips behind it.
- Once a camera has built up enough history (20 clips), each new clip's opening frame
  is compared against that baseline. A frame that closely matches the camera's usual
  background nudges the AI toward a calm, routine read of the activity; a frame that
  looks visually different (an unfamiliar object, vehicle, or obstruction in view) is
  flagged in the prompt as worth a closer look, without being treated as a verdict on
  its own.
- The baseline only learns from clips the AI did **not** flag as suspicious, so a
  genuine intruder or one-off anomaly can't teach the system to treat itself as
  normal.
- **A camera that is moved, or put back slightly differently, relearns its view.**
  Blink cameras get knocked, re-aimed, or end up a little off after you change their
  batteries. A clip whose opening frame differs from the learned background is not
  blended into it (so a visitor, who is in one clip only, never becomes "normal"); it is
  held back instead, and once **five clips in a row differ from the background in the
  same way**, the background is replaced by their average in one step. A view that is only
  a little different (a few percent of the frame — a camera re-seated after a battery
  change) is noted in the log (`The view of camera ... changed slightly`); one that is very
  different (the camera was moved or re-aimed) is logged as a warning (`The view of camera
  ... changed a lot`) — if you see that one, check that the camera's car zone (Vehicles tab)
  and any marked assets (Assets tab) still line up with the new picture, since you drew
  them on the old one. Day and night backgrounds follow a move separately, so a camera
  moved in daylight finishes relearning its night view after five night clips. The 2% / 12%
  / five-clip numbers are judgement calls tried on drawn scenes, not measured on real
  cameras, and nothing about this is configurable.
- Pressing **Analyze now** or **Test Analysis** on a clip that has already been analysed no
  longer feeds its picture into the background again (it used to, so a few presses on one
  odd clip looked like several clips showing a changed view).
- This activates automatically — no configuration needed — and complements rather
  than replaces the anomaly score above.

### Feedback & Adaptive Learning

Every analysed clip's AI panel (in the clip modal) has **✅ Correct** / **❌ Not
suspicious** buttons, plus an optional note. This feedback actually changes future
behaviour, per camera, in two ways:

- **Notification threshold auto-tuning.** Repeated "not suspicious" corrections on
  false-positive alerts for a camera gradually raise that camera's effective
  confidence threshold for sending a *notification* — clips are still analysed and
  the description is still stored either way, only whether it's worth interrupting
  you is affected. It only ever raises the threshold, by up to 0.15 and no further
  than 0.95, and never below your own `ai_min_confidence`. The adjustment decays
  automatically as old corrections age out of the trailing window, so it never needs
  a manual reset.
- **Prompt guidance.** Corrections with a note are folded into that camera's prompt
  as bounded few-shot context ("a past clip on this camera was marked suspicious, but
  a human reviewer said this was WRONG: ..."), so the same mistake — in either
  direction, missed or over-flagged — is less likely to repeat.

This is why accurate feedback matters: it's the mechanism for teaching the AI your
specific cameras, routine, and protected assets over time, not just a rating left on
a shelf.

### Prompt Debugging

`ai_prompt_debug_enabled` (off by default) stores each clip's exact prompt text
(not the image frames) alongside its analysis, viewable via a **📝 Prompt** button in
the clip's AI panel. Useful when tuning per-camera prompts/descriptions and wanting
to see exactly what the model was asked, including the automatically injected
proximity/zone/anomaly hints described above.

### Moondream Fine-Tuning

For `moondream_cloud`, the AI tab's **Fine-Tuning** panel manages Moondream's cloud
fine-tuning API directly from the web UI: create a fine-tune, list checkpoints, and
**Activate** one to use for live inference instead of the base model. It takes effect
without a restart and is remembered across restarts. Deleting the fine-tune in use goes
back to the base model.

**Training from your feedback.** Every 👍/👎 you give a clip's AI verdict (see
"Feedback on AI analysis" above) is stored, and the panel's **Train from Feedback**
button turns unused feedback into real training steps: for each pending correction, it
re-extracts a representative frame from that clip, pairs it with the camera's analysis
prompt and the corrected suspicious/not-suspicious verdict (falling back to the
original verdict for 👍 feedback with no explicit correction), and runs one supervised
fine-tuning step per example against the fine-tune you select. Feedback rows are marked
consumed once trained, so repeated runs only pick up what's new since the last one —
the panel shows how many corrections are currently queued. After a training run,
**Save Checkpoint** persists the result so it shows up under **Checkpoints** to
activate.

### Computer-Vision Enhancement Pipeline (optional, heavy)

⚠️ **Resource warning:** the stages below require substantially more CPU and RAM
than the rest of this add-on, and download large ML models (100MB-800MB+ each,
cached under `/data` after first use). Comfortable on a Raspberry Pi 5 (8GB) or
better. Every one of them is off by default, and clip analysis works exactly as it
did before this section existed with them all left disabled — the AI provider
(Ollama/Anthropic/OpenAI/Moondream) still makes every suspicious/not-suspicious
call; these stages only feed it better evidence.

ℹ️ **Raspberry Pi 4 and older:** PyTorch (which every stage below depends on) has
long-standing, still-unresolved upstream crash reports (`illegal instruction`, e.g.
[pytorch/pytorch#176993](https://github.com/pytorch/pytorch/issues/176993)) on the
Pi 4's Cortex-A72 CPU, which lacks the ARMv8.1 LSE atomic instructions PyTorch's
official ARM builds assume are available. Raspberry Pi 5's Cortex-A76 does not have
this limitation. Because this is a hardware-level crash rather than a Python
exception — nothing catches it after the fact — this add-on checks CPU compatibility
(`/proc/cpuinfo` for the `atomics` feature flag) *before* ever attempting the import
that would trigger it, for every stage below plus local face recognition. On an
incompatible CPU, those stages automatically report themselves unavailable (a
warning in the add-on log, no crash) instead of running; everything else is
unaffected. You don't need to manually avoid enabling these options on a Pi 4 — the
add-on won't let the risky code path run either way — this is just the reason
you'll see them report unavailable there.

| Option | Default | What it adds |
|---|---|---|
| `ai_enhanced_detection_enabled` | `false` | Frame preprocessing (CLAHE contrast enhancement + light denoising, OpenCV), object detection + tracking (YOLO + ByteTrack, via Ultralytics), monocular depth estimation (Depth Anything V2, via transformers), and pixel-level contact segmentation (SAM2, via transformers) — one switch for all four. Depth estimation and contact segmentation have always required object detection to run at all, and there was no real value in toggling preprocessing/detection independently, so earlier versions' four separate settings just multiplied untested on/off combinations without a matching benefit. Adds a code-computed **OBJECT DETECTION** hint (what was detected — people, vehicles, and animals — and how close a detected person or animal is to a detected vehicle), a **TRACKING** hint (lingering/casing vs. briefly passing through, via ByteTrack's frame-to-frame continuity), a **DEPTH ESTIMATE** hint ("overlapping in the 2D frame" vs. "actually at the same distance from the camera" — catches the case where a person or animal only *looks* close to the protected vehicle because of the camera angle), and a **CONTACT ANALYSIS** hint (refining a bounding-box overlap into an actual touching-or-not judgment, e.g. a dog jumping on the car vs. merely standing nearby, using each object's real visible outline). Vehicle-distance/depth/contact language only ever applies on a camera actually designated to view the protected vehicle (`ai_car_cameras`) — other cameras stay isolated even if they happen to detect an unrelated car. Detected objects also show up as a compact chip summary (e.g. "🧍 2 people 🚗 1 car") in the Library clip modal's AI panel — a quick at-a-glance count, not a bounding-box overlay, so it stays out of the way for anyone with this feature off. Each chip's number is how many distinct ones **appeared in the clip**, not how many boxes the detector stored: it runs over every sampled frame, so one parked car across a twelve-frame clip is one car, not twelve. They are counted by the tracker's own identities, the same ones the security layer groups its events by — so the chips and a "2 separate people were tracked" event can never disagree — which also means the count is only as good as the tracking, and tracking is only as good as the number of frames analyzed. One correction is made for anything that is not a person: the tracker can lose a parked car for a few frames and give it a new identity when it sees it again, so two identities whose boxes sit in the same place and were never in the same frame count as one (this is what showed 8 cars for a clip with 6). People are always counted by the tracker's identities, with one exception: a person the detector boxed twice in the same frame (the upper body inside the whole body, which the tracker can give an identity of its own) is one person, in these chips and in the "separate people" event alike — a box counts as the same person when at least 70% of it lies inside a more confident person box in that frame. Two people standing apart, or one partly in front of another, are still two. When the detector reports one spot as both a person and an animal, only the name it is more sure of is kept, so a dog is not also counted as somebody being there. Hover a chip for the raw box total behind it and the detector's best confidence. Frames are sampled seconds apart, so someone who has moved between two of them cannot be matched to their earlier box; they are still detected and counted in every frame they appear in, but a box that could not be matched carries no tracker identity (and so does not count toward the TRACKING hint or "separate people" events). |
| `ai_vision_backend` | `local` | Where the object-detection stage runs: `local` (on this device) or `huggingface` (on Hugging Face's servers, for hardware that cannot run the model). **`huggingface` uploads the sampled clip frames** — read *Running object detection on Hugging Face* below before turning it on. |
| `ai_remote_detection_model` | `facebook/detr-resnet-50` | The Hugging Face object-detection model used when `ai_vision_backend` is `huggingface`. Its serverless inference currently serves `facebook/detr-resnet-50` and `facebook/detr-resnet-101`. |
| `ai_object_detection_model` | `yolo26n.pt` | Which Ultralytics model the detection stage above runs. YOLO26 (`yolo26n/s/m/l/x.pt`) is the current generation — end-to-end inference, lighter and more accurate than YOLO11 at every size — and is the default; `yolo11n/s/m/l/x.pt` are **deprecated**: a configuration that still names one keeps starting, but the add-on loads the **YOLO26 model of the same size** instead (`yolo11s.pt` becomes `yolo26s.pt`), downloading it once on first use, and logs a warning naming the option at start-up. Your saved option is not rewritten, so choose the YOLO26 model on the Configuration page to stop the warning; the YOLO11 choices will be removed in a later release. If the YOLO26 file cannot be downloaded or loaded and the YOLO11 file is already on the device, the YOLO11 one keeps running until the add-on is restarted, when the switch is tried again. YOLO27 will be added when Ultralytics publishes weights for it — as of December 2026 it is announced but not released. "n" (nano) is fastest/lightest and the recommended starting point on CPU-only hardware; "s"/"m"/"l"/"x" trade speed for accuracy, with "x" (extra-large) the most accurate and much slower. Small subjects are where the sizes differ most: measured on 75 real dogs rendered into camera clips, a dog about 100px tall in a 1080p frame was found at night 2 times with `yolo26n`, 16 with `yolo26s` and 21 with `yolo26m` (13, 29 and 39 by day), at roughly 2× and 5× nano's detection time, with no more phantom animals in scenes that had none. If a pet or other small animal keeps going unnoticed, try `yolo26s` first. |
| `ai_depth_estimation_model` | `depth-anything/Depth-Anything-V2-Small-hf` | Which Depth Anything V2 checkpoint the depth-estimation stage above runs. "Small" (default) is fastest/lightest and Apache-2.0 licensed; "Base"/"Large" are more accurate but slower/heavier, and are licensed CC-BY-NC-4.0 (**non-commercial use only**) by their publisher, unlike Small's Apache-2.0 — fine for this add-on's typical personal home-security use, but confirm that licensing fits your own situation before choosing either. |
| `ai_face_recognition_enabled` | `false` | Local-only face recognition (facenet-pytorch by default; an experimental OpenCV backend is selectable, see `ai_face_recognition_backend`) to suppress alerts for enrolled household members — see below. Kept as its own toggle since it's privacy-sensitive rather than just heavier compute. |
| `ai_face_recognition_ignore_unclear_faces` | `false` | Whether a face too poor to identify still counts as a possible stranger. Off keeps the suspicious-flag bypass exactly as strict as it has always been: every face that matches nobody blocks it, so one blurred frame of a household member can stop a whole clip being marked recognized. On, such a face is set aside instead — only when it is a poor look or a clear likeness of someone recognized in the clip, and a different recognized person nearby can account for each one. See **Unclear faces** under the Biometrics tab below for exactly when, what it measured, and what it costs, and the **Recognition results** panel for how many of your own clips it would change. It needs enough pixels on a face, so raise `ai_face_recognition_resolution` to `high` or `very_high` with it. Face data stays on the device either way, and the hint sent to the AI provider stays nameless. It can also be changed in the Biometrics tab's [Detection settings](#detection-settings) window, which then wins over this option. |
| `ai_face_recognition_backend` | `facenet` | Which models find and compare faces. `facenet` (the default) is facenet-pytorch's MTCNN + InceptionResnetV1, what every enrollment so far was made with and the only backend whose thresholds were measured. `opencv` is an **experimental, opt-in** alternative: YuNet (detection) and SFace (recognition), both run by `opencv-python-headless`, which is actively maintained and needs no PyTorch. The two cannot be compared with each other, so after switching everyone must be enrolled again — see **Switching the face-recognition backend** under the Biometrics tab below before changing it. |
| `ai_face_recognition_resolution` | `standard` | How much detail faces are matched with — face recognition's equivalent of the other stages' model size, since it has one recognition network and what there is to trade is pixels per face. `standard` uses the 640px-wide frames analysis already extracts; `high` (960px) and `very_high` (1280px) look again at the same moments in more detail. Measured on a face about 60px wide in a 1080p frame (someone a few metres from the camera), standard recognized it 11 times in 30, high 27 and very high 30, with no wrong-person match at any setting, at roughly 1.2× and 1.7× the face stage's CPU time. The Biometrics tab's clip scans use the same resolution, and a face matches best against photos enrolled at the same one — after changing it, scan a clip of each person again (the tab points out which photos were captured at the old one). Photos you upload are shrunk to at most 1280px on the long side before faces are looked for; a JPEG, including the multi-picture HDR photos newer phones take, is decoded at a reduced size straight away (a 108-megapixel phone photo needs about a tenth of the memory), and any other format over 50 million pixels is refused rather than risk running a small device out of memory. |
| `ai_pose_estimation_enabled` | `false` | Body-keypoint (pose) estimation for whoever is nearest the protected vehicle, on the one frame the depth and contact stages already examine. Adds three facts a bounding box cannot give: an arm extended toward the vehicle (trying a handle, reaching through a window), an arm raised above shoulder height, and a crouched or bent-over posture. Its own small model, downloaded on first use. |
| `ai_pose_model` | `yolo26n-pose.pt` | Which Ultralytics pose checkpoint the stage above runs. YOLO26-pose is the current generation, matching the object detector's own default; `yolo11n/s/m/l/x-pose.pt` are deprecated in the same way: the YOLO26-pose model of the same size is loaded instead, with the same fallback to an already downloaded YOLO11 file. "n" (nano) is fastest/lightest and the recommended starting point on CPU-only hardware; larger sizes are more accurate and much slower. All output the same 17 COCO keypoints. |
| `ai_audio_analysis_enabled` | `false` | Sound-event classification of the clip's own audio track (an Audio Spectrogram Transformer fine-tuned on Google's AudioSet, via transformers). Adds an **AUDIO** hint naming what it heard — breaking glass, a raised voice, a car alarm, a door, footsteps, a power tool, a dog — as weak supporting evidence the model has to reconcile with the frames, never as a verdict of its own. It **classifies sound and never transcribes speech**: no words are read, nothing is sent anywhere, and the model runs on the same machine as the add-on (see *Audio analysis and privacy* below). A general "animal" label is never reported by itself, because the classifier can rate it above its floor on a clip with no animal in it; a specific animal sound such as a dog, a cat or a bark is reported as usual. Clips from a camera with no microphone, or with it switched off, produce no hint at all — the stage detects that in the same pass it uses to read the audio, so it costs nothing on installs that have no audio to analyze. Independent of `ai_enhanced_detection_enabled`: this one reads the clip file, not the sampled frames. |
| `ai_audio_model` | *(blank)* | Optional override for the audio-classification checkpoint the stage above runs. Blank uses the tested default (`MIT/ast-finetuned-audioset-10-10-0.4593`). Any Hugging Face `audio-classification` model works; a checkpoint whose class names don't resemble AudioSet's will mostly be filtered out as irrelevant, so only change this if you know the labels the model emits. |
| `ai_cv_concurrency` | `1` | How many of these heavy stages may run at once. Clips are analyzed one at a time and the stages run one after another within a clip, so this changes nothing for clip analysis itself; it decides whether a stage started from elsewhere — a clip scan on the **Biometrics** tab — may run alongside the clip being analyzed. The default of `1` makes it wait its turn, which stops several large models from being resident and computing simultaneously. Raise it only on hardware with real spare capacity. |

None of these packages are required to install or run the add-on normally; if a
package fails to install in the Docker image (see the Dockerfile) or isn't present
for any other reason, the corresponding option simply reports itself unavailable at
runtime and analysis proceeds exactly as if it were disabled.

**A pet keeps one name.** An animal the tracker follows takes the name it had in
most of its frames, so one frame that calls a dog a cat or a person does not add
one. A person read with 50% confidence or more is never renamed.

**When a model cannot be loaded.** The first clip that needs a stage's model loads
it. If that fails — a download the network blocked, a package that is missing, a CPU
PyTorch cannot run on — the **AI** tab's AI Connection card says which stage could
not load and why, and that it is skipped until fixed. A failure waiting cannot fix
(a missing package, an incompatible CPU) says so and is not retried until the add-on
restarts. Any other failure is retried after one minute, then two, four and so on up
to once an hour however long it keeps failing (a stage that failed every hour for six
weeks used to stop analysing clips altogether), rather than on every clip as before, and
the log carries one warning
per distinct reason instead of a traceback per attempt. Every optional
stage handles it this way — object detection, pose estimation, depth estimation,
contact segmentation, audio analysis and face recognition (the Biometrics tab shows
the face-recognition case too) — and a stage appears on the card only once something
has tried to load it. Those waits are judgement calls, not measurements. The
`/api/ai/status` response lists the stages as `vision_stages`.

**Why this exists:** these stages sit on top of the existing prompt pipeline, not in
place of it — each one produces a bounded, hedged hint appended to the same prompt
the "SCENE BASELINE" and "ZONE MOTION" hints already use, so the model still judges
each clip on what it can actually see, with better evidence to work with.

#### Running object detection on Hugging Face

For hardware that cannot run the detector (a Raspberry Pi 4, a board with little
memory), `ai_vision_backend: huggingface` sends the object-detection stage to
Hugging Face's serverless inference instead. Set `ai_enhanced_detection_enabled`
as usual and add a token (`huggingface_api_key`, or `hf_token`) with the
**Make calls to Inference Providers** permission.

**What moves, and what does not.** Only detection can. Hugging Face's serverless
tier currently serves object-detection models (DETR) but **no depth-estimation
model, no box-prompted (SAM-style) segmentation model and no pose model**, so in
this mode:

- **Object detection runs on Hugging Face.** The scan frames
  (`ai_temporal_scan_frames` of them per clip, 12 by default) are posted to it,
  one request each — fewer frames means fewer requests and less to pay for.
- **Depth estimation and contact segmentation are not run, and are not loaded** —
  they would pull PyTorch and two large models onto the hardware this mode is
  for. Both are reported to the AI as unavailable evidence, exactly as on a device
  that could not run them (see *Running it on a low-powered device* below for what
  that costs).
- **Pose estimation, face recognition and audio analysis stay on this device**,
  under their own switches and with their own requirements. Nothing here sends
  them anywhere.

**Privacy.** The frames are uploaded, to Hugging Face and the provider that serves
the model. They are the same frames a cloud AI provider is sent, but if you chose
a local provider (Ollama, Moondream Local) to keep footage at home, this option
sends it out again. That is why it is off by default, announced in the log at
start-up, and noted on the AI tab. Enrolled photos, face embeddings, names and
audio are **never** sent — the remote detector is given the scan frames and nothing
else, and face recognition does not run remotely in either mode. The frames can
contain faces, though, and the Biometrics tab says so while this mode is on.

**What you give up on the detector itself.** The server returns boxes and no
tracks, so continuity between frames is inferred from how much boxes overlap and
marked as inferred. Anything that needs a *measured* track under-claims: the
tracking hint (lingering versus passing through) is not produced, "N separate
people" is not raised, event confidences are lower, and routine door use cannot
clear a clip (the add-on warns at start-up if it is switched on). The confidence
floor (0.5) is this add-on's own choice — sent to Hugging Face as the task's
`threshold` parameter and applied again to what comes back — and **not** a value
measured on footage like yours; DETR's scores are not on the same scale as YOLO's,
and the security layer's thresholds were tuned on YOLO. Treat results as less proven than
the local detector's until you have compared them on your own clips.

**Cost and failure.** Requests are billed to the Hugging Face account behind the
token (see the pricing note under the Hugging Face provider; free accounts have no
monthly credit). A frame that cannot be examined — rate limited, the model still
loading, a refused token — **fails the clip's detection** rather than reading as
an empty driveway; transient failures are retried, a refused token or an empty
balance is not, and the log says which it was. The clip is still analyzed by the
AI provider with detection reported as unavailable.

#### Audio analysis and privacy

Audio analysis is deliberately narrower than it could be, and the narrowing is
the point. The stage answers *what kind of sound was that* — glass, a shout, an
alarm, a door — and never *what was said*. No speech-to-text model is involved,
no transcript is produced or stored, and the recognized sound labels are the only
thing that ever reaches the prompt. A raised voice outside your door at 3am is
security evidence; a readable transcript of your neighbours' conversation is
surveillance, and this add-on will not produce one.

The classifier runs locally, on the same machine as the add-on, on CPU. Your
clips' audio is never uploaded for classification — not to Hugging Face, and not
to whichever AI provider you configured, which receives the resulting labels as
text and never the sound itself.

Two further limits are worth knowing before you turn this on. Camera audio is
low-quality, heavily compressed and usually outdoors, so the classifier is often
wrong — which is why the hint tells the model in as many words to treat it as
weak evidence that has to agree with the frames before it counts for anything.
And sound carries past what the camera can see, so a clip may be tagged with
something happening entirely out of frame; the hint says that too. Only sounds
plausibly relevant to security are passed on at all, above 15% confidence,
and only the three most confident of those — except that a sound a security
event can come from (glass or smashing, a gunshot, an alarm) is kept ahead of
everyday sounds such as speech or footsteps once it reaches 50%, even when they
score higher. The security layer reads every relevant sound, not just those
three.

**It never delays a verdict.** An audio hint is supporting evidence, so this stage
is explicitly not allowed to be the reason an analysis is late:

- **The model loads in the background.** The first load downloads a few hundred
  megabytes. Rather than making the first clip wait for that, the download runs
  as a background task and the clips analyzed meanwhile are analyzed *without*
  an audio hint — they are not queued behind it. Once the model is resident,
  every subsequent clip gets one. Turning the option on therefore looks like
  "no sound chips for the first clip or two, then sound chips", not "no clips
  analyzed for ten minutes".
- **The stage has a hard time budget** (45 seconds, covering the audio decode,
  waiting for a free compute slot and the classification itself). A healthy
  decode plus inference is a few seconds and never comes near it; if a stalled
  or heavily loaded machine does, the clip is analyzed without the hint and the
  next clip tries again.
- **It runs after the visual stages**, on the same clip, before the one call to
  your AI provider — the hint has to be *in* that prompt to affect the verdict,
  so it is not something that can be batched or deferred and still do its job.
  (Both OpenAI's and Anthropic's batch APIs are asynchronous with turnarounds
  measured in hours; they exist to halve the cost of bulk non-urgent work, not
  to reduce latency, and using one here would make a verdict arrive later, not
  sooner.)

What it heard is shown back to you: the Library clip modal's AI panel gets a
**What was heard** row of chips next to the existing **What was detected** ones,
with the classifier's confidence in each chip's tooltip. That row is also the
quickest way to confirm the stage is actually running.

#### No audio is ever sent to the AI provider

Worth being explicit about, because the visual half of the pipeline works the
other way round. Frames are base64-encoded and uploaded to whichever provider
you configured, and they are what a clip's analysis actually costs — roughly
350-425 tokens *per frame*, times the frames each clip samples.

Audio is not uploaded at all. The classifier runs on this machine and produces
at most three short labels, and only those labels go into the prompt, as one
line of ordinary text. Measured with a real tokenizer, that line is **96
tokens**, and it is absent entirely when the stage is off or nothing was heard
— so on a typical clip audio analysis adds under 3% to what the frames already
cost, and on a quiet clip it adds nothing. When an alarming sound raises a
security event, its evidence adds a further ~170 tokens to the SECURITY
EVIDENCE section, which is rare by design.

It also does not disturb prompt caching. The cacheable part of the prompt is
the static text at the front (see **Prompt caching**); the audio line is
per-clip evidence and sits with the other per-clip hints after it, so enabling
this changes nothing about what is cached.

#### Sounds that raise a security event

Most recognized sounds are only a hint — the AI weighs them against the frames
and that is the end of it. Three are different, and go through the same
structured pipeline as a tracked person (see **Structured Security Analysis**
below): they become real `security_events` rows, they score risk, and they
appear on the Security Events tab.

| Heard | Event | What it does |
|---|---|---|
| Glass breaking or shattering (see below) | `glass_break_heard` | Critical. On its own, enough to pass the default `ai_risk_alert_threshold` and flag the clip — **even if nothing at all was visible**. |
| A gunshot or explosion | `gunshot_heard` | Critical, same as above. |
| A car alarm, house alarm, smoke detector, siren | `alarm_heard` | Contributes real risk, but deliberately not enough to raise an alert on its own — a passing emergency siren matches it. |

**Clinking glass is not breaking glass.** The classifier has a general *Glass*
label, which any glass sound can get, and a *Smash, crash* label for anything
smashing. Neither raises an event alone, so bottles that only clink on their way
into a recycling bin stay a hint. One of them raises `glass_break_heard` when the
same clip also has another breaking sound (*Shatter*, *Breaking*, or the other
of the two) at 15% or more, so a loud clatter heard as two of these still
raises it. *Shatter* raises it alone. The 50% and 15% figures are judgement
calls that have not been measured on real camera audio.

A sound needs **50% confidence** to become one of these, against the 15% it
needs merely to be mentioned to the AI. The gap is the point: a hint is
something the model weighs against the frames, while an event moves a risk
score and can raise an alert by itself.

Everything else the classifier reports — speech, footsteps, a dog, a vehicle, a
door, a power tool — stays a hint and raises nothing. The test each of the
three above passes is that an ordinary household does not produce it on a
normal day; an event that fires daily is noise wearing a security label, and a
power tool means a break-in on one property and a Saturday afternoon on
another. An alarm clock is an everyday sound too, so it stays a hint and raises
no `alarm_heard`. The model files it under its general "Alarm" sound and usually
hears both, so when it is at least 50% sure of the alarm clock, the general
"Alarm" raises nothing either. A car alarm, fire alarm, smoke detector or siren
heard in the same clip still does.

Two properties of these events matter more than the weights:

- **They fire with nothing in frame.** Requiring a tracked subject would have
  made audio useless for the cases it exists for: the dark, the far side of the
  house, and any install that leaves object detection off entirely.
- **Neither a poor picture nor a familiar face can cancel them.** Evidence
  quality rates the imagery and the known-person discount rates who was
  visible; a sound carries from places the camera cannot see, so a window going
  round the back is not explained by a recognized face in the driveway, and is
  not less real for the clip being too dark to see. Breaking glass and gunfire
  are consequently also in the set of events that withholds the
  face-recognition bypass, for exactly that reason. `alarm_heard` is not.

#### When the camera's microphone is off

The Blink app has a per-camera audio recording setting. With it off, a clip
either carries no audio track at all or carries a track with nothing audible on
it, and which of the two depends on the camera. Both are handled, and neither
costs a model inference: a clip with no track is detected by the same ffmpeg
pass that would have read the audio, and a track whose loudest ten-second
window is below −60 dBFS is treated as carrying no sound. (That threshold is
measured, not guessed — a muted microphone produces an inaudible noise floor
around −70 dBFS rather than digital silence, which a stricter threshold sailed
straight past.) The add-on log says so once, naming the Blink setting, so that
"I turned audio analysis on and never see any sounds" has a findable answer.

### Structured Security Analysis

Object detection gives you boxes. On its own that answers "what was in frame",
while every question a security system actually cares about is temporal: how
*long* was someone there, were they getting *closer*, did they leave *after*
touching something. This layer turns the detector's per-frame boxes into tracked
subjects, structured security events, and a 0-100 risk score — then hands the AI
provider that evidence to **verify** rather than asking it to work the geometry
out from a handful of stills.

It costs no extra model inference on top of `ai_enhanced_detection_enabled`; it
is post-processing of detections that were already being computed. With enhanced
detection off, it simply produces nothing.

| Option | Default | What it does |
|---|---|---|
| `ai_security_events_enabled` | `true` | Turns the whole layer on. Produces the security events, the risk score, the evidence-quality score, the **SECURITY EVIDENCE** and **WHICH VEHICLE IS PROTECTED** prompt sections, and the Security Events tab's timeline. |
| `ai_temporal_scan_frames` | `12` | How many evenly-spaced frames object detection runs over. This is the one knob that trades detection cost against how much of a clip's *behaviour* can be seen. It does **not** change how many frames the AI model itself receives (that is still `ai_max_frames` and `ai_max_frames_long_clips`). `0` disables the wider scan — detection then runs only over the frames the model itself sees, which are chosen by motion rather than evenly spaced, so every reported duration becomes unreliable. |
| `ai_risk_alert_threshold` | `75` | Risk score at or above which a clip is flagged suspicious **even when the AI model judged it unremarkable**. The default covers the "critical" band only. An animal confirmed touching a vehicle also flags the clip, whatever it scores. `0` disables both and leaves the model's verdict final. |
| `ai_routine_door_use_enabled` | `false` | Lets a clip the model flagged *while unsure of itself* be cleared when the whole clip is one person's brief trip through a door marked on the Assets tab. Aimed at a front door whose owner unlocks it with their back to the camera. Learns from your *Not a threat* verdicts on that camera's door visits. **Off by default** — unlike the face bypass it does not know who the person was. Needs `ai_enhanced_detection_enabled`, `ai_security_events_enabled` and `ai_temporal_scan_frames` above `0`. See [Routine door use](#routine-door-use--coming-and-going-through-a-marked-door). |

`ai_risk_alert_threshold` and `ai_routine_door_use_enabled` can also be changed in
the Biometrics tab's [Detection settings](#detection-settings) window, which then
wins over the option.

#### Why the frames it scans are different from the frames the AI sees

The frames sent to the model are chosen by motion — entry, peak, exit — and are
deliberately *not* evenly spaced, which is right for narrating a clip and wrong
for measuring it: "frame index × interval" is simply not the clip time for them,
so every duration, speed and trajectory derived from them would be wrong. The
temporal scan therefore takes its own evenly-spaced sample (capped at
`ai_temporal_scan_frames`) and reports the real seconds between those frames.

#### Events it can detect

`subject_present`, `zone_entered`, `asset_approached`, `asset_proximity`,
`loitering`, `retreat`, `asset_reach`, `contact_candidate`,
`impact_candidate`, `retreat_after_contact`, `object_removed`,
`object_added`, `animal_asset_interaction`, `asset_disturbed`,
`door_used`, `multiple_subjects`, `camera_obstruction`.

`asset_reach` requires `ai_pose_estimation_enabled`; everything else works
from object detection alone. The asset events apply to the protected
vehicle and to each asset marked on the Assets tab, except
`impact_candidate` (vehicle only), `asset_disturbed` (marked assets only)
and `door_used` (marked doors only, and only with
`ai_routine_door_use_enabled` on — see
[Routine door use](#routine-door-use--coming-and-going-through-a-marked-door)).

Every rule under-claims on purpose. Sampled frames are seconds apart, boxes are
approximations, and a 2D overlap is not contact — so where the evidence only
supports "possible", the event says possible. Events that would need pose
estimation or action recognition (striking, kicking, climbing) are deliberately
absent rather than guessed at.

`object_removed` and `object_added` are about a backpack, handbag or suitcase
that was seen standing on its own. A bag only ever seen on somebody is treated
as theirs and reports nothing.

#### Running it on a low-powered device

(If the device cannot run the detector at all, `ai_vision_backend: huggingface`
sends detection to Hugging Face — see *Running object detection on Hugging Face*
above, including what it uploads and what it gives up. It does not provide depth
or segmentation either.)

Everything above needs only object detection. The depth-estimation and
contact-segmentation stages are much heavier, and on a Raspberry Pi you may
well end up running without them — either because the models never finish
downloading, or because you turned the whole enhanced pipeline off.

That is a supported configuration, and the important thing to understand is
what changes:

- **A camera cannot see depth.** Anybody who walks in front of or behind a
  parked car overlaps it in the image in every single frame. With the depth
  stage available, a subject it places at a clearly different distance has
  their proximity, approach and zone events suppressed outright — a
  passer-by scores essentially zero. Only a clear difference does that:
  depth read from overlapping boxes is rough evidence, and on real photos
  people genuinely at a vehicle sometimes measured a modest difference, so
  an in-between reading is treated as "can't tell" rather than as proof
  they were elsewhere. Without depth, the geometry alone genuinely cannot
  tell "walked past the car" from "stood at the car".
- So a contact claim resting on nothing but that overlap is reported as
  **noteworthy**, not suspicious, and says so in its own text. It reaches
  the prompt and the Security Events tab either way; what it does not do is carry
  the weight of a confirmed one, raise a possible-impact alert, or be the
  reason a clip reaches the critical band that forces an alert past the
  model's verdict — the score is held at 74 and says why. Something else
  strong enough on its own (a confirmed touch, a sound, a long linger)
  still takes it over.
- With the stages available, the same geometry is **believed**: contact
  becomes suspicious, and impact candidates become possible. That is the
  concrete thing they buy you.

The prompt always tells the AI model which stages produced nothing for a
clip, and the evidence-quality score drops accordingly — so on a
low-powered device the model is weighing the frames themselves rather than
trusting geometry that nothing corroborated. With the whole enhanced
pipeline off, this layer produces nothing at all and analysis runs exactly
as it did before it existed.

#### Risk score, severity, and evidence quality

The score is a weighted sum of the detected events, adjusted for the hour and
for whether a recognized household member was present, and every contribution is
listed back to you in the UI — "protected-zone entry +20, possible contact +32,
recognized household member −32" — so a verdict is auditable rather than being a
number nobody can inspect. It maps onto four bands: **routine** (0-24),
**noteworthy** (25-49), **suspicious** (50-74), **critical** (75+).

Each kind of movement counts once per clip, at its strongest: when two people
walk up together, or someone walks their dog past the car, the second one
entering the zone or approaching the car adds nothing the first did not —
a separate `multiple_subjects` event accounts for there being a group. Every
instance is still listed as evidence.

*Evidence quality* is scored separately and deliberately: a model can be 95%
sure it saw someone try a car door, and the underlying imagery can still be
three dark frames of a figure spanning 6% of the frame height. Weak evidence
damps the risk score, so a pile of confident-sounding events built on almost
nothing cannot manufacture a critical alert on its own.

#### The Security Events tab

A day-grouped timeline of everything the layer observed across every camera, most recent
first. Each row is **one clip**, represented by its most severe event — a
single visit legitimately produces half a dozen events (present, approached,
near, lingered, retreated), and a timeline that repeats one clip six times is
a worse view of the property than no timeline at all.

Filter by camera, by minimum severity, or by period — a filter that matches
nothing says so, and offers to clear itself, rather than claiming nothing has
been analyzed. The camera filter ignores capitals, so a clip recorded while
the camera was spelled "front door" still shows under "Front Door". **Show evidence** expands a row into that clip's full event
list with the risk score and evidence quality behind it.

Every row carries the clip's own thumbnail, so the timeline can be scanned
rather than read — with the second its event was measured at marked on the
picture — and **View clip** opens the player at exactly that second rather
than from the top, as does clicking any timestamp inside the evidence list,
so checking "possible contact at 0:06" does not mean scrubbing for it by
hand.

**Incidents**, beside **Events**, shows the clips the AI flagged as suspicious
[grouped by when they were recorded](#one-alert-per-incident), newest first, each
with a timeline across the cameras. **Play in order** opens the first clip and
plays on through the rest, and Previous and Next stay within the incident. The
camera and severity filters keep whole incidents. The list uses the current
grouping times, whether or not grouping of alerts is switched on, and it includes
clips whose alert was held back. It groups the newest 2,000 flagged clips and
says so when there are more.

Rows sit on a rail under a heading for the day they were recorded ("Today",
"Yesterday", then the date), each carrying a dot and a card edge coloured by
its severity band, so a bad afternoon is visible before a word of it is
read. The summary card at the top of the tab counts the last seven days by
band, each clip once under its most severe event, including the zeroes — a
confirmed "0 critical" being the thing most people open this tab for.

Each row also shows **what the AI model concluded about the same clip**, and
marks the rows where the two disagreed. That marker is the most useful thing
on the tab: a clip the geometry rated highly and the model waved through —
or one the model flagged that the geometry saw nothing in — is exactly the
clip worth thirty seconds of your own attention. Rows flagged by
`ai_risk_alert_threshold` are labelled as such rather than as a
disagreement, since there the evidence has already had the last word.
Likewise a clip the model flagged and a local rule then cleared is labelled
for the rule — *Cleared: household member* for the face bypass, *Cleared:
routine door use* for that option — rather than as the model having seen
nothing unusual: those are the rows to look through when deciding whether to
keep either one on.

Not to be confused with the **Security Feed** tab, which is the grid of
near-live camera snapshots.

#### Which car is yours

The single most damaging way a protected-vehicle feature can fail is by
protecting the wrong vehicle. On a shared driveway or in an apartment car park, a
neighbour returning to their own car sits a few feet from yours and produces
exactly the geometry an intruder would.

Picking "whichever vehicle is nearest the drawn zone" is not enough — two cars
parked side by side are both near it. Identification instead weighs three
independent pieces of evidence, any of which may be missing:

1. **Zone overlap** — how much of the marked region a vehicle actually
   *occupies*, not how close it is to the boundary.
2. **Learned parking position** — where the protected vehicle has sat in this
   camera's view across previous clips, accumulated over time.
3. **Learned appearance** — a coarse colour fingerprint, which separates a
   silver hatchback from the red pickup beside it.

The frames the add-on samples are seconds apart, so the object tracker sometimes
gives one parked car two ids (it loses the car for a few frames and finds it again,
or has not confirmed the car in its first frame). Two vehicles that were never seen
in the same frame and whose outlines line up at the same spot are counted as one
car before this weighing, so a single parked car is not mistaken for two cars it
cannot choose between.

Only *confident* identifications teach the learned signature, because learning
from a guess is how a signature drifts onto the neighbour's car and stays there.
That makes the zone the thing to draw first: with no zone and nothing learned, a
car alone in frame is assumed to be yours but only tentatively — every event
about it carries reduced weight, and nothing is ever learned from it, since
learning waits for a confident identification.
The Vehicles tab shows what each camera has learned and lets you reset it — do
that after buying a new car, rearranging where you park, or if identification has
plainly latched onto the wrong vehicle.

Crucially, the answer may be **"none of these"**. A camera whose owner has driven
to work sees only the neighbour's car; the old nearest-vehicle logic had no way
to say so and would designate that car as protected. When the protected vehicle
is judged absent, proximity and contact rules stand down entirely — someone at a
car parked in the vacated space is not at *your* car.

#### Telling "walked past" from "stood right at it"

In a 2D frame, a person walking along the pavement in front of a parked car
overlaps it exactly like a person leaning on it. Three things separate them:

- **Ground distance, not box distance.** Proximity is measured from where a
  subject's feet are to the vehicle's own ground line, with vertical separation
  weighted for perspective — so foreground traffic stops reading as "inches from
  the vehicle".
- **Overlap depth.** Contact requires the overlap to be substantial relative to
  the subject's own size, not merely present.
- **Depth estimation.** When `ai_enhanced_detection_enabled` is on, the depth
  stage's verdict dominates — including its negative verdict. If it places the
  subject at a clearly different distance from the camera than the vehicle,
  proximity and zone-entry events are suppressed outright. A difference too
  small to call either way counts as no depth evidence at all, not as proof
  they were elsewhere.
- **The far side of the car.** From a camera facing the car's passenger side,
  the driver's door is behind the car, which hides the feet of anyone standing
  there. When depth places such a person at the car's own distance with their
  outline over it, they count as at the car. Feet in plain view in front of
  the car are never overruled that way: depth often calls a passer-by who
  overlaps a car in the image "similar", and a gap the camera can see
  outweighs it.

Depth, contact segmentation and pose each examine **one subject per clip**:
whoever stands nearest the car's ground line, at the moment their outline
overlaps it most. A person within about 3 feet of the car is examined ahead
of any animal. Only a person's contact can lead to a possible impact, and only
a person has a pose to read, so a dog at a stranger's feet must not take the
checks that would confirm the stranger's touch. A dog up
on the car while its owner stands further off is still the one examined.

An animal that only stands within a foot of the car, or settles beside it, is
recorded as **noteworthy**, not suspicious. An animal **confirmed touching**
the car, or a vehicle marked on the Assets tab, is **suspicious**: the clip is
rated at least suspicious and is flagged even if the AI model saw nothing
unusual. The exceptions are a clip in which everyone seen is an approved
household member, which is left to the face recognition bypass, and
`ai_risk_alert_threshold` set to `0`. An outline overlap that no depth or
segmentation stage backed is not a confirmed touch.

A **possible impact** needs a confirmed contact plus something abrupt: a raised
arm, the car's own image region changing, or a sharp speed-up at the car. The
speed-up is measured against the person's own height, so it means the same on
every lens. It has to be a jog or faster, rushing at the car or running from
it. Getting out of a parked car and walking indoors at an ordinary pace is
not one.

#### What pose estimation adds

Standing two feet from a car with your arms at your sides, and standing two
feet from it with an arm through the window, are the same bounding box. Pose
estimation is the only stage here that can tell them apart, and it produces
three narrow, scale-free facts rather than an action label — naming an action
("prying", "kicking") from a single sparse frame is a claim this pipeline
cannot support:

- **An arm extended toward the vehicle**, which combined with close range
  becomes an `asset_reach` event.
- **An arm raised above shoulder height**, which during contact is the one
  posture that separates a strike from a touch. It raises an
  `impact_candidate` without needing the sharp acceleration or the
  changed-vehicle-region evidence the other two routes to that event rely on
  — but, like them, only when the contact underneath it was confirmed by the
  depth or segmentation stage. A raised wrist over a bare 2D overlap is
  somebody walking past their own car with a phone to their ear, and is left
  as an ordinary contact (see "Running it on a low-powered device" above).
- **A crouched or bent-over posture**, recorded as evidence on the events it
  accompanies.

It runs on exactly one frame per clip — the moment the depth and contact
stages already examine — so the cost is one small-model inference, not one
per frame. When the one examined there is an animal, it does not run: the pose
model reads people only.

#### Detection overlays in the clip viewer

The clip modal has a **Boxes** toggle that draws the object detector's own
boxes over the video, timed to where in the clip each was seen. The original
video is never modified; the overlay is drawn on top and can be switched off
again. The boxes follow the picture itself, not the player around it, so they
stay on the right spot at any window size, in theater mode and in fullscreen,
whatever shape the clip is. Off by default, and the per-box data is only fetched when it is
switched on — a minute of footage can hold hundreds of boxes, and every clip
opened should not pay for them.

Boxes only appear for clips analyzed with object detection enabled *after*
6.0.0: placing a box needs the frame size and sampling interval it came
from, which earlier rows did not record.

#### Routine door use — coming and going through a marked door

A front door is the camera that cries wolf. Its owner walks up, unlocks the
door with their back to the lens and goes in; the face is never seen, so the
[face bypass](#biometrics-tab--face-recognition-enrollment-and-the-suspicious-flag-bypass)
has nothing to work with, and an AI model that cannot see what their hands are
doing at the lock hedges with a low-confidence "suspicious". What the owner
means by suspicious is different and describable: someone hanging around,
working at the lock for a long time, trying the handle and leaving.

`ai_routine_door_use_enabled` (**off by default**) tells the add-on the
difference. It does not identify anybody — from behind it cannot — so it is
built to be *harder* to satisfy than the face bypass. **To use it:** mark the
door on the [Assets tab](#assets-tab--marking-the-things-you-want-protected)
(type *Door*), keep Enhanced Detection and the security layer on, and turn the
option on. If it is on and something it needs is off, the add-on log says which
option, rather than leaving it to look as if it did not work.

It needs a camera that can **see the door itself**. A doorbell on the door frame
does not see anyone go through the door: people leave its picture at the edges,
which the rule deliberately does not read as going indoors, so on such a camera
it will almost never apply.

**What counts as a visit.** For each person the add-on looks at how they used
the marked door:

- *In*: they were at the door, and were then **not seen again for the rest of
  the clip** — at least two sampled frames and three seconds — with their last
  sighting clear of the left, right and bottom edges of the picture. (A zone
  drawn over the whole porch would otherwise turn walking off the side of the
  frame into going indoors.)
- *Out*: their first sighting is at the door and they then **moved clear of
  it**, with that first sighting likewise clear of the picture's edges.
- In either direction it must be **one** continuous stay at the door, by a
  **tracked person** seen at least three times, and the depth stage must not
  have placed them somewhere else. Leaving the door and coming back is trying
  a handle, not using a door.
- And it must be **provably brief.** Frames are seconds apart, so the time
  seen at the door is a lower bound: they may have arrived just after one
  frame and left just before the next. A visit counts as brief only when the
  time seen *plus one frame interval at each end* is still under 12 seconds —
  the same limit that makes lingering a flag. This is how the rule copes with
  frames far apart: the wider the spacing, the less it will vouch for. At a
  1 s spacing (a typical 10 s clip) a visit seen over ten frames still
  qualifies; at 4 s only a stay of one or two sightings does; at 6 s (a clip of
  a minute) only a single sighting does. Raise `ai_temporal_scan_frames` if
  your clips are long and you want it to work on them. Time spent at the door *before the clip began* cannot be seen
  at all.

A visit shows up as a `door_used` event (routine severity, worth no points)
in the clip's security evidence and on the Security Events tab, worded as
"consistent with going through it" — a statement about the shape of the
movement, never about who it was or what their hands did.

**What it can do with a visit.** Three things, and the first two only when the
clip is *nothing but* the visit — the same asset throughout, no other person
(tracked or not), no lingering, nothing at or above the suspicious band, and
evidence quality that is not "weak":

1. **The AI is told** what tracking found and no more: one person, at the door
   only briefly and then gone from view there or walking away from it. It is
   told that tracking cannot tell going through the door from trying it and
   walking off between two frames, so it should judge that from what it sees;
   that a turned-away face or a few seconds with a key is not by itself
   suspicious; what *would* still count (the door tried and then left without
   anyone going through it, the lock worked at repeatedly or for a long time,
   forcing or prying, peering in, someone waiting or watching, something
   carried off); and to answer not suspicious rather than a low-confidence
   guess when none of that is visible.
2. **A flag the model raised while unsure of itself is cleared.** Only below a
   confidence of **0.70** (the prompt reserves 0.8 and above for the plainest
   cases) — and only a confidence the model gave itself. Some models, small
   local ones especially, report none; the add-on then fills one in for alerts
   and notifications to show, but that figure says nothing about how sure the
   model was, so a flag from a model that gave no confidence is never cleared
   this way. The clip is recorded as *cleared as routine door use*, with the
   visit on its timeline, and the log line says why; a visit that was found but
   not cleared is logged with the reason, so "why does my front door still
   alert" has an answer.
3. **A flag the risk score forces is never cleared**, and nothing it does can
   raise a flag or hide a sound: breaking glass, a gunshot or an alarm in the
   clip's audio, and every event that is not part of a visit, stand in its way.

**What your own verdicts teach it.** The 0.70 above is for a camera the add-on
knows nothing about. Tell it, clip by clip, that this camera's door visits are
nothing to worry about and it widens to **0.85** — the same as when a household
member's face was matched — for that camera: mark a flagged clip that was only
somebody going through the door as **Not a threat** (the Library's thumbs-down,
or the *Not a threat* button on a phone alert). Once **three** such clips on
the camera have been marked, a flag the model raised at under 0.85 on a clip
that is nothing but a visit is cleared too. Only clips that were *nothing but*
one visit to a door count — a *Not a threat* on a clip that also had someone
loitering teaches nothing about door visits — and it only ever applies to a
clip the rest of this section already allows: it does not touch the hour check,
a stranger's face, a second person, a visit that is not brief, the risk score or
sounds. **One real alarm switches it off for the camera:** if you ever confirm a
flag (thumbs-up) on a door-visit clip, or mark a door-visit clip the AI cleared
as one it should have flagged, that camera goes back to 0.70 until the feedback
is withdrawn from the clip. Nothing needs setting: it follows
`ai_routine_door_use_enabled`. It reads only what the add-on already stores, so
it knows nothing about clips analyzed before the option was on (they have no
visit recorded).

**When it stands down entirely.** Two things are decided *before* the model is
asked, because the visit also reaches the prompt — telling the model a trip
through the door is ordinary beside a stranger's face, or at an hour nobody comes
home, would soften its own verdict on exactly the clip that most needs it left
alone. So in either case no visit is recorded for the clip, the AI is not told
anything about ordinary door use, and nothing is cleared:

- **A face that contradicts it** (see the table below).
- **An hour this camera rarely sees activity in** — the Smart Security Brain's
  anomaly score for the clip is **0.35 or more**: a rarely used hour, one it
  has seen on fewer than three different days, or an uncommon hour with a clip of unusual length (the score
  adds the hour's rarity and the clip's length) — unless a household member was
  positively matched. (A new
  install with under 30 events of history has no such score yet, so the hour is
  not held against it.) This is "coming and going regularly" made literal: the
  camera's own history has to say that a visit at this hour is ordinary.

The log says so when it stands down on a camera that has a door marked.

**What faces add.** If a face was visible it is compared against the enrolled
faces exactly as before, and it is one factor among several rather than the
only one:

| What recognition found | Effect |
|---|---|
| An approved household member matched | Counts as *confirmed*: the model may have been up to **0.85** confident, and the unusual-hour condition is waived (the face bypass has never cared when someone comes home). |
| A face too hard to read — turned away, blurred, cut off, too small to judge — that matched nobody | Nothing either way. This is what someone at a lock with their back half turned produces. |
| A **clear** face that matched nobody, a recognized person who is **not approved**, or a frame that could not be examined | **Always stops it** — no visit is recorded for that clip, the AI is not told it was ordinary use of a door, and nothing is cleared. A clear look at someone who is not a household member is the one thing here that is evidence about *who*, and it points the wrong way. |
| No face at all | Nothing either way: the rule rests on behaviour alone, with the stricter limits above. |

The face bypass itself is unchanged and still comes first: a clip a recognized
household member has cleared is recorded as that, never credited to this rule.

**What it cannot do — read this before turning it on.** A stranger who walks
straight through an unlocked door looks, from behind, exactly like you with a
key. If the model was unsure about that clip, with nobody recognized, at an hour
the camera is used to, and nothing else was going on, this rule will clear it.
That is the trade, and it is why the rule is off by default, why it only ever
lowers a flag the model itself was unsure of, and why it stops at a clear
stranger's face. Frames far apart also cannot tell going through the door from
trying it and walking out of view between two of them — the *tried the handle
and left* case — since either way the person was last seen at the door; the AI
is told so and asked to judge it from what it sees, and the rule still clears a
flag only if the model stayed unsure. The closer together the frames (short
clips, or a higher `ai_temporal_scan_frames`), the less room there is for it.
Two people tailgating through the door in quick succession can
also be tracked as one if the frames are far apart. The numbers above (12 s,
0.70, 0.35) are judgement calls, not measurements from real front-door clips:
watch the Security Events tab for a while after turning it on, and turn it off
again if a clip is ever cleared that should not have been.

#### The risk override, and what it can't do

`ai_risk_alert_threshold` is **one-directional**: a high deterministic score can
raise a verdict the model missed, but nothing here can lower one the model made.
That asymmetry matches the tier-2 escalation path's, for the same reason — a
small local vision model overlooking someone at a car window is an observed
failure, not a hypothetical one, and a missed intrusion costs far more than an
extra notification. When the override fires, the clip's summary leads with the
event that raised it, so a flagged clip never appears next to a description
saying nothing happened.

It also fires, whatever the score, for an animal confirmed touching a vehicle,
unless everyone seen is an approved household member.

#### Biometrics Tab — face-recognition enrollment and the suspicious-flag bypass

Once `ai_face_recognition_enabled` is on, enroll household members from the
**Biometrics** nav tab (moved out of the AI tab in 5.0.0). Face recognition
runs as part of AI clip analysis, so an AI provider has to be configured too;
the tab says so if either is missing.

**When the recognition models cannot load.** The first time a clip (or a scan
on this tab) needs face recognition, the add-on loads its two models. If that
fails — the package is not installed, the CPU cannot run PyTorch, or the
download was blocked — the tab shows a red notice with the reason in one line,
and says that until it is fixed no face is examined, so no clip is recognized
as a household member and none has its suspicious flag cleared (clips are still
analyzed as usual). A failure that waiting cannot fix says so. One that might
be a network blip is retried by the add-on after one minute, then two, four and
so on up to once an hour, instead of on every clip as before, and the log now
carries one warning per distinct reason rather than a traceback per frame. A
scan on this tab always tries again at once. The waits are judgement calls, not
measurements. Enrolling is pick-from-what-was-found:

- **From clips (recommended)** — choose a camera (or all of them) and a time
  range, then click a clip, or **Find faces in N clips** to scan every clip
  shown. Each clip is sampled every half second or so, and only the faces
  found come back — as close-up crops, grouped by who they look like, with
  near-identical shots of the same moment collapsed into one. Faces from the
  cameras themselves recognize best, because they look the way that person
  will look the next time a camera sees them. A face that is too small or
  blurred to be a useful reference is rated **Low quality** and hidden until
  you ask for it; one that clip analysis would already recognize is labelled
  **Already recognized as …** with a one-click **Add to …**.
- **From a photo** — upload one or more photos. Every face in a photo is
  offered separately, so a group photo works; phone photos are straightened
  and shrunk in the browser before upload.

Pick the faces that are the person, type their name (existing people are
suggested), and enroll. Adding photos to someone already enrolled keeps
their current approval. A person's **Add photos** button keeps the finder
on them until you click **Done**, so faces from one camera, then another,
then an uploaded photo all go to the same person — and their card shows
which cameras their photos came from. Add a few from **each** camera they
are seen on: recognition compares a face against every photo and keeps the
closest, and a photo from the same camera — same angle, same light — is
usually the closest. Measured over 40 people, a single face was recognized
56% of the time with one photo enrolled and 75% with three, and photos from
a second camera helped that camera more than extra ones from the first;
more photos never caused a wrong match. If a picked face is already recognized as someone
*else*, the tab warns you before you file it under another name, since that
is how recognition learns to confuse two people. Near-duplicate copies of
the same event — a clip and its backup to the Sync Module's USB drive — are
listed once. A "Report a missed face match" on a clip's AI panel shows up on
the Face-bypass activity card with **Find faces in this clip**, the fastest
way to fix a person who isn't being recognized.

Each person's **Photos** list shows every enrolled photo and flags any worth
a second look: one that doesn't resemble the person's other photos (often
someone else filed under their name), one that also looks like a different
enrolled person, or one captured at a different **Face Recognition
Resolution** than recognition now uses. Remove individual photos there.
People enrolled before 6.0.7 were enrolled from smaller frames than
recognition matches against; adding a few photos from a clip recognizes them
much more reliably.

Each enrolled face is kept as a numeric face embedding plus a small close-up
crop (so you can see whose photo it is), only in this add-on's own database
— **never uploaded anywhere**, regardless of which `ai_provider` is
configured. Even
the advisory hint sent to the AI model (any provider, including cloud ones)
is strictly name-free — it only ever says how many locally-enrolled members
matched, never who. A recognized person's actual name is only ever used
afterward, entirely locally, to personalize your own notification text
(e.g. "Brian walked up the driveway" instead of "A person walked up the
driveway").

**Approved for bypass.** Each enrolled person has an "approved" toggle
(on by default). When every face detected in a clip belongs to an approved
enrollment — and only then — the clip's suspicious flag is automatically
cleared, on top of whatever the AI model itself concluded. This is
deliberately all-or-nothing: a single stranger, or someone recognized but
not (or no longer) approved, standing next to an approved family member
still gets the clip flagged normally (the one optional exception is **Unclear faces**, below). With object detection on
(`ai_enhanced_detection_enabled`), that
includes a stranger whose face never shows (back to the camera, hood up).
The clip's sampled frames are split into stretches, each starting when
somebody is in view and ending at a frame with nobody, and every stretch
needs as many approved people recognized in it as are confidently seen
together in one of its frames. So a resident's face at the start of a clip
does not clear somebody who turns up alone later, and if object detection
failed for the clip, it is not cleared at all. Somebody who takes a
resident's place between two sampled frames, with no empty frame between
them, is still not told apart, and one who is too far away or dark to detect
still isn't counted. With `ai_temporal_scan_frames` at `0` only the frames
sent to the AI are checked. This check can be turned off in
[Detection settings](#detection-settings). Turn a person's approval off (without
deleting them) to keep recognizing/labeling someone — e.g. a regular visitor
— without granting them bypass trust. Enrolled photos and the approved flag
can be managed per person (rename, approve/un-approve, or remove every photo
for that person at once) from the Biometrics tab.
A person counts as approved only when every photo enrolled under their name is,
which is how the Biometrics tab shows them. (If a restored backup brought back an
approved photo of someone whose approval you had switched off, they stay unapproved
until you switch them on again.)

<a id="detection-settings"></a>**Detection settings.** The button in the
top corner of the Biometrics tab opens a window that sets how clips are cleared
and when alerts are sent. **Save** applies it to clips analyzed from then on,
without a restart; clips already analyzed keep their verdict.

| Setting | Default | What it does |
|---|---|---|
| Clear a clip when an approved face is recognized | on | Off: no flag is cleared by a face, the security score is not lowered for a known person and the AI is not told one is there. The Library badge and names still work. |
| Check who is there at each moment | on | Every stretch of the clip needs its own recognized people (see **Approved for bypass** above). Off: the earlier rule, which only compares the most people seen in any one frame with the number of approved people recognized anywhere in the clip, and clears on faces alone if detection failed. |
| An approved face must be seen in at least | 1 frame | Up to 5 sampled frames. A higher number stops one lucky match from clearing a clip, and also keeps a brief, genuine visit flagged. |
| Ignore unclear faces | the add-on option (off) | See **Unclear faces** below. |
| Clear a brief, uncertain trip through a marked door | the add-on option (off) | See [Routine door use](#routine-door-use--coming-and-going-through-a-marked-door). The window says what else it needs when something is missing. |
| Name recognized people in summaries | on | Off: notifications say "A person". |
| Send an alert when the AI is at least this sure | the add-on option (50%) | `ai_min_confidence`. Your Correct / Incorrect answers still adjust it for each camera. |
| Flag a clip anyway at this security score | the add-on option (75) | `ai_risk_alert_threshold`. An animal confirmed touching a vehicle is flagged too. 0 turns both off. |

The four settings that also have an add-on option follow that option until you
change them here. A changed one says so, with a button that goes back to the
configuration. **Use defaults** goes back for all of them. The settings are kept
in the add-on's data and are part of a backup. If that file is ever damaged,
clearing is switched off until you turn it back on in the window and save, and
the log says so.

Turning on **Check who is there at each moment** (the default, also for
existing installs) can leave more of your own household's clips flagged than
before: a person seen while their face is turned away in every frame of a
stretch is now counted, where one good view anywhere in the clip used to be
enough. How often has not been measured on real camera footage.

**Unclear faces** (`ai_face_recognition_ignore_unclear_faces`, off by
default). The bypass counts every face that matches nobody as a possible
stranger. That is right for a clear look at someone unknown and wrong for a
poor look at someone who lives there: a frame of a household member blurred by
motion, cut off by the edge of the picture, turned away or half hidden by a
hand matches nobody either. On a camera that films people close up, a clip of
two residents nearly always contains one, so the Library's **Recognized**
badge and filter stay almost empty and the bypass almost never applies. With
the option on, such a face is set aside instead of counted — but only when
**both** of these hold:

- **It is not a clear look at an unfamiliar face.** It is at least 50px wide,
  and it is either a poor look — rated below *Good* on the Biometrics tab
  (blurred, small or turned away), or cut off by the edge of the frame — or it
  clearly resembles someone recognized in the same clip (a similarity of at
  least 0.55 to their photos, still well short of the 0.75 a match needs). A
  sharp, whole face that resembles no one recognized is exactly what a
  stranger looks like, and always counts.
- **It can be put down to someone recognized.** Each such face needs a
  different recognized person who was matched in that frame or the one before
  or after it, and who is not already in that frame. A poor look could be any
  of them; a sharp, whole face only someone it clearly resembles, so two of
  those that both resemble only the same person are not both that person. A
  stranger beside a resident has nobody left to be; one who walks in once the
  residents have gone has nobody nearby; and one who takes a resident's place
  beside the other passes only for as long as the resident they replaced was
  seen a frame earlier.

Everything else is unchanged. A frame face detection could not examine, a
recognized person who is not approved, more people seen at once by object
detection than people recognized, and the events that always withhold the
bypass (a possible impact, breaking glass, a gunshot) withhold it exactly as
before. The Library badge, the summary's names and the known-person risk
discount follow the same decision, so they agree with the bypass.

*What it measured.* On 432 clips rendered from real faces and put through
H.264 and this add-on's own face detection and recognition — two residents,
one resident, and seven ways for a stranger to appear (beside both residents
or just one, in one resident's place, after they have gone, or far behind
them, with a clear or a poor look at the face) — how many residents-only
clips cleared the bypass depended on how many pixels the faces had, which is
what `ai_face_recognition_resolution` sets:

| Faces matched at | Option off | Option on | Clips with a stranger cleared |
|---|---|---|---|
| `standard` (640px, the default) | 9% | 16% | 0 of 336 |
| `high` (960px) | 9% | 49% | 0 of 336 |
| `very_high` (1280px) | 7% | 62% | 0 of 336 |

(For residents enrolled from the same camera as the clips: 12% to 23% at
`standard`, 12% to 62% at `high` and 10% to 79% at `very_high`.) The gap is the
50px the rule needs to judge a face: at 640px most faces in those clips are
narrower than that, and a narrower face is never set aside. So if you turn the
option on, raise the resolution as well, and let the **Recognition results**
panel show what it would change on your own clips. Those are synthetic daytime
clips, not your camera, and a stranger who deliberately keeps their face
hidden is the case the option is weakest against: right after a resident has
left the picture they can pass for that resident for a moment. That is why it
ships off. If you turn it on, watch the Face-bypass activity card on the
Biometrics tab for a while, and turn it off again if the bypass ever clears a
clip it should not have. The log line for a cleared flag says how many
unclear faces it set aside, and the **Recognition results** panel below shows
how many clips it has helped -- and, before you turn it on, how many it would.

*Privacy.* Nothing about this changes what stays on the device. Photos,
embeddings and names are never sent to any AI provider, and the hint the AI
does receive stays nameless and countless: for a clip where faces were set
aside it says only that a face "was too unclear to identify" and not to assume
everyone present is a known resident.

*Backups.* The one way face data can leave the device is a backup you make
yourself on the **Backup & Restore** tab, which carries enrolled faces unless you
switch **Include enrolled faces** off. The Biometrics tab's privacy banner says so.

**Reporting recognition accuracy.** A clip's AI panel has a face-recognition
feedback button, separate from the regular correct/incorrect suspicious-flag
feedback: "Wrong match" on a clip where the bypass fired (it recognized the
wrong person, or shouldn't have applied), or "Report a missed face match" on
a clip where an enrolled person was actually present but wasn't recognized.
This is a review trail, not an automatic tuning knob — reports show up on
the Biometrics tab's Face-bypass activity card for you to act on (e.g.
re-enrolling someone with clearer reference photos) rather than silently
loosening matching on their own, since an over-loose match is exactly the
false-bypass risk this feature is designed to avoid.

**Recognition results.** Below the Face-bypass activity card, a panel shows what
face recognition made of the last 30 days of analyzed clips, so you can see why
a clip did not count as recognized without reading logs:

- **The figures.** How many clips had a face in them, how many of those counted
  as recognized (the same "Recognized" the Library shows), and how many faces
  matched a household member against how many matched nobody -- split into
  clear faces and unclear ones (blurred, cut off by the edge of the frame,
  small or turned away). A face is counted once for every sampled frame it
  appears in, so these are detections, not people.
- **Why the rest did not count,** as a short list of only the reasons that
  actually happened, each with what to do about it: a clear face matched nobody
  (a visitor, or someone to enroll); faces too small to identify (under the 50px
  recognition needs to judge one, which at the default `standard` resolution is
  most faces: raise `ai_face_recognition_resolution`); only unclear faces matched
  nobody; unclear faces with no recognized person to put them down to; someone
  enrolled who is not approved; somebody seen who no recognized face accounts
  for at that moment (needs object detection); a clip that could not be fully
  checked, because a frame or object detection failed.
- **What Ignore Unclear Faces would change.** With the setting off, the panel
  says how many clips it would count as recognized; with it on, how many it
  has. That is the quickest way to tell whether it is worth turning on for your
  cameras. It counts only clips the setting really would turn: one with more
  people in view than were recognized would still not count, so it is listed
  under that reason instead.

It keeps counts and reasons only -- never who -- and only for clips analyzed
from 6.1.1 on: earlier ones are left out rather than counted as "no faces". It
is hidden while face recognition is off and nothing has been recorded.

---

##### Switching the face-recognition backend

`ai_face_recognition_backend` chooses the models behind everything on this tab.
`facenet` (the default) is facenet-pytorch, which has not had a release since
April 2024 and is installed here with `--no-deps` because its pinned Pillow does
not build on Python 3.13. `opencv` runs OpenCV's own face classes instead
(`FaceDetectorYN`, the YuNet model, to find faces and `FaceRecognizerSF`, the
SFace model, to turn each into 128 numbers). Both come with
`opencv-python-headless`, which this add-on already ships and updates, and
neither needs PyTorch. Nothing leaves the device either way: the two small
model files (about 0.2 MB and 37 MB) are downloaded once from OpenCV's model
zoo, at a pinned commit, into `/data/model_cache/opencv_faces/` (put them there
by hand to run without internet access), and photos, faces and names stay local
exactly as the banner above says.

What to know before switching:

- **Everyone has to be enrolled again.** The two backends describe a face with
  different numbers, which cannot be compared. Each enrolled photo remembers
  which backend made it (`face_enrollments.model`). After switching, photos
  from the other backend stay on the tab, marked as not in use and counted in a
  notice, but nobody is recognized until they are enrolled with the new one —
  **Find faces** works as usual. Switching back makes the old photos work again.
  Nothing is deleted or converted for you.
- **It is experimental because its thresholds are not measured.** FaceNet's
  match bar (0.75), what counts as a likeness (0.55) and the picker's and
  review's bars were measured on real faces shrunk to camera size and put
  through H.264. For SFace the figures that are used (a match at 0.50, grouping
  at 0.50, a photo flagged as not the person at 0.40) are this add-on's own
  conservative choices, above OpenCV's published decision threshold for SFace of
  0.363, and have **not** been measured on camera footage. Treat its results as
  unproven until you have checked them against your own clips with the
  Recognition results panel.
- **So it is held to the strictest rules.** The suspicious-flag bypass is as
  strict as ever: a face that matches nobody blocks it. With the OpenCV backend
  `ai_face_recognition_ignore_unclear_faces` has **no effect**, because its
  rules for setting an unclear face aside were measured on FaceNet only. A
  face is never set aside by a number nobody measured.
- **Only faces are affected.** Object detection, tracking, depth, pose and audio
  are separate stages and unchanged, as are the AI provider and the prompt (which
  still never contains a name).

## AI Alerts (Extended Notifications)

When AI analysis flags a clip as suspicious — or a camera's battery goes low,
see [Low-Battery Alerts](#low-battery-alerts) below — it can notify you
through four independent channels. The **Automations** tab has a
**Notification Channels** panel with a one-off test button for each channel
(email, Discord, mobile app push, HA persistent notification) so you can
verify credentials are correct before actually enabling a channel for real
alerts.

### What a suspicious-activity alert carries

Besides the camera, confidence, risk and summary, an alert says when the clip
was **recorded**, in your Home Assistant time zone (for example
`Recorded: Thu 24 Sep 2026, 21:03:04 CDT`), rather than when it happened to be
analyzed. Each channel then adds what it can:

| Channel | Picture | Open the clip | Not a threat |
|---------|---------|---------------|--------------|
| Companion app push (`mobile_app_*` target) | Yes | Tap the notification | Button, with a [Mute this camera 1 h](#quiet-hours-homeaway-and-mutes) button beside it |
| Email | Inline, with an **Open clip** link | Link | — |
| Discord | Embed image; the title links to the clip | Link | — |
| HA persistent notification | — (text only) | — | — |

- **The picture** is the clip's key moment, not its first frame: the frame
  where object detection saw the most prominent person (then vehicle, then
  anything else), or, without detection, the frame with the most motion.
  Turn it off with `alert_include_image` below to keep camera images out of
  Discord, your email provider and the push service; links and the button
  stay.
- **Opening the clip** goes through Home Assistant, so it works away from
  home wherever Home Assistant does, and never through port 8099. On Home
  Assistant 2026.2 and later it opens that exact clip in the Blink Clips
  panel; on older versions it opens the panel. Email and Discord links use
  the external URL (or, failing that, the internal URL) set under
  *Settings → System → Network*; with neither set they have no link.
- **Not a threat** records exactly what the Library's thumbs-down does on a
  flagged clip, so the camera's feedback learning hears about the false
  alarms you dismiss from your lock screen. A locked phone asks to be
  unlocked first. The tap comes back to the add-on through Home Assistant,
  and each button is signed for its own clip, so nothing else can mark a clip
  this way.

The picture reaches the companion app through Home Assistant's media folder
(`/media/blink_clip_downloader/alerts`, served to the app as
`/media/local/...` with its own sign-in). Pictures are kept for a week, then
deleted. A `mobile_app_target` that is not a companion app (a notify group,
say) keeps getting plain text, and if Home Assistant ever refuses the richer
push, the plain one is sent instead.

### Quiet hours, home/away and mutes

The **Settings** tab holds rules for when a suspicious-activity alert is sent.
Every rule is off until you turn it on, and saving takes effect at once, with no
restart. There is one rule for all cameras, and any camera can have a rule of its
own, which replaces the general one for that camera.

| Rule | What it does |
|------|--------------|
| **Quiet hours** | Holds alerts between two times, which may run past midnight. The times are read on the add-on's own clock, which the tab shows. |
| **Only when nobody is home** | Holds alerts while one of your Home Assistant people is at home. Choose which people count, or leave the list empty to count everyone. |
| **Minimum severity** | Holds alerts below *Noteworthy*, *Suspicious* or *Critical*, as rated by [security analysis](#structured-security-analysis). A clip with no risk score is not held by this rule. |
| **Critical alerts always get through** | On by default. A critical alert is sent whatever quiet hours, home/away, the minimum severity or a mute say. |

**Mute** silences one camera, or all of them, for 30 minutes to 24 hours, and
ends by itself. While anything is muted the sidebar shows **Alerts muted** on
every tab. A companion app alert also has a **Mute this camera 1 h** button,
which works for a day after the alert and asks a locked phone to be unlocked.

The rules err towards sending:

- If the add-on cannot tell whether anyone is home (no people, Home Assistant
  not answering, or a person whose state is unknown) the alert is sent.
- If the saved rules cannot be read, every alert is sent and the tab says so.
- The decision is made once, when the alert is raised, by the time it is raised.
  An alert that is already being [retried](#when-an-alert-cannot-be-sent) is not
  held back by a rule changed afterwards.

**Critical** needs `ai_enhanced_detection_enabled` and
`ai_security_events_enabled`. Without them no clip is rated critical, so quiet
hours, home/away and mutes hold every alert; the tab warns you when that is so.

A held alert is only not *sent*, on any of the four channels, the Home Assistant
persistent notification included. The clip is still analyzed and listed, and the
[Home Assistant events and entities](#home-assistant-entities) still update, so
your own automations are not affected by these rules. The tab lists the last 50
alerts it held, with why, and opens each clip. Battery, camera health and
"something is wrong with the add-on" notices are never held.

Who is home is read from Home Assistant when an alert is decided, stays on your
system and is sent to no AI provider. The rules are included in
[backups](#backup--restore); running mutes and the held list are not.

### One alert per incident

Blink cuts long activity into short clips, often on several cameras, so one
visit would otherwise alert once for every clip. Clips flagged as suspicious and
recorded close together, on any camera, are grouped into one **incident**:

- The first clip alerts as usual, at once.
- A later clip updates that notification without a sound. It keeps showing the
  most severe clip and adds a line such as `Incident: 3 clips from Front, Back
  and Side, 21:03 to 21:06.`
- A clip [rated](#structured-security-analysis) more severe than anything in the
  incident so far alerts again, with a sound.
- A clip with no rating could be anything, so email, Discord and notify groups,
  whose messages cannot be updated, are sent every one of those. Without security
  analysis no clip is rated.

A clip joins when it was recorded within 3 minutes of the incident, and an
incident runs for 30 minutes at most, so long activity alerts again after that.
The **Settings** tab changes both numbers, and turns grouping off if you want an
alert for every clip. Changes apply from the next alert.

This changes what you are sent, nothing else: every clip is still analyzed,
judged and listed on its own. Grouping goes only by when clips were recorded. It
does not mean the same person or car is in them, so two separate things
happening within a few minutes are one incident too, and the second changes only
what the table below says unless it is rated more severe.

| Channel | Later clips of an incident |
|---------|----------------------------|
| Companion app push (`mobile_app_*` target) | The notification is replaced, asking the phone not to sound. How quiet that is also depends on the phone's notification settings. |
| HA persistent notification | The notification is replaced |
| Email, Discord | Every clip without a rating. Otherwise nothing more, unless the incident becomes more severe |
| Another mobile target (a notify group, say) | The same as email and Discord |

- A channel that has not yet had an alert with a sound, for example because one
  was refused, gets one.
- **Not a threat** on the phone marks the clip the notification is showing, not
  the whole incident. After any clip of an incident is marked that way, here or
  in the Library, the next clip starts a new incident and alerts in full.
- A clip held back by [quiet hours, home/away or a
  mute](#quiet-hours-homeaway-and-mutes) takes no part in the alert.
- Grouping needs `enable_library_db` (on by default). Without it every clip
  alerts.

[Security Events](#the-security-events-tab) lists incidents, with their clips.

### When an alert cannot be sent

A suspicious-activity alert is saved, once for each enabled channel, before it
is sent. If a send fails because of a passing problem (the network is down, the
server times out or is busy, Home Assistant is restarting), that channel tries
again after 30 seconds, 2 minutes and then every 10 minutes. An alert still
undelivered after about 2 hours is dropped, with a line in the log. An alert
that was delayed says so and says when the clip was recorded. One channel that
is failing does not hold up the others, and alerts still waiting are sent
after a restart. In the rare case where the connection drops just as a message
is accepted, it can arrive twice.

A problem that trying again cannot fix is not retried: a webhook that no longer
exists, a refused mail login, a rejected Home Assistant token or a channel that
is switched on with a setting missing. Each channel's last problem, and how
many alerts are waiting, are shown under **Automations → Notification
Channels**. When a channel fails for good, or three times in a row, one Home
Assistant notification says so.

This needs `enable_library_db` (on by default); without it each alert gets one
attempt. Low-battery alerts are sent once.

| Option | Default | Description |
|--------|---------|-------------|
| `alert_include_image` | `true` | Attach the clip's key frame to companion app, email and Discord alerts |

### HA Mobile App Push

| Option | Default | Description |
|--------|---------|-------------|
| `mobile_app_enabled` | `false` | Enable push notifications to the HA mobile app |
| `mobile_app_target` | `""` | HA mobile app entity to send alerts to (e.g. `mobile_app_my_phone`) |

### Email (SMTP)

| Option | Default | Description |
|--------|---------|-------------|
| `smtp_enabled` | `false` | Enable email alerts for suspicious clips |
| `smtp_host` | `""` | SMTP server hostname or IP |
| `smtp_port` | `587` | SMTP server port (usually 587 for STARTTLS, 465 for SSL) |
| `smtp_user` | `""` | SMTP login username |
| `smtp_password` | `""` | SMTP login password |
| `smtp_recipients` | `[]` | List of email addresses to send alerts to |
| `smtp_sender` | `""` | From address used in outgoing alert emails |

Once `smtp_host` and `smtp_recipients` are set, the **AI tab** shows a **✉️ Send Test
Email** button (in the Email Alerts card) that sends a one-off test message using those
settings — even while `smtp_enabled` is still `false` — so you can confirm your SMTP
credentials work before turning real alerts on.

### Discord

| Option | Default | Description |
|--------|---------|-------------|
| `discord_enabled` | `false` | Enable Discord alerts for suspicious clips |
| `discord_webhook_url` | `""` | Discord webhook URL to post suspicious-clip alerts to |

### Home Assistant Persistent Notification

| Option | Default | Description |
|--------|---------|-------------|
| `notify_ha_suspicious` | `false` | Create a Home Assistant persistent notification for suspicious clips |

Independent of `notify_ha` (see [HA Notifications](#ha-notifications) above),
which covers every new clip download plus the daily digest
— enable this instead if you only want an in-HA alert for suspicious clips
specifically, without the per-download noise `notify_ha` also produces. Like
`notify_ha`, this shows in HA's own notification panel, not as a phone push
— enable `mobile_app_enabled` above (in [HA Mobile App
Push](#ha-mobile-app-push)) for an actual push notification to your phone.
It stays text only: no picture, link or button.

### Low-Battery Alerts

| Option | Default | Description |
|--------|---------|-------------|
| `battery_alerts_enabled` | `false` | Alert when a camera's battery goes low, via the channels above |

Reuses the exact same four channels configured above (mobile push, email,
Discord, HA persistent notification) — there's nothing separate to set up.
An alert fires once, the moment a camera's battery transitions from normal
to low; it does not repeat while the battery stays low, and there's no
alert for the battery recovering (that's still visible in the Status tab's
battery history, see [Web Library UI](#web-library-ui) below). Enabling this
for the first time never alerts retroactively for a camera that's already
low when you turn it on — only a genuine transition observed after that
counts.

### Camera Health Alerts

| Option | Default | Description |
|--------|---------|-------------|
| `camera_health_alerts_enabled` | `false` | Alert when a camera or Sync Module goes offline, or a camera has weak Wi-Fi |
| `camera_health_alert_minutes` | `15` | How long the problem has to last first (5 to 1440) |

A camera that stops recording is easy to miss. Each poll cycle the add-on reads
what Blink last reported about every Sync Module and camera:

- **Offline:** Blink says the device is offline.
- **Weak Wi-Fi:** a camera's signal is -75 dBm or worse, or 1 bar or less of 5.
  It counts as good again at -70 dBm, or 2 bars.

A problem has to last `camera_health_alert_minutes` before anything is said, so a
brief Wi-Fi drop does not nag. A device then gets one alert: a Home Assistant
persistent notification of its own, plus the mobile push, email and Discord
channels above. Once it has been well for as long, the notification is dismissed
and the other channels are told it recovered. A camera that stays offline is not
announced again, including after a restart.

The **Camera Health** card on the Status tab and `sensor.blink_camera_health`
work whether or not alerts are on. The sensor's state is the number of confirmed
problems, with the device names in `offline`, `weak_wifi` and
`sync_modules_offline`. With `camera_filter` set, only those cameras are watched.

Good to know:

- Blink does not report every reading for every model. A missing one shows as
  **Not reported** and never raises an alert. So does a Mini or doorbell that
  Blink lists as offline with no firmware version, which is how some newer models
  appear while working.
- While a Sync Module is offline, the cameras that connect through it are not
  alerted one by one. The module's alert names them. A Mini or doorbell connects
  to your Wi-Fi by itself and is judged on its own.
- A check only happens when the add-on could refresh from Blink, so during a
  Blink outage or while signed out nothing new is raised.
- The Wi-Fi limits are a judgement call, not a measurement. They have not been
  tested against every camera model.

---

## Web Library UI

The built-in web interface lets you browse, search, play, star, tag, and delete clips
from any browser without leaving Home Assistant.

Clips that tie on the chosen sort keep one fixed order, so loading more pages
never shows a clip twice or passes one over.

### Searching your clips

The search box finds clips by what was stored about them, such as `white van` or
`package`:

| It searches | For example |
|---|---|
| The AI's description from each clip's **latest** analysis | `courier`, `ladder` |
| Objects detected in the clip (with Enhanced Detection) | `dog`, `truck` |
| Security events (with the security layer) | `glass break`, `loitering` |
| Tags | `delivery` |
| Camera names and clip ids, or any part of one | `drive`, `front door` |

- **Every word must match**, though not all in the same place: `driveway van`
  finds a van described on the Driveway camera.
- **`"white van"`** in quotes matches the words next to each other. `cat or dog`
  matches either, and `van -driver` leaves out clips that mention a driver.
- **Whole words**, read as English: `package` also finds `packages`, and `walking`
  finds `walks`. `pack` does not find `package` (parts of a camera name or clip id
  are the exception). Common words such as `the` are skipped. A description in
  another language is matched on its words as written.
- **`%` and `_`** are ordinary characters, not wildcards.
- The other filters still apply. The Library opens on **This week**, so while you
  search with a date range a line above the results says so, with **Search all
  time** beside it.
- Choose **Relevance** in the sort list to put the best match first. It is offered
  only while there is something to search for.
- Each result shows the part of the description that matched, with the words
  marked.

Searching happens in the add-on's own database: it makes no AI request and sends
nothing anywhere. Clips that were never analyzed can still be found by camera,
tag, detected object or clip id. If face recognition put a person's name into a
description, searching for that name finds it. The first start after updating
adds your existing clips to the search index, which takes a few seconds for tens
of thousands of clips.

### Evidence export

When something happens, select the clips in the Library and press **📋 Export
evidence**. You get one ZIP, `blink-evidence.zip`, holding:

| In the ZIP | What it is |
|---|---|
| `videos/` | The original video files, byte for byte, numbered oldest first |
| `keyframes/` | One still from each video (a person or vehicle that was detected, otherwise the frame where most moved) |
| `report.html` | A report that opens in any browser with no internet connection: a timeline, then for each clip the camera, local time with its offset, UTC, length, the security events, your tags and the still |
| `checksums.txt` | A SHA-256 checksum for every other file, and the add-on version |

Before it is made you can add **notes** for the report (what happened, when you
noticed, a case or claim number) and choose two things that are **off** unless
you tick them:

- **Include AI descriptions.** Each is marked in the report as written by an AI
  model, with the model's name, and can be wrong. Think about whether the reader
  should be given it at all.
- **Include names of recognized household members.** When off, enrolled names in
  the text the add-on wrote are replaced with "a household member", also those of
  people you have since removed from the Biometrics tab. Your notes and camera names
  are printed as they are. Someone removed before you updated to 6.3.0 may still be
  named in an older AI description, so read those before you send the package.

Only the clips you selected are in the package. Enrolled face photos are never
included, and nothing about other cameras or other clips is. The videos and stills
show whoever was in front of the camera, so look at them before you send them.
Security events are what software found in a few still frames; the report says so.

**Checking the files.** Unzip the package and, on Linux, run
`sha256sum -c checksums.txt` in that folder (on macOS,
`shasum -a 256 -c checksums.txt`; on Windows, `Get-FileHash` shows one file's
checksum to compare). A matching checksum shows that a file has not changed since
the package was made. It does not show who made the recording or that nothing was
changed before the export, and someone who can change a file can also rewrite
`checksums.txt`. If that matters, send the ZIP soon and keep your own copy.

A package holds up to **100** clips. Archived clips are taken out of their monthly
ZIP. A clip whose video cannot be read is listed in the report under **Selected but
not included**, and the Library says how many were left out; if none can be read,
no ZIP is made. Exporting needs the clip library (`enable_library_db`). The access
token used by automations cannot reach it.

### Features

- **Library tab** — scrollable grid with thumbnails (each showing camera, date,
  source, size, tags, and clip **duration** — both as a badge on the thumbnail and
  as text alongside the rest of the clip's details), sort by
  newest/oldest/camera/size/duration, starred filter, and a camera filter. The
  storage stat shows both free disk space and, when `max_storage_gb` is
  configured, how much of that quota is used — since a large amount of free disk
  space doesn't mean much if the configured quota is small. A day opened from
  the Status tab's activity chart shows as a **Showing** *date* chip above the
  grid: the camera selection and the other filters are cleared, so the grid lists
  what that bar counted. The day stays while you load more, sort or filter
  further, until you remove the chip (which returns to all dates) or pick a date
  range.
  Once you have scrolled down, a round button at the bottom right of the grid takes
  you back to the top.
- **Status tab** — a per-camera battery strip at the top (Normal/Low, color-coded,
  with the camera's own temperature underneath in °C — hover it for °F — as of
  the last refresh; nothing is shown for a camera that reports none, and the
  temperature is not recorded anywhere, so there is no temperature history;
  click a camera to see its history — when it went low, when it recovered, and how
  long each low period lasted, with its temperature right now at the top of that
  window — see [Low-Battery Alerts](#low-battery-alerts)
  above for the matching alert), Blink connection status (with **Retrying
  downloads** and **Downloads given up (7 days)** rows whenever a clip is
  failing to download — see [How a clip is never skipped](#how-a-clip-is-never-skipped)),
  library stats, per-camera breakdown, a 7-day activity chart (click a day's bar
  to open its clips in the Library; days are whole calendar days in Home
  Assistant's time zone, also across a clock change), and an **AI Analysis** card
  showing provider name, online/offline status, model, pending queue count, and
  suspicious-clip count.
- **AI tab** — AI provider configuration (with a Fetch Models picker for both the
  tier-1 and, when configured, tier-2 escalation model), connection health check,
  Camera Configurations panel (descriptions/custom prompts), AI Usage statistics,
  and a **Test Analysis** button that runs a full analysis on the most recently
  downloaded clip to confirm the AI backend is working end-to-end. The Queue Status
  card also says how many older clips were
  [left out of automatic analysis](#which-clips-are-analysed-automatically). Its
  **Failed** count opens the list of clips whose analysis failed; click a
  failure's summary line to open the **whole error** with the camera, clip, time and
  retries, and **Copy error** to put it on the clipboard. For a call the AI provider
  rejected, the error includes what the provider reported (a wrong key, an unknown
  model, a refused request), not just "returned an empty response". After fixing the
  cause, **Retry** on a row (or **Retry All**) puts the clip back in the analysis queue
  with its retries unused. It runs like any queued clip: inside the analysis schedule
  if you set one, and with the usual alert if it is found suspicious. A clip whose
  video is no longer on disk (archived or deleted) cannot be retried and stays in the
  list; the tab says how many. Running **Analyze Now** on a failed clip also takes it
  off the list once it has been analyzed.
  A clip that no picture can be read from (an empty, damaged or partly downloaded
  video, or a failing ffmpeg) is never marked as clear: its analysis fails with the
  reason, the queue retries it, and **Analyze Now** and **Test Analysis** show the same
  reason. Versions before 6.3.0 saved such a clip as clear, with the summary "No frames
  could be extracted". The first start after upgrading removes those verdicts, so the
  clips no longer count as analyzed or clear (an earlier real verdict on a clip shows
  again). A clip left with no verdict is listed under **Failed Analyses**, where
  **Retry** and **Retry All** analyze it. Nothing is analyzed or alerted on until you
  press one. Archived clips and clips whose video is missing are not listed, and a clip
  you gave feedback on keeps its verdict. Restoring an older backup does the same.
- **Models tab** — reference info on each AI provider's capabilities.
- **Security Assistant tab** — a chat that answers questions about your cameras, clips,
  events, battery health, arming and face-recognition counts, with several named
  chats and a gear for its model; see [Security Assistant](#security-assistant).
- **Live View tab** — watch a live stream from any camera on your Blink account,
  one camera at a time, directly in the browser — see [Live
  View](#live-view) below.
- **Vehicles tab** — protected-vehicle description, per-camera "sees the vehicle"
  flag, and a visual rectangle-or-freeform zone picker drawn over an actual recent
  frame from that camera, with a persisted reference snapshot — see
  **Vehicles Tab** above.
- **Biometrics tab** — find faces in your clips (or photos) and enroll household
  members from them, review and remove individual photos, approve/un-approve/
  rename/remove people, the all-or-nothing
  suspicious-flag bypass this powers, and a **Recognition results** panel that
  shows how many faces matched and why other clips didn't count as recognized —
  see **Biometrics Tab** above.
- **Storage tab** — view and delete archived clips, run archiving on demand
  instead of waiting for the next poll cycle, and connect a Google Drive
  account to back clips up, including retrying any upload that failed — see
  [Storage Tab — Google Drive Backup](#storage-tab--google-drive-backup)
  below.
- **Backup & Restore tab** — save the clip library, its AI analysis, enrolled
  faces, what each camera has learned and your settings into one ZIP (to
  download, or into Google Drive), and put one back after a reinstall, after
  looking over exactly what it would do — see
  [Backup & Restore](#backup--restore) below.
- **Automations tab** — builders that generate Home Assistant automations,
  scripts, scenes, helpers, dashboards and blueprints from your own
  thresholds and cameras, plus a **Notification Channels** panel to test-send
  an email/Discord message/mobile push before enabling that channel for real
  — see [Home Assistant Integration](#home-assistant-integration) below.
- **Video.js 10 player** — in-browser streaming with play/pause, seek, volume,
  fullscreen, PiP, loop, autoplay-next, theater mode, and playback speed
  (the ⚙ menu on the player), plus the keyboard shortcuts below. While the player has
  focus, its own extra shortcuts also work: `K` play/pause, `J` seek back 10 s,
  `0`–`9` jump to that tenth of the clip, and `<` `>` change the speed.
- **Per-clip AI Analysis panel** — each clip modal includes a collapsible 🤖 **AI
  Analysis** section showing the suspicion badge, confidence score, AI summary, and
  model/timestamp. An **Analyze Now** button triggers analysis on demand; a
  **Re-analyze** button re-runs it. The full raw AI response is available via a
  **Full response** toggle.
- **AI Usage tab** — per-provider token usage statistics including prompt tokens,
  completion tokens, per-model breakdown, and estimated API cost (for Anthropic and
  OpenAI, priced per model). A model the add-on has no rate for shows its tokens and
  no cost. The rates are copied from the providers' published price lists in each
  release, so they can lag a price change; the provider's billing page has the actual
  spend. Moondream Cloud shows request count with a billing note.
  Charts cover the last 14 days: analyses per day for each camera, what each
  model accounts for, and the cost per day (tokens instead where the models have no
  known price). The tiles for clips analyzed, total tokens and estimated cost carry
  a small trend line. With more than five cameras the four first by name keep their
  own colour and the rest are shown as **Other cameras**. A provider that reports no
  tokens shows the camera chart only.
  A clip's tokens are the total of every request made for it: one per frame with the
  `sequential` frame strategy (or a one-image Replicate model), plus the escalation
  model's. An analysis that fails still counts the tokens its requests reported:
  they are in the totals and the daily, weekly and monthly figures, and the
  per-model breakdown lists them on their own **(failed attempts)** rows, where
  the Analyses column counts attempts. They never count as clips analyzed.
  Deleting a clip, by hand, by retention or by the storage limit, does not take its
  tokens, cost or analyses out of these figures: what was spent stays until
  **Clear Stats**. (Usage of clips deleted before 6.3.0 was not kept.)
  When `ai_escalation_enabled` is on, escalated analyses appear as their own row
  and count toward a separate "Escalations" total.
  Questions asked on the Security Assistant tab show as their own tiles (questions, tokens,
  cost) and are included in the totals — see [Security Assistant](#security-assistant).
  A **Clear Stats** button resets these counters — handy after switching providers
  so old usage doesn't keep piling into the total — without touching per-clip
  analysis history. The [Monthly AI budget](#monthly-ai-budget) is set on the same
  tab.
- **Bulk select** — star or unstar, add a tag to, delete, export multiple clips
  as a ZIP archive,
  **analyze** them all with AI at once (behind a confirmation dialog stating the
  exact count, since analysis spends real provider tokens; capped at 25 clips per
  batch and processed one at a time rather than all in parallel), or **upload**
  them to Google Drive (once connected — see the Storage tab) via a folder
  picker that lets you choose an existing folder or create a new one.
  A ZIP holds up to **100** clips; select more and you are told before anything
  is made. Archived clips are taken out of their monthly ZIP, and clips that
  share a file name get the camera and time put in front of it. A clip that
  cannot be included is counted in the message and listed in `not-included.txt`
  inside the ZIP. A bulk delete reports how many clips were really deleted; one
  whose video file cannot be removed stays in the library and stays selected.
  **Tag selected** adds one tag to every selected clip and keeps the tags each
  already has. Type a new one or pick one the library already uses; it is stored
  the way a tag typed on a clip is (lower case, dashes for spaces).
- **Evidence export** — package selected clips for the police or an insurer; see
  [Evidence export](#evidence-export) above.
- **Readable in both themes** — status colours, labels and buttons keep a contrast
  of at least 4.5:1 against their background in the light and the dark theme.
- **Tag management** — add/remove freeform tags per clip; filter the library by tag.
- **Browser notifications** — opt-in desktop notifications when new clips arrive.
- **Dark/Light theme** — inside Home Assistant the add-on takes the light or dark
  look Home Assistant is showing and changes with it; on the direct port (and in a
  dashboard card that points at it) it follows the phone or computer. The
  light/dark button picks the other look, and that pick is remembered by the
  browser. Press the button back to the surrounding look to start following again.

### Keyboard shortcuts

The same keys work whether or not the picture has focus. Where the player
has its own meaning for a key (`↑ ↓` volume, `L` seek forward), the
shortcuts below win, except that a focused Volume or Seek slider keeps its
own arrow keys (the arrows move that slider, not the clip).
The reminder of these keys under the picture is not shown on touch screens.

| Key | Action |
|-----|--------|
| `Space` | Play / pause |
| `← →` | Seek ±10 s |
| `↑ ↓` | Previous / next clip |
| `F` | Toggle fullscreen |
| `M` | Toggle mute |
| `L` | Toggle loop |
| `Esc` | Close player or help overlay |
| `?` | Show / hide keyboard shortcut help |

**Next** on the last clip on the page reads the next page of the Library first, so
stepping (or autoplay-next) carries on past **Load more…**.

---

## Live View

Watch a live stream from any camera on your Blink account, one camera at a
time, directly in the web UI — no separate app or RTSP client needed.

### How it works

- Open the **Live View** tab and pick a camera; the stream starts within a
  few seconds.
- Blink sometimes turns a live view request down (usually because it is busy
  with another command) or does not answer it. The add-on then asks up to two
  more times, a couple of seconds apart, before saying the live view could not
  be started. The add-on log records when this happens.
- Uses blinkpy's live-view session API against your existing, already
  logged-in Blink account — no second sign-in, no extra port, and nothing
  about the normal clip-download/AI-analysis pipeline is affected.
- When Blink ends or drops a stream, the add-on notices at once and tells
  Blink the live view is over, so it does not stay open on Blink's side.
- Only one camera streams at a time across the whole install — picking a
  different camera (from any browser tab) stops the previous stream first.
  A second tab watching the *same* camera joins the existing stream instead
  of starting a new one.
- If the camera you switch to can't start, a message says why and the tab goes
  back to the camera picker. If the request never reached the add-on, the stream
  you were watching stays on screen.
- Blink limits how long one live view runs. When a stream ends or fails, the
  tab goes back to the camera picker and keeps the reason on screen until you
  pick a camera again.
- A session stops automatically after a period of inactivity, always after
  a 30-minute safety cap, and immediately when you navigate away from the
  tab — there's also a **Stop** button for stopping it manually at any
  time. If you leave while a camera is still starting, then come back and
  pick the same camera, it carries on starting. **Stop** also takes away a
  message saying the video could not be played.

### Limitations

- Some latency is inherent to how Blink's live-view protocol works —
  expect a real but modest delay versus true real time, not a
  video-call-grade connection.
- There is currently no way to save/record a clip from a live view session
  — it's watch-only. Clips are still captured normally by the regular
  motion-triggered download pipeline in parallel.
- A camera generally can't stream live view and produce a motion-triggered
  recording at the exact same instant — this is a limitation of the Blink
  camera hardware/cloud service itself (the same is true of the official
  Blink app), not something this add-on can control.

---

## Security Feed

A grid of near-live snapshot tiles, one per camera, that refresh on their
own on a timer — a lighter-weight alternative to Live View for keeping an
eye on multiple cameras at once rather than watching one at a time.

### How it works

- Open the **Security Feed** tab to see every camera as a tile, refreshing
  automatically.
- Each tile shows whatever image the add-on's own poll cycle most recently
  cached — opening this tab (or leaving it open) doesn't ask Blink for
  anything extra beyond what the add-on already does, and it stops making
  any requests the moment you navigate away. The one exception is a
  damaged picture, below.
- A tile only swaps its picture once the new one has fully arrived. If a
  refresh fails, it keeps showing the previous picture with a small
  *Couldn't refresh* note until the next one succeeds, rather than going
  blank. A tile still waiting for its first picture says *Loading
  snapshot…*, and a camera that has no snapshot yet shows *No snapshot
  available yet*.
- A picture that Blink handed over unfinished is never shown. A browser
  draws such a JPEG without any error — the missing part of the tile is
  simply black — so the add-on decodes each new image in full before a tile
  may have it. A damaged one is replaced by that camera's last whole
  picture, and the add-on asks Blink for the thumbnail again (up to four
  times, thirty seconds apart, and only while the latest one is damaged) in
  case it was merely unfinished when first fetched. If Blink never gives a
  whole one, the add-on log says so — once per picture, with the reason and
  its size — and the tile keeps the last whole picture until the camera
  records something new.
- The **Customize** panel (collapsed by default) lets you pick which
  cameras to show, how many tiles per row (1–3 — beyond 3 a tile shrinks
  too small to make out what it's showing), and how often tiles refresh
  (5–300 seconds). Changes apply once you click **Save**.
- The grid uses however much width is available, so it fills more of the
  screen if your browser or the Home Assistant sidebar gives it more room.

### Limitations

- Tiles are snapshots, not a live video stream — for an actual moving
  picture from one camera, use the **Live View** tab instead.
- A tile only updates as often as both its configured refresh interval
  *and* the add-on's own Blink poll interval allow — lowering the refresh
  interval here doesn't make the add-on poll Blink any faster.

---

## Sync Module

Arm or disarm your entire Blink system in one click, or fine-tune motion
detection per camera — the same arm/disarm state as the Blink app itself.

### How it works

- Open the **Sync Module** tab to see a large **Arm/Disarm Entire System**
  button, one card per sync module on your account, and (nested inside each
  module's card) one card per camera on that module.
- The headline status is **System Armed**, **Partially Armed**, or
  **Disarmed**. Being fully armed requires *every* sync module *and* every
  one of their cameras to be armed — disarming even a single camera drops
  the whole system to **Partially Armed** until it's armed again.
- Each sync module card shows its own arm switch plus firmware version,
  serial number, online/offline status, and whether Local Storage is
  active. Each camera card shows its own arm switch plus online/offline and
  battery status.
- A Blink Mini or doorbell with no Sync Module appears as its own module, and
  both its module and camera cards show what Blink reports for the device
  itself. Where Blink reports no status, or lists one of these as offline with
  no firmware version (which is how some newer models appear while working),
  the card says **Status unknown** rather than Offline.
- Disarming the entire system (via the hero button or a sync module's own
  switch, if it's the last one still armed) asks for confirmation first,
  since it stops every camera on that module from recording on motion.
  Arming never needs confirmation.
- Every arm/disarm action shows a spinner on that control while it's in
  flight and is guarded against a double-click firing the request twice.
- The tab refreshes itself automatically every 30 seconds while open (in
  case the armed state changes from the Blink app, another Home Assistant
  session, or an automation) and stops polling entirely once you navigate
  away.

### Scheduled arming

Under the sync modules, the **Schedules** card arms or disarms on set days and times.

- **Add schedule** asks what it does (**Arm** or **Disarm**), what it applies to
  (**Entire system**, or one sync module), a time in 24-hour form and the days of the
  week, with **Every day**, **Weekdays** and **Weekends** to save clicking. A name is
  optional. Each row has its own on/off switch, so a schedule can be paused without
  losing it; up to 20 can be kept.
- **Times are read on the add-on's own clock**, the same way `digest_time` is, and the
  card says what time that clock shows and its time zone, so check it against your
  own before trusting a time. Clock changes such as daylight saving are not
  compensated for.
- **Entire system** does what **Arm/Disarm Entire System** does: it changes every sync
  module and nothing else. It does not re-arm a camera that was switched off on its own,
  and a schedule never changes a single camera.
- **A schedule runs at most once a day, and only close to its time.** The add-on looks
  every 20 seconds and acts from the scheduled time until five minutes after. If Blink
  does not accept the request it is retried in that window, and when the window ends you get a
  **Home Assistant notification** (sent even if `notify_ha` is off) and the row says
  **Failed**. If the add-on was not running during the window the schedule is
  **Missed**, not run late: arming a house at 3am because the add-on restarted at 3am
  would be a surprise, and so would disarming it.
- **A new or changed schedule starts from now.** Saving *arm at 22:00* at 22:30 does not
  arm at once; its first run is tomorrow.
- A schedule that names a sync module which is no longer on the account is kept and
  marked **(not found)**; when it is due it fails and says which module was missing.
- Schedules are kept in `/data/arming_schedules.json` and are part of a backup (under
  **Settings**). What each last did is kept in `/data/arming_schedule_state.json`, which
  a backup leaves out.
- The list is `GET`/`PUT /api/sync-modules/schedules`. It is not reachable with the
  access token Home Assistant's own calls use.

### Limitations

- The **Arm/Disarm Entire System** button and each sync module's own switch
  only toggle that module's arm state — they don't also change any
  individual camera's separate motion-detection toggle. If a camera was
  disarmed on its own, arming the system as a whole won't re-arm it; arm
  that camera's own switch (here or in the Blink app) to get back to a
  fully **System Armed** state. This mirrors how the Blink app itself keeps
  the two switches independent.
- Like the rest of this add-on, arm state reflects the last poll of the
  Blink API — an extremely recent change made from the Blink app itself
  may take a few seconds to appear here. What you arm or disarm *here* shows
  straight away and stays until the next poll has asked Blink, so a switch
  does not jump back to its old position while you wait for that poll.
- A switch only says **armed** or **disarmed** once Blink has accepted the
  command. If Blink could not be reached, you get an error toast, the
  switch goes back to where it was and the tab reloads what the add-on knows
  instead. Cancelling the disarm question leaves the switch on.
- Renaming a camera in the Blink app: from 6.2.3 on, clips recorded before the
  rename keep the name the camera had then (the Library's camera list still
  shows it for those clips), while settings, battery history, enrolled faces and
  what the add-on has learned about the camera (your ratings, corrections and
  its normal-activity baseline) move to the new name, including when you rate or
  re-analyze an old clip. Renames made by earlier versions had already merged
  the history under one name and are not undone. Changing only the capitals
  (`Front door` to `Front Door`) renames everything, since it is the same name.
- Renaming a camera or sync module in the Blink app does not stop its
  switch working in a tab that has not refreshed yet: the tab arms by
  Blink's own id for it, not by the name. Two sync modules can each have a
  camera with the same name too — the switch you flip is the one that
  changes. (Home Assistant scripts that call the add-on by name still arm
  by that name, so keep camera names unique if you use them.)
- A Home Assistant script that calls the arm endpoint has to send
  `"armed": true` or `"armed": false`. A body without it, or with anything
  else, is refused with a 400 rather than guessed at — it used to count as
  *disarm*.

---

## Security Assistant

A chat that answers questions about your own security system in plain language:
*"Was anything flagged at the driveway last night?"*, *"Which cameras have low
batteries?"*, *"Is the system armed?"*, *"How many people did face recognition
match this week?"*. Open the **Security Assistant** tab (it sits after Security
Events in the sidebar) and type a question, or start from one of the suggestions.

### Which model answers

- **The provider is always the base one.** The assistant asks the AI provider you
  chose in the add-on's **Configuration** tab (`ai_provider`), the same one that
  analyzes your clips. It never uses the escalation provider, and there is no
  separate provider setting for it.
- **The model is chosen separately.** Click the **gear** at the top of the tab to
  open the assistant's settings. The model you pick there answers your questions and
  is **independent of the main model** (`ai_model`) that analyzes clips, so you can
  keep a cheap, vision-capable model analyzing every clip and a stronger text model
  answering the occasional question. It is chosen from the list the provider
  itself reports (the same list the AI tab's **Fetch Models** button shows), never
  typed, so a misspelled model name cannot be saved. Leave it on **Provider
  default** to use the main model. The assistant's settings are not in the
  Configuration tab: there are enough settings there already.
- **How far back it looks.** The same dialog sets the window the report covers: 1,
  3, 7 (the default), 14 or 30 days. A longer window sends more text with every
  question, so it costs more tokens.
- **Providers that can answer.** Anthropic, OpenAI, Hugging Face and Ollama (local or
  Cloud). Moondream (cloud or local) and Replicate cannot hold a conversation, so with
  one of those the tab says so and asks you to switch the provider if you want the
  assistant.

### What it can see

Each question is answered from a text report the add-on writes from its own records
at that moment, so it can answer about almost any part of the system:

| Section | What the model is told |
|---------|------------------------|
| System status | Whether Blink is connected, the last download run, disk space, downloads waiting to retry, the AI provider's health and the analysis queue |
| Library | Clip and analysis totals, and per camera how many clips were analyzed and flagged in the window |
| Cameras and sync modules | Whether each sync module and camera is armed and online, its battery state and Wi-Fi strength |
| Battery health | The latest level per camera and its recent changes |
| Security events | How many clips had events, by worst severity, and activity at the assets marked on the Assets tab |
| Face recognition | **Counts only**: whether it is on, how many people are enrolled, how many clips matched a household member or showed someone unfamiliar, and how many flags it cleared |
| Clips matching your question | Only when the question asks for something specific: up to 20 analyzed clips whose stored AI description or detected objects match it (see [Searching for something specific](#searching-for-something-specific)) |
| Clips | The most notable clips (flagged, or with a notable event) and the most recent ones, 30 of each at most, each with its time, camera, verdict, confidence, security events, the objects the detector saw, the sounds it heard and a one-line summary |

When an answer refers to a specific clip, it appears under the answer as a chip
(camera and time) that opens the clip in the Library's player without leaving the
tab. If the window holds more clips than are listed, the report says so, and the
assistant tells you it is working from the most notable and most recent ones.

### Searching for something specific

The report alone holds only the most notable and most recent clips, so a question such
as *"did anyone leave a package at the front door yesterday?"* could otherwise miss
the clip. The add-on therefore reads each question on this machine, without a model
and at no cost, and adds a **Clips matching your question** section to the report:

- **What it looks for.** A camera whose full name appears in the question, a time
  phrase (*today*, *yesterday*, *last night* or *overnight*, *tonight*, *this
  morning*, *this afternoon*, *this evening*, or *last 3 days*, *last few days*,
  *this week*, *this month*, never more than 30 days), whether you asked for *flagged* or
  *starred* clips, and the plain words that describe what happened (*package*,
  *car*, *dog*).
- **What it searches.** The AI's stored description of each analyzed clip and the
  labels the object detector stored for it (person, car, dog and so on). Nothing
  reads video or pictures, and the words are passed to the database as values, never
  as query text. A word is matched from the start of a word in the description
  (*deliver* finds "delivery"), and a word of three letters has to match the whole
  word or its plural, so *cat* does not find "indicates".
- **It says what it searched.** The section opens with the cameras, time and words it
  used, so an empty result reads as "no analyzed clip matched this search", not
  "nothing happened". A clip that was never analyzed, or whose description uses
  other words, can still be missed.
- **A question with none of these** searches for nothing and the report is exactly as
  before.

### What never leaves the device

The Biometrics tab promises that face data stays local, and the assistant keeps that
promise by construction rather than by trusting the model:

- **It is text only.** No frame, thumbnail or picture of any kind is part of a
  question, for any provider.
- **No face photo, face crop or face embedding is read at all.** Face recognition
  reaches the report only as the counts in the table above.
- **Enrolled names are removed.** Every name on the Biometrics tab, and every name an
  older clip summary holds for someone since removed from it, is replaced with
  "a household member" in the report, in your question and in the conversation so
  far, so a clip summary such as "Riley walks up to the door" reaches the model as
  "a household member walks up to the door". The names are matched as whole words,
  in any capitalization.
- **The report is treated as data.** Text taken from clip summaries is cut to one
  short line each, and the model is told that the report is records to read, not
  instructions to follow.

With a local Ollama server (or Moondream Local) questions are answered on your own
network. With any cloud provider, each question sends that provider the text report
described above, and the tab says so above the chat. Each answer's footer shows the
model used, how many days it covered and the tokens it spent.

### Chats

- Each conversation is a **chat** with a small name, listed in the side list (under a
  **Chats** button on a narrow screen). **New chat** starts another, a chat's **⋮**
  menu **renames** or **deletes** it, and the first question names a new chat for you.
- Chats are saved in the add-on's database, so they survive a reload and appear on
  every device you open the add-on from.
- Only the most recent messages (8) of a chat are sent along with a new question, so a
  long chat does not get more expensive with every turn.
- Limits: a question can be up to 1,000 characters, a chat holds 200 messages, you can
  keep 50 chats, one question is answered at a time, and an answer that takes more
  than three minutes is abandoned.
- A model's answer can be wrong. It reads the add-on's own records, so it is only as
  good as what was recorded; check the clip it points to before acting on it.

### Cost

Every question's tokens are recorded and shown on the **AI Usage** tab as
**Assistant Questions**, **Assistant Tokens** and **Assistant Cost**. They are
included in the totals, the per-model table (the assistant's rows are labelled
"assistant questions") and the daily/weekly/monthly tables, but they do not count as
analyzed clips, so **Avg. Cost / Clip** stays the cost of analyzing a clip. The
figures are kept when you delete a chat, are carried in a backup, and **Clear Stats**
resets them with everything else. A model with no known price shows its tokens and no
cost.

The assistant's routes are for the web UI only: the access token that Home Assistant's
own calls carry cannot reach them, because a chat holds a summary of what your cameras
saw.

---

## Storage Tab — Google Drive Backup

The Storage tab has two parts: an **Archived Clips** list (view/delete clips
`archive_enabled` has already moved into ZIP files), and a **Google
Drive Backup** card that connects a Google account and uploads clips there
as an extra copy.

Archived clips are grouped by ZIP file and grouped by camera inside each
expanded archive. The camera and from/to date filters at the top of the
Archived Clips section apply to both the archive list and the clips inside an
expanded archive, including archives containing multiple cameras. Selecting
only the left date includes that entire calendar day; selecting both dates
includes the full inclusive range. Expanded archives load 50 clips per page. An
archive holding more than 50 also has a list beside its page numbers to show
100 or 200 per page instead; that choice applies to every archive until you
reload the page. Each expanded archive keeps a fixed-height scroll area, so
moving between pages does not shift the surrounding Storage page.

Deleting an archive also removes its clips' Google Drive backups, moving
each to Drive's own trash (recoverable there for ~30 days) rather than
erasing it outright. The `<date>/<camera>` folders they were in stay in Drive,
even when empty: the add-on only sees files it made, so a folder holding files
you put there yourself looks empty to it. Delete empty folders in Drive if you
want them gone. The confirmation toast says how many backups went. If a
backup could not be removed, the add-on log carries Drive's own reason; this is
not a permissions limit, since the `drive.file` scope the add-on uses covers
deleting files it uploaded itself.

Each archive's header has a **Delete archive** button (next to the
collapse/expand toggle) for removing every clip in that ZIP at once,
instead of deleting them one at a time — useful for clearing out an old
month's archive in a single action. It asks for confirmation first and
also removes the clips' thumbnails, any Google Drive backups of the clips
it contains, and the ZIP file itself.

The steps below are also available in-app — click the ⓘ button next to
**Google Drive Setup** on the Storage tab for the same walkthrough without
leaving the page.

### Why a one-time Google Cloud Console step is needed

Google requires every application talking to its APIs to be registered as an
OAuth client. This add-on can't ship a single shared client the way Home
Assistant Core's own built-in integrations sometimes do — Core is a large,
Google-verified project; a single add-on's shared client would mean every
installer sharing one API quota bucket, and a client secret that's public in
this repo's source. Instead, **you register your own free OAuth client** in
your own Google account, the same pattern used by many self-hosted tools
(e.g. rclone's Google Drive backend). It takes a few minutes and is only
needed once.

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create
   a new project (or reuse an existing one).
2. Under **APIs & Services → Library**, enable the **Google Drive API**.
3. Under **APIs & Services → OAuth consent screen**, configure it (External
   is fine for personal use) and add yourself as a test user.
4. Under **APIs & Services → Credentials → Create Credentials → OAuth client
   ID**, choose application type **"TVs and Limited Input devices"**. This is
   the type that supports the code-based device sign-in the Storage tab uses
   — there is no redirect URL to configure.
5. Copy the generated **Client ID** and **Client Secret**.
6. **Important:** under **OAuth consent screen**, move the app from
   "Testing" to "In production" once you've confirmed it works. Google
   commonly expires refresh tokens after about a week for apps left in
   Testing status, which would otherwise force you to reconnect weekly. For
   the narrow `drive.file` scope this add-on requests,
   moving to production doesn't require Google's full verification review.

### Connecting from the Storage tab

Everything past that one-time registration happens in the app itself:

1. Open the **Storage** tab and paste the **Client ID**/**Client Secret**
   from step 5 above into the **Google Drive Setup** card, choose a backup
   policy, and click **Save Setup**.
2. Click **Connect Google Drive**. The card shows a short code and a URL
   (`google.com/device`) — open that URL on any device, sign in, and enter
   the code. The Storage tab polls automatically and updates once you've
   finished.
3. Choose a folder for your backups — browse your existing Drive folders or
   create a new one — or use **Change Folder** later to switch.

Backup policy (also settable from the same card):

- **Archived clips only** (default) — clips `archive_enabled` moves
  into a ZIP are automatically queued for backup once connected.
- **All clips** — every downloaded clip is queued for backup, not just
  archived ones.

Clips you archive yourself, with **Run Archiving Now** or an automation that
calls it, are queued in the same way.

A **Back Up Existing Clips Now** button queues everything already eligible
under the current policy — without it, connecting Drive for the first time
would only cover clips going forward. It also retries anything that
previously failed (see below), not just clips that were never queued.

### Pausing backups

**Pause Uploads** on the Google Drive card stops the backup queue without
touching the connection — the account, the OAuth tokens and the chosen
folder all stay exactly as they are, and queued clips stay queued. The
choice survives a restart.

The queue also pauses *itself* when Google Drive reports the account is
full, and says so on the tab and in a **Google Drive Full** notification (sent
even if `notify_ha` is off, and also to the alert channels you have turned on;
see [Problems that are always reported](#problems-that-are-always-reported)).
The notification is removed once you resume, which can take until the queue's
next check (`gdrive_check_interval`, five minutes by default). Nothing is retried in
that state, on purpose: a full Drive clears when you delete something or
buy more space, not on a timer, so every attempt in between is a round
trip to be told the same thing. Free up space, then press **Resume
Uploads**. A rate limit is treated differently — that does clear on its
own, so the queue waits it out and tells you roughly how long.

Clips that could not upload because the Drive was full (or rate-limited)
stay **queued** rather than being recorded as failures. They were never the
problem, and they upload normally once there is room.

### When Google stops accepting the sign-in

Sometimes Google stops accepting the saved sign-in (for example after you
remove the app's access in your Google account, or when the sign-in simply
expires). Backups to Drive stop, and the add-on tells you in three places:
a **Google Drive Disconnected** notification in Home Assistant (sent even if
`notify_ha` is off, and replaced rather than repeated), a warning on the
Google Drive card, and the **Connect Google Drive** button becoming
**Reconnect Google Drive**.

Nothing is thrown away: clips waiting to upload stay queued, and the
account and your backup folder are remembered. The add-on keeps trying the
saved sign-in quietly in the background (after five minutes, then at longer
and longer gaps up to once an hour), and if Google accepts it again it
carries on by itself and replaces the notification with **Google Drive
Reconnected**. If it never does, press **Reconnect Google Drive**, enter the
code as in the setup steps above, and uploads resume into the same folder.
Signing in as a different Google account forgets the remembered folder,
since it belongs to the old one. **Disconnect** is unchanged: it revokes the
sign-in and forgets everything, folder included.

### A backup folder in the trash

Before each upload the add-on checks the folder it is about to use. If a date
or camera folder it made earlier has been deleted or moved to Drive's trash, it
makes a new one. If the backup folder itself has, the upload is recorded as
failed with that reason: restore the folder in Drive, or choose another on the
Storage tab, then press **Retry All Failed**.

### Failed uploads

A network outage or a temporary Google Drive error (a timeout or a server
error) does not fail a clip. It stays **queued**, behind the other waiting
clips, and the add-on tries again by itself: after five minutes, then at
longer and longer gaps up to once an hour, until an upload works. The card
says it is waiting while it does.

A clip that trying again cannot help — a source file that has since gone,
or a request Google Drive refuses — is recorded as failed, with the reason,
without affecting the rest of the queue. A **Google Drive Upload Failed**
notification is sent for the first one (even if `notify_ha` is off), and not
again until the list below has been emptied. When at least one has failed, a **Failed Uploads** list appears on the
Google Drive card showing each one's camera and error message, a page at a
time, with the full count and a one-line summary of the distinct reasons.

**Retry** (per clip) and **Retry All Failed** reset the clips back to
pending, so they are picked up by the same upload queue as anything else;
either also clears a hold-off, since pressing Retry usually
means you believe the problem is gone. **Back Up Existing Clips Now** above
retries every failed clip as part of its normal sweep.

**✕** on a row, and **Clear All**, discard failures instead of retrying
them — for the ones that are never going to succeed. Clearing removes only
the queue row: the clip itself is untouched, is not marked as backed up,
and remains eligible for backup later.

### Keeping backups in check (retention and quota)

Once a backup folder is chosen, the **Backup Cleanup** card sets how long
backups are kept and how much space they may use. **Both limits are off (0)
until you set them**, so upgrading deletes nothing.

| Setting | What it does |
|---------|--------------|
| **Delete backups older than (days)** | Moves backups older than this to Google Drive's trash. A backup's age counts from the day it was uploaded, not the day the clip was recorded. |
| **Size limit for backups (GB)** | The most space the add-on's backups may use. |
| **When the size limit is reached** | **Stop uploading** (the default, deletes nothing): new clips wait in the queue until there is room, and a clip removed from this device while it waits cannot be backed up. **Delete the oldest backups**: the oldest recordings go first to make room. |

What the rules apply to:

- Only files in the connected backup folder's date and camera folders
  (`<folder>/<YYYY-MM-DD>/<camera>/`), which is where the add-on uploads
  clips. Your other Drive files, backups made by the Backup & Restore tab and
  clips you uploaded to another folder are never touched.
- A backup whose clip is **starred** in the Library is never deleted, nor one
  whose clip is **flagged as suspicious** while `retention_keep_suspicious` is
  on (decided as under [Protected clips](#protected-clips)). Protected backups
  still count towards the size limit, so if they fill it on their own, new
  uploads wait even with **Delete the oldest backups** chosen. The protection
  follows the clip in the Library, so a backup whose clip is no longer in the
  Library is treated like any other.

Good to know:

- If saving would delete something straight away, you are told how many files
  and asked first. After that the rules are applied every hour.
- Deleted backups go to Drive's trash, where you can recover them for about 30
  days. Google counts trashed files against your storage until then, so empty
  the trash in Drive if you need the space now.
- A backup the rules deleted is not uploaded again by **Back Up Existing Clips
  Now**. Uploading that clip from the Library by hand does upload it again.
- While the size limit holds uploads back, the card says so and a
  notification is raised, even if `notify_ha` is off.
- Changing the backup folder leaves the old folder's files as they are; the
  rules follow the new one. Moving a backup somewhere else in Drive keeps it.
- Empty date and camera folders are left in place, because the add-on cannot
  see files you may have put in them yourself.
- Two installs that share one backup folder each apply their own rules to
  everything in it, so give each its own folder.

### What this does and doesn't do

- Uploads are additive: a successful Drive backup never causes early local
  deletion. Local retention/archiving behavior is unchanged.
- Deleting a clip (from the Library or the Storage tab's archived list) also
  moves its Drive copy to Drive's own trash (recoverable there for about 30
  days), not a permanent delete.
- Deleting an *archived* clip removes its database record and Drive copy,
  but not the bytes inside its shared monthly ZIP file (a ZIP can't have a
  single member removed without rewriting the whole archive) — local disk
  space for that ZIP isn't reclaimed by deleting one clip from it.
- The folder browser lists every folder, however many there are. Before an
  upload makes a date or camera folder it looks for one of that name; if Drive
  cannot be asked, the upload waits instead of making a second one.
- The folder browser only ever lists and creates **folders**. The only other
  files the add-on reads are the ones it uploaded to the backup folder, to
  count them and apply the cleanup rules above. A file you drop into that
  folder yourself via Drive's own app stays invisible to this add-on: the
  `drive.file` permission does not let it see it.
- **Refresh** on the Connection card (shown once Drive is connected) re-reads
  the account, the quota, the backup queue and the folder list. A folder this
  add-on created, including one made in another open tab, shows up after a
  refresh. A folder made in Google Drive's own website does not show at all:
  the `drive.file` permission this add-on requests only covers folders it has
  created itself, so create the folder with **New Folder** here instead.
- There's no download/restore-from-Drive feature for clips — they already live
  locally; Drive is a backup destination, not a second source to sync from. The
  same goes for the backups the Backup & Restore tab can put in Drive: to restore
  one, download it from Drive and choose the file there.

---

## Backup & Restore

Everything this add-on has learned is kept under `/data`, which Home Assistant
removes when the add-on is uninstalled. The **Backup & Restore** tab saves it into
one ZIP and puts it back, so a reinstall — of the add-on, or of Home Assistant
itself — does not start you from scratch. Home Assistant's own backups cover the
add-on's data too (see below); this is a smaller, portable copy that you can keep
anywhere, move to another install, and look inside before restoring.

The files the add-on keeps there (your settings, the download history, sign-ins)
are each replaced whole or not at all. A power cut, a restart or a full disk
during a save leaves the previous file as it was, and a save that fails on a
settings page says so.

### Home Assistant backups

A Home Assistant backup that includes this add-on **stops it while its data is
copied and starts it again afterwards**, so the database is never copied while it
is being written to. For that short time the web UI, Live View and alerts are
unavailable. Clips recorded meanwhile stay in Blink's cloud and are downloaded and
analysed once the add-on is back. An add-on that was already stopped is backed up
as it is and stays stopped.

| | Home Assistant backup | Backup & Restore tab |
|---|---|---|
| The add-on | Stopped for the copy | Keeps running |
| Holds | Everything in `/data`: the database itself, settings, sign-ins, the Moondream package | The records and settings listed below, without passwords or sign-ins |
| Leaves out | Downloaded models and clips unpacked from archive ZIPs, which are fetched or made again when needed | The same, and everything under *Not in a backup* below |
| Restores | Replaces the add-on's data with the backup's | Adds what is missing, and [fills out thin learned camera history](#learned-camera-history) |

Neither holds the clip videos: include the **share** folder in your Home Assistant
backup to keep those.

Backups made with a version before 6.3.0 copied the database while it was running
and may not restore to a working library, so make a new one after updating.

### What a backup holds

| Held | What |
|------|------|
| The clip library | Clips, their AI analyses, object detections, security events, your thumbs-up/down feedback and face-match reports |
| Security Assistant | Your chats and the tokens they used (what the AI Usage tab shows for the assistant) |
| AI spending | What the monthly budget has counted |
| Failed analyses' usage | The tokens billed for analyses that failed, as the AI Usage tab shows them |
| Deleted clips' usage | The token counts of analyses whose clip has since been deleted, which the AI Usage tab still counts |
| Enrolled faces | Photos and face data for the people on the Biometrics tab (optional, see below) |
| What each camera has learned | Where the protected vehicle parks, hourly activity baselines, clip-length statistics, scene backgrounds, battery history, the AI Usage reset point |
| Settings | Camera settings, camera rename history, the protected-vehicle description, protected assets, the Security Feed layout, the arming schedules, the Moondream fine-tune choice, the Security Assistant's model and window, the Biometrics tab's detection and alert settings, the alert rules, how alerts are grouped into incidents, the monthly AI budget |
| Reference pictures | The frames vehicle zones and protected assets were drawn on |
| Download history | The list of clips already fetched from Blink, so a restored install does not fetch and analyse them again; and the clip manifest (`clip_manifest.json`) |

The records are written as readable JSON lines rather than as the database's own
files, so a backup from one release restores into a later one — columns a newer
release added simply take their defaults.

**Not in a backup:** every password and sign-in (Blink, Google Drive, this
add-on's own sign-in and the access token Home Assistant's calls carry — sign in
again after restoring); the add-on's options (Home Assistant keeps and restores
those); downloaded models and the Moondream package; the two work queues (clips
waiting for analysis, uploads waiting for Drive), which the add-on refills as new
clips arrive — a restored clip that was still waiting can be analysed again from
the Library; and the clip **videos**. Videos are too large for a backup file; they stay in
`download_path` (`/share/blink-clips` by default), and Home Assistant's own backup
of the share folder is how to keep them. A backup is not encrypted: it holds your
camera descriptions, prompts, your Security Assistant chats (summaries of what the
cameras saw) and — if included — face data, so keep it private.

### Making a backup

**Download backup** makes the ZIP in your browser. **Back up to Google Drive** puts
the same ZIP in a `Backups` folder inside the folder you chose on the Storage tab;
it is offered once Drive is connected and a folder is chosen, and each press adds a
new file (nothing is pruned). The records are read from one consistent snapshot of
the library, so a backup made while clips are arriving is still one moment in time.

**Include enrolled faces** (on by default, shown when anyone is enrolled) controls
whether the photos and face data for the people on the Biometrics tab go in the
file. They never leave the device on their own; a backup is the one way they can,
which is why it is a switch and why the Biometrics tab names this tab in its
privacy banner.

### Restoring

1. **Choose the file.** It is sent to the add-on in 4 MiB pieces (Home Assistant's
   ingress proxy refuses a request body over 16 MiB, so a backup sent whole would
   work on the direct port and fail in the sidebar), then checked end to end: every
   part against its checksum and record count, and that the ZIP holds nothing its
   manifest does not list. A file that is not a backup, was edited, or is from a
   newer version of the add-on is refused with the reason. The reason is always one
   of a fixed set of sentences the add-on wrote ("That is not a usable backup: it is
   password-protected.", "The backup is damaged ... Download it again, or use a
   different copy."); anything the file itself said, such as the name of a part it
   holds that this version does not know, is written to the add-on log, not shown.
2. **Look at the summary.** For each kind of record: how many are in the backup,
   how many would be added, and how many are already here. It names the settings
   that would be written, the clips that would come back without a video, and
   whether any enrolled faces are included. This is a real dry run — the add-on
   runs the restore itself in a read-only transaction — so what it promises is what
   happens (the numbers can differ by a clip or two if clips arrive in between).
   The add-on refuses to restore a file that has not been through this step.
3. **Confirm.** A dialog states how much will be added and that nothing already
   here is overwritten or deleted.
4. **Read the report.** What was added, what was already here, what happened to each
   file, and the verification: every record in the backup was restored or
   deliberately left alone; the clips it added are really in the library (read back
   after the change was committed); and each file written reads back identical to
   what the backup held.

### What a restore does and does not do

A restore **adds** what is missing and deletes nothing. Learned camera history is the
one thing it replaces without being asked (see below). Running it twice changes
nothing the second time.

- A clip whose id is already in the library is left exactly as it is — analysis,
  stars and tags included — and so is everything in the backup that belongs to it,
  so an analysis is never added twice.
- A clip whose video file another record already tracks is skipped rather than
  doubled. The one exception is the stand-in the library scan creates when it
  finds a video with no record (after a reinstall, for everything still in
  `download_path`): if that record has no analysis, star or tag, the real record
  replaces it. The scan takes a clip's time from its file name, read in your
  Home Assistant time zone (names dated before 12 August 2026 are read as UTC,
  which is how they were written then). Clips that 6.2.5 or earlier imported
  with the wrong time are corrected once, at the first start after updating.
- Enrolled faces (matched on name and photo), battery readings and the AI Usage
  reset point are added only where no row with the same identity exists. A Security
  Assistant chat that is already here is left exactly as it is, messages and name
  included; one that is not is added, and a token record already here is not added
  twice.
- The list of already-downloaded clips is merged into the running downloader's
  (written straight away), and the clip manifest gains only the lines it lacks.
- A settings file or reference picture is written only where there is none. Tick
  **Replace settings and pictures that are already here** to use the backup's copy
  instead; that is the one place a restore overwrites anything. Settings are read
  when the add-on starts, so the report tells you to restart it (Settings → Add-ons
  → Blink Clip Downloader → Restart) when one was written.
- The database part is a single transaction: if it fails, it changes nothing, and
  the error says so. Files are written afterwards, one at a time; one failing is
  reported against it and does not stop the others.
- A clip that appears while the restore runs — the downloader fetching it again —
  is left as the add-on wrote it.

#### Learned camera history

The hourly activity baselines, clip-length statistics, scene backgrounds and
vehicle positions are running totals, one per camera. A new install has one for a
camera as soon as it records a single clip, so here the version **built from more
clips wins**: the backup's replaces the one on this install, and one built from as
many or more here is left alone. Daylight and night backgrounds are weighed
separately. The summary and the report say how many records are replaced.

If you swapped a camera for a new one after the backup was made, the old camera's
history can win this way. It is relearned as the new camera records.

**Clips restored without their video.** If the video is not on the device, the clip
comes back as a record only: analysis, stars and tags intact, nothing to play. The
add-on's archiver normally deletes the record of any clip whose video has gone, so
these clips are flagged to be left alone; the flag clears at start-up once the video
is back in `download_path`. If you restore your videos too, restore them **before**
or soon after the backup, to the same paths (the summary says where they were).

**Restore early.** The add-on starts downloading as soon as it is connected to
Blink. A clip it has already downloaded again keeps its own record rather than the
backup's, and does not take the backup's analysis. Restoring while it is waiting for
your Blink verification code, or just after, avoids that.

### Limits

- Restoring a backup stored in Google Drive is not built: download it from Drive
  (drive.google.com), then choose the file on this tab.
- Uploading a backup to Drive reads the file into memory before sending it, as clip
  uploads do; a very large library on a small device is better downloaded.
- A restore needs the free space of the file (an upload is held in the container's
  temporary storage until it is restored, cancelled or an hour passes).
- Restored clip records keep the video paths they had. If this install's
  `download_path` is not the folder the backup names (the summary and the report
  say which), the records still point at the old folder: set `download_path` to
  match, or copy the videos into it, before expecting them to play. The library scan
  at start-up would otherwise add the videos it finds in the new folder as separate
  records.

---

## Home Assistant Integration

### Sensors

The add-on writes these sensors, once at startup and once per poll cycle, so they come
back after Home Assistant or the add-on restarts:

| Entity | State | Key attributes |
|---|---|---|
| `sensor.blink_downloader_status` | Total clips downloaded (lifetime) | `total_downloaded`, `session_downloads`, `used_mb`, `free_gb`, `last_download` |
| `sensor.blink_local_storage` | Percent of the local clip library in use | `basis`, `percent_used`, `clips_used_gb`, `clips_used_mb`, `quota_gb`, `disk_free_gb`, `disk_total_gb` (the disk that holds the download folder, a network share included) |
| `sensor.blink_cloud_storage` | Percent of the cloud backup account in use | `provider`, `configured`, `connected`, `unlimited`, `used_gb`, `drive_files_gb`, `total_gb`, `free_gb`, `pending_uploads`, `failed_uploads`, `uploaded_clips`, `uploads_paused`, `pause_reason` |
| `sensor.blink_camera_health` | Number of cameras and Sync Modules offline or with weak Wi-Fi (see [Camera Health Alerts](#camera-health-alerts)) | `offline`, `weak_wifi`, `sync_modules_offline` |

A fourth, `sensor.blink_usb_storage`, appears only once a Sync Module reports how full its
USB drive is (see [Sync Module Local Storage](#sync-module-local-storage)). Its state is
the percentage used on the fullest drive; `drives` lists each module's percentage and
`full` says whether any drive is reported full. It turns `unknown` while there is no
current reading.

Notes on the two storage sensors:

- They carry a plain 0-100 number in the *state*, so a `numeric_state`
  trigger can watch them directly instead of reaching through an attribute.
- `sensor.blink_local_storage` measures against the storage quota when one is
  set, and against the whole filesystem when it is not — the `basis` attribute
  says which, since "82% full" means something rather different in each case.
- `sensor.blink_cloud_storage` is named for the *role*, not the provider.
  Google Drive is the only backend today; the `provider` attribute names
  whichever is in use, so an automation written now keeps working if you
  switch later.
- `used_gb` on the cloud sensor is the whole account (Gmail and Photos
  included, on a personal Google account); `drive_files_gb` is the part of it
  held by files in Drive. Neither is specifically this add-on's backups —
  Google's API does not break usage down per folder.
- Either can report `unknown` rather than a misleading `0` — cloud storage
  does that when no account is connected, or when the account has unlimited
  storage (`unlimited: true`). A `numeric_state` trigger ignores `unknown`,
  which is the wanted behaviour; `0` would read as "empty" and could clear a
  threshold alert.

### Sensors for the connection and each camera

These let an automation or a dashboard follow a condition, such as "while the
front door is flagged", without reading events.

| Entity | State | Key attributes |
|---|---|---|
| `binary_sensor.blink_downloader_connected` | On while the add-on is signed in to Blink and Blink answers | |
| `sensor.blink_downloader_pending_analyses` | Clips waiting for AI analysis, or being analyzed | |
| `sensor.blink_downloader_failed_analyses` | Clips whose AI analysis failed | |
| `binary_sensor.blink_<camera>_suspicious` | On for a set time after a suspicious clip from that camera | `camera`, `until`, `clip_id`, `severity`, `risk_score`, `confidence`, `event_type`, `summary`, `recorded_at` |
| `sensor.blink_<camera>_last_verdict` | When that camera's latest verdict was reached (timestamp) | `camera`, `clip_id`, `suspicious`, `severity`, `risk_score`, `confidence`, `event_type`, `summary`, `recorded_at` |
| `image.blink_<camera>_last_frame` | The key frame of that camera's latest analyzed clip | |

- `<camera>` is the camera's name in lower case with underscores, so "Front
  Door" is `front_door`. A name with no Latin letters or digits gets
  `camera_` and a short code instead, and two names that come out alike are
  numbered (`_2`).
- The two analysis counts and the sensors of each camera need
  [AI analysis](#ai-video-analysis) and the clip library. A camera appears
  once the add-on has signed in, and follows the camera filter.
- The suspicious sensor turns on for what would send an alert: a suspicious
  verdict at or above the camera's confidence threshold. A new suspicious clip
  starts the time again. Marking that clip **Not a threat**, on the phone or
  in the Library, switches it off early. It is still right after a restart of
  the add-on: it stays on for what is left of the time.
- Renaming a camera in Blink renames its sensors, and a camera removed from
  the account loses them a few minutes later. Automations written against the
  old entity ids need the new ones. The last frame comes back with the next
  analyzed clip.
- **With MQTT set up in Home Assistant** (an MQTT broker and the MQTT
  integration, using the default `homeassistant` discovery prefix), the
  entities are announced by MQTT discovery: they are grouped as one device per
  camera, can be renamed and assigned to areas, and read *unavailable* while
  the add-on is stopped. The add-on publishes through Home Assistant, so it
  needs no broker address or password.
- **Without MQTT** they are written through Home Assistant's API. They work in
  automations and dashboards but are not grouped into devices or editable in
  the UI, there is no last frame image, and they come back within a minute
  after Home Assistant restarts.

No port has to be opened for any of them.

### Events

| Event | Fired | Data |
|---|---|---|
| `blink_clip_downloaded` | Each clip, as it lands on disk | `clip_id`, `camera`, `path`, `timestamp`, `size_bytes`, `duration`, `source` |
| `blink_clip_analyzed` | Each finished automatic AI analysis, suspicious or not | `clip_id`, `camera`, `is_suspicious`, `confidence`, `summary`, `risk_score`, `severity`, `event_type`, `evidence_quality`, `face_recognized`, `assets`, `model`, `path` |
| `blink_camera_battery_low` | A camera transitions to low battery | `camera`, `battery_state`, `battery_level`, `battery_voltage` |

`blink_clip_analyzed` fires for every analysis the automatic queue completes,
not only the suspicious ones — filter on `is_suspicious` (and, if you use the
structured security layer, `risk_score`) in the automation. **Analyze now** and
**Test Analysis** do not fire it. `path` is where the clip's video is saved, the
same path `blink_clip_downloaded` carries. The raw model response and
the full prompt are deliberately left out: every fired event is stored in
Home Assistant's recorder, and neither belongs there. `assets` lists the
assets marked on the [Assets tab](#assets-tab--marking-the-things-you-want-protected)
that the clip's security events were about, by the names you gave them — so
a condition like `{{ 'Mailbox' in trigger.event.data.assets }}` acts on
activity at one asset in particular. It is empty with object detection off,
since the per-asset events need it.

`blink_camera_battery_low` fires on a genuine ok-to-low transition only, not
once per poll while a battery stays low. It is independent of the add-on's own
**Battery Alerts** option — that option controls this add-on's notifications,
while the event is a fact published for your automations to act on however you
like.

```json
{
  "clip_id": "99001",
  "camera": "Front Door",
  "path": "/share/blink-clips/Front_Door/2024-06-15/Front_Door_20240615_083000.mp4",
  "timestamp": "2024-06-15T08:30:00+00:00",
  "size_bytes": 1048576,
  "duration": 5,
  "source": "pir"
}
```

### The Automations tab

Rather than a page of fixed examples with someone else's thresholds baked in,
the tab generates YAML from your own settings:

Automations, scripts and scenes can be **created in Home Assistant directly
from the tab** — a "Create in Home Assistant" button next to the YAML. It
writes through Home Assistant's own configuration API (the same one its UI
editors use), so the result is an ordinary automation/script/scene you can
open and edit in Home Assistant afterwards. Each recipe has a fixed id, so
pressing the button again updates what it made rather than piling up copies.
The tab then tells you the name Home Assistant lists it under, which is what
to look for in Settings → Automations & scenes.

Everything else keeps its Copy and Download buttons, because no API can
create it: blueprints and helpers are WebSocket-only, and `rest_command`,
template sensors and the Generic Camera platform live in
`configuration.yaml`. Those recipes say where the YAML goes instead.

- **Automations** — pick one of nineteen recipes (suspicious clip alerts,
  the same alert but only while nobody is home, storage thresholds, backup
  backlog, a cloud backup that has stopped working, lights on suspicious
  activity, a siren while the alarm is armed, casting a camera view on
  suspicious activity or on every clip, speaker announcements, arming Blink
  when everyone leaves, new-clip and long-clip notifications, low battery, a
  to-do item for a low battery, archiving when storage fills, "nothing has
  downloaded in a while", daily summary), set the threshold/cameras/notify
  service you want, and copy, download, or create it in Home Assistant
  directly.
  The camera pickers list your real cameras.
  The two notification recipes can also attach the camera's snapshot (via
  Home Assistant's own camera proxy, so it reaches your phone wherever it
  is) and open a path you choose when tapped.
- **Scripts & Helpers** — a `rest_command` + script that triggers a download
  cycle from Home Assistant, a cast-to-a-display script and the one that
  takes the display back again, a spoken storage report, a security-alert
  lighting scene, an all-clear scene, an overnight camera-lighting scene, a
  "pause Blink alerts" `input_boolean` (with an automation that un-pauses it
  so a forgotten toggle cannot silently disable your alerts), a script that
  pauses those alerts for a set number of minutes and un-pauses itself,
  `input_datetime` helpers for quiet hours you can edit from a dashboard (set the
  times once after adding them; Home Assistant then keeps them across restarts),
  template sensors that turn the two storage percentages into an
  ok/warning/critical state, a script that arms or disarms the Sync Module
  (so presence or a dashboard button can), one that runs the archiver on
  demand, and one that sends a snapshot of every camera to your phone.
- **Dashboards** — builds a Lovelace view of camera tiles, storage gauges and a
  status card, either from Generic Camera entities (it generates the exact
  snapshot URL per camera) or by embedding this tab's own Security Feed in an
  iframe card. Deliver it either by pasting into a dashboard you already have,
  or as a **YAML dashboard of its own** — it then also generates the
  `lovelace:` block for `configuration.yaml` that registers the dashboard and
  puts it in the sidebar, plus the file to save beside it. It also generates
  the `cast.show_lovelace_view` script that puts that view on a Nest Hub or
  Chromecast, pointed at the dashboard it just generated.
- **Blueprints** — three importable blueprints (suspicious clip alert, storage
  watchdog, camera battery low) for the automations you set up more than once,
  one per phone or threshold.
- **Entities & Events** — the reference tables above, in the UI.
- **Notification Channels** — unchanged: a one-off test send through each
  channel (email, Discord, mobile push, HA persistent notification).

### Camera tiles on a dashboard (and on a Nest Hub)

Home Assistant's Generic Camera integration can poll this add-on's own
snapshot endpoint, which turns each Blink camera into a real `camera.*` entity:

```
http://homeassistant.local:8099/api/security-feed/snapshot/Front%20Door
```

With Direct Access Sign-In on, the URL also carries the add-on's access token
(`...Front%20Door?token=<token>`) — copy it from the Dashboards builder, which
fills it in for you.

Add one Generic Camera per Blink camera (Settings → Devices & services → Add
integration → Generic Camera; leave the stream source empty and turn *off*
"limit refetch to url change"), and the Dashboards builder writes the matching
Lovelace view for you. Home Assistant fetches those images itself, which is why
the tiles also work on a cast display that cannot reach the add-on directly.

Casting a dashboard is Home Assistant's own feature and carries its own
requirement: your Home Assistant has to be reachable over HTTPS (Nabu Casa
Cloud counts).

### Embedding a tab in a dashboard (kiosk mode)

Any tab of this web UI renders without its navigation when loaded with
`?kiosk=1`, which is what makes it usable inside an iframe card:

```
http://homeassistant.local:8099/?kiosk=1&tab=securityfeed
```

An embedded Security Feed shows whatever the Security Feed tab itself is set
to — the same cameras, tiles per row and refresh interval — so change it
there and every embed follows.

`tab` accepts any tab id (`library`, `liveview`, `securityfeed`,
`automations`, `syncmodule`, `status`, `ai`, `usage`, `models`, `security`,
`vehicles`, `biometrics`, `storage`). This route needs no Home Assistant setup
at all, but the *viewing browser* loads the add-on directly — so it needs to
reach that port, and an `http://` add-on embedded in an `https://` dashboard is
blocked by the browser as mixed content. With Direct Access Sign-In on, the
card shows the sign-in page the first time; sign in inside it once and it stays
signed in for 30 days. Use the same host name in the card's URL as the one you
open Home Assistant with (`homeassistant.local` for both, or the same IP
address for both): browsers do not keep a sign-in made inside a card that
comes from a different site, so a mismatch shows the sign-in page every time.

---

## Manual Trigger

Touch the file `/data/trigger_download` to force an immediate poll without waiting
for the next scheduled interval:

```bash
touch /data/trigger_download
```

The add-on checks for this file every 10 seconds and deletes it after triggering.
You can also click **⬇ Sync** in the web UI Library tab.

---

## Accessing Clips Outside the Web UI

Downloaded clips are saved under the `share` folder, accessible via:

- **Media Browser** — Home Assistant UI → Settings → Media.
- **Samba share** — if the Samba add-on is installed, browse to `\\ha\share\blink-clips`.
- **SSH** — `/share/blink-clips/` inside the HA OS container.

---

## Data Files

| Path | Description |
|------|-------------|
| `/data/auth_credentials.json` | Cached Blink auth tokens (do not edit) |
| `/data/blink_hardware_id.txt` | Stable device ID presented to Blink during login (do not edit) |
| `/data/downloaded_clips.json` | Tracker of downloaded clip IDs, the bookmark the next poll asks Blink for clips from, and the clips that are failing to download (kept 7 days) |
| `/data/clip_manifest.json` | Newline-delimited JSON log of the downloaded clips that still exist |
| `/data/postgresql/17/main/` | Bundled PostgreSQL data directory powering the web UI and AI analysis |
| `/data/stats.json` | Latest statistics snapshot |
| `/data/last_digest.json` | Timestamp of the last daily digest |
| `/data/two_fa_code.txt` | Write your 2FA code here when prompted |
| `/data/trigger_download` | Touch to force an immediate poll |
| `/data/camera_configs.json` | Per-camera descriptions, custom prompts, car-camera flags, and car zones set via the web UI |
| `/data/vehicle_settings.json` | Protected-vehicle description set via the Vehicles tab |
| `/data/assistant_settings.json` | The Security Assistant's model and how many days it looks back, set from the gear on its tab (its chats are in the database) |
| `/data/arming_schedules.json` | The Sync Module tab's scheduled arm/disarm list (part of a backup) |
| `/data/arming_schedule_state.json` | What each schedule last did, so a restart does not run one twice (left out of a backup) |
| `/data/vehicle_zone_snapshots/` | One reference frame (JPEG) per camera with a saved car zone — the exact image the zone was drawn on, so the Vehicles tab's preview never silently shows a different, newer frame |
| `/data/moondream_packages/` | The `moondream` Python package itself, installed here via the AI tab's **Install** button so it persists across restarts. The add-on's own packages come first, so what an earlier version installed here cannot replace them |
| `/data/model_cache/` | Downloaded computer-vision models (YOLO, Depth Anything V2, SAM2, facenet-pytorch; the OpenCV face backend's two models are in its `opencv_faces/` subfolder) — see **Disk Space** above |
| `/data/google_drive_settings.json` | Google OAuth client ID/secret and backup policy, set via the Storage tab. Saved readable by the add-on only (mode `0600`) |
| `/data/google_drive_credentials.json` | Cached Google Drive OAuth token, selected backup folder, and whether Google has rejected the sign-in (do not edit). Saved readable by the add-on only (mode `0600`) |
| `/data/web_access.json` | The direct-port sign-ins that are in force (kept as hashes, so the file cannot be used to sign in), and the access token Home Assistant's own calls carry (do not edit; delete it to sign every browser out and replace the token) |

> All `/data/` files are stored inside the add-on's private data directory and are
> automatically removed by the supervisor when the add-on is uninstalled. The
> **Backup & Restore** tab keeps the ones worth keeping — see
> [Backup & Restore](#backup--restore) for which.

---

## Troubleshooting

**Clips are not being downloaded**
- Check the add-on log for authentication errors.
- Verify your Blink credentials are correct.
- Ensure `/share/` is writable (`share:rw` is set in the add-on's volume mapping).

**The Status tab shows "Retrying downloads" or "Downloads given up"**
- *Retrying* is normal after a network blip or a Blink outage and clears on
  its own once the clip downloads. It is tried again at growing intervals,
  never more than an hour apart.
- *Given up* means a clip kept failing to download for over 6 hours.
  Search the add-on log for `Giving up on clip`: each line names the camera
  and when the clip was recorded, so you can find it in the Blink app. It is
  usually a clip Blink deleted, or one whose video Blink never finished
  processing.

**The 2FA code has expired or never arrived**
- Press **Send a new code** in the overlay. See [If nobody enters the code](#if-nobody-enters-the-code).

**2FA loop keeps triggering**
- Your refresh token may have expired. Delete `/data/auth_credentials.json` and restart.

**Storage keeps filling up**
- Lower `retention_days` or `max_storage_gb`.
- With archiving on, set an [archive age limit](#archive-age-limit) on the Storage tab to delete
  old monthly archives. Archiving alone frees no space.
- Add cameras to `camera_filter` to limit which cameras are archived.

**Clips are missing after motion events**
- Increase `post_motion_delay` — Blink can take up to 60 s to upload a clip.
- Enable `watch_ha_events` and add Home Assistant's Blink integration, whose motion sensors the
  add-on watches. The add-on log says how many it found, or warns `No Blink motion sensors found`.

**Web UI shows blank / API errors via HA sidebar**
- The add-on uses HA ingress, which automatically proxies the panel URL. No manual
  port forwarding is needed for the sidebar panel.
- If using direct access (`http://<ha-ip>:8099`), ensure port `8099/tcp` is exposed
  (and `8100/tcp` for HTTPS).

**The browser shows an SSL error (`ERR_SSL_PROTOCOL_ERROR`) on `https://<ha-ip>:8099`**
- Port 8099 is plain HTTP — use `http://<ha-ip>:8099`, or turn on `ssl` and use
  `https://<ha-ip>:8100`. See [HTTPS on the direct port](#https-on-the-direct-port).

**`https://<ha-ip>:8100` will not connect, or the log says `HTTPS is turned on (ssl) but cannot start`**
- The log line says which file is the problem. Both `certfile` and `keyfile`
  are names inside `/ssl`, and the key has to belong to that certificate.
- Port 8100 has to be published (Network section of the add-on), and nothing
  else on the host can be using it — the log says `HTTPS could not start on
  port 8100` if it is taken.

**Port 8099 keeps showing a sign-in page, or Home Assistant's cameras/scripts get "Sign in"**
- Sign in with a Home Assistant user's username and password (not your Blink
  account). "Home Assistant couldn't be reached" means the add-on could not ask
  Supervisor to check it — restart the add-on and try again.
- A Generic Camera or `rest_command` set up before 6.0.8 has no access token:
  copy its URL or YAML from the Automations tab again.
- Or turn off `direct_access_login` to go back to an open port.

**Clips from only one camera are downloading**
- Check `camera_filter` — names must match exactly as shown in the Blink app.

**`/bin/sh: can't open /init: Permission denied` in the add-on log**
- This was a known issue fixed in v2.1.0.  Update the add-on and rebuild/reinstall
  to get the corrected S6-overlay v3 service definition.  If you are already on
  v2.1.0 and still see it, check that the add-on was fully reinstalled (not just
  restarted) so the new container image is in use.

**AI analysis is not running**
- Confirm `ai_analysis_enabled: true` and `enable_library_db: true` in the add-on
  configuration.
- Check the AI tab in the web UI for the provider connection status. Use the
  **Test Analysis** button to confirm end-to-end connectivity.
- If using Ollama, verify `ollama_url` is reachable from the HA host and that the
  model named in `ollama_model` is installed (`ollama pull <model>`).

**Clips fail analysis with "the provider returned an empty response", and the log says an answer was "cut off"**
- The model ran out of its token allowance before it finished its JSON reply
  (OpenAI, Anthropic, Ollama and Hugging Face all report this). The clip is
  marked failed and retried rather than given a verdict guessed from half a
  reply. A model that thinks before it answers can use the whole allowance;
  choose one that answers directly. OpenAI and Anthropic requests give up after
  two minutes, like every other provider.

**Clips fail analysis, and the error says the answer "gave no verdict"**
- The model started a JSON reply that was cut off, or was malformed, before it
  said whether the clip was suspicious. See
  [Answers that are not valid JSON](#answers-that-are-not-valid-json). If it keeps
  happening, choose a model that answers more briefly.

**AI responses contain technical terms like "bounding box" or "normalized"**
- Update to v3.0.1 or later. Prior versions did not suppress internal spatial data
  from user-visible descriptions.

**Moondream Local installs successfully but health-checks as unavailable / analysis
never returns results**
- On-device Moondream inference requires an NVIDIA CUDA or Apple Silicon GPU (the
  `moondream` package no longer supports pure-CPU inference). This applies on both
  amd64 and aarch64 — a Jetson-class aarch64 board with an NVIDIA GPU can work, but a
  typical Raspberry Pi or other GPU-less aarch64 host cannot, the same as a GPU-less
  amd64 host. Check the add-on log for "Failed to load Moondream local model" — if
  the host has no such GPU passed
  through to the container, this is expected; use `moondream_cloud` or `ollama`
  instead.

**AI suspicious-activity alerts are not being sent**
- Check `ai_min_confidence` — if set above 0.0, low-confidence results are stored
  but alerts are suppressed.
- For Discord, verify `discord_webhook_url` is correct and `discord_enabled: true`.
- For email, confirm SMTP credentials and that `smtp_recipients` is populated.
- For mobile app, ensure `mobile_app_target` matches your HA mobile app entity name
  exactly (e.g. `mobile_app_my_phone`).

**Phone alerts arrive without a picture, or tapping one does not open the clip**
- The picture needs Home Assistant's media folder, which the add-on maps from
  6.0.8 on; if you configured `media_dirs` yourself, keep a `local` entry
  pointing at `/media`. The add-on log says "Could not store the alert
  picture" when writing it failed.
- Opening the exact clip needs Home Assistant 2026.2 or later; older versions
  open the Blink Clips panel instead.
- Email and Discord links need an external or internal URL under *Settings →
  System → Network*.

**Tapping Not a threat does nothing**
- The tap reaches the add-on over its Home Assistant WebSocket connection
  (whether or not `watch_ha_events` is on), which opens once Blink sign-in has
  succeeded. The button is only offered to a `mobile_app_*` target. The add-on
  log shows "marked not a threat from a phone alert" for each one it records.

**Anomaly detection is flagging everything as suspicious**
- The anomaly baseline requires approximately 30 events per camera to activate. On a
  new install, allow time for normal activity to be recorded before the scores
  become meaningful.

**AI confidence is always 0% in Discord embeds (Moondream)**
- Update to v2.8.8 or later, which derives a non-zero confidence via keyword matching
  when the model returns 0.0.

**Local-storage clips from the Sync Module USB drive are not downloading**
- Enable `download_local_storage: true` in the add-on configuration.
- Verify that the USB drive is detected by the Sync Module (check the Blink app).
- If the **Sync Module** tab says **Local Storage full**, free up space or format the drive
  in the Blink app.
- No **USB drive % used** figure on the **Sync Module** tab means that Sync Module has not
  reported one. Downloading clips from the drive does not depend on it.
  The add-on fetches the clip list via the Blink cloud API, so internet access is
  required even for "local" storage clips.
