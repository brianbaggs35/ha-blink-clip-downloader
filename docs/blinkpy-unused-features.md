# blinkpy features the add-on does not use yet (BCD-74)

A list to pick from when planning new features. It compares what the add-on calls in
[blinkpy](https://github.com/fronzbot/blinkpy) with what blinkpy 0.26.0 offers (the
newest release when this was written, and the add-on's minimum since BCD-83).

## How this was made, and what it does not prove

- Read from source: the 0.26.0 wheel's `api.py`, `blinkpy.py`, `camera.py`, `sync_module.py`,
  `livestream.py` and `auth.py`, against a search of `blink_downloader/` for each name. "Not
  used" means no call or attribute read anywhere in the package outside tests. The
  0.25.9 to 0.26.0 differences come from comparing the two wheels' function lists.
- **Nothing here was run against a real Blink account.** Blink's cloud API is undocumented
  and the endpoints below were found by blinkpy's authors watching the Blink app, so whether
  a given camera model, firmware, subscription or region answers is unknown until tried. Each
  entry says what is unknown.
- blinkpy marks several of these "not for every model". Treat each as a spike (call it, log
  the reply, look at it) before promising a feature.

## What the add-on uses today

| Area | Used |
| --- | --- |
| Login | `Auth`, OAuth v2 login and 2FA (`send_2fa_code`), saved `login_attributes`, `Blink.start()`, `Blink.refresh()` |
| Topology | `blink.sync`, `blink.cameras`, `BlinkOwl` / `BlinkLotus` (sync-less Mini and newer doorbell) |
| Cameras | `battery_state`, `battery_level`, `battery_voltage`, `wifi_strength`, `online`, `arm` / `async_arm`, `camera_id`, `product_type`, `image_from_cache`, `thumbnail`, `get_thumbnail()`, `init_livestream()` |
| Sync modules | `arm` / `async_arm`, `network_id`, `serial`, `version`, `status`, `online`, `region_id`, `local_storage`, `update_local_storage_manifest()`, the local-storage manifest and `LocalStorageMediaItem.prepare_download()` / `download_video()` |
| Clips | `api.request_clips()` through `clip_list.py` (BCD-83; the BCD-61 workaround is gone), `http_get` / `http_post` |
| Live view | `BlinkLiveStream` through `init_livestream()` and its raw-TCP relay (`start(port=0)`, `.url`, `.stop()`) |

## Not used, in rough order of value

Effort is for the add-on side, assuming the endpoint works. **New in 0.26.0** marks what the
add-on can now use because BCD-83 raised the `blinkpy>=` pin to 0.26.0.

### 1. Sync module USB storage usage (**new in 0.26.0**)

- **blinkpy**: `BlinkSyncModule.update_local_storage_status()` then `local_storage_used`
  (percent of the USB drive in use), `local_storage_full` and `local_storage_status` (also
  carries `sm_backup_enabled`). Endpoint `GET /api/v1/accounts/{account}/networks/{network}/sync_modules/{sync}/local_storage/status`.
- **Today**: the Sync Module tab shows only whether local storage is on (`local_storage`).
- **Feature**: show "USB 83 % used" on the Sync Module tab and add a Home Assistant sensor or
  event when it is nearly full or full, since a full drive silently stops Blink recording to
  it and the add-on's local-storage download then has nothing new to fetch.
- **Catch**: `refresh()` does **not** call it (only the manifest is refreshed), so the add-on
  has to call it itself, at a modest interval. Returns `None` when the sync module, firmware
  or region does not expose it.
- **Effort**: small. **Risk**: low (read only).

### 2. Free the sync module's USB space after a download

- **blinkpy**: `LocalStorageMediaItem.delete_video()` and `download_video_delete()` (prepare,
  download, delete from the sync module).
- **Today**: `_download_local_storage_item` prepares and downloads, and never deletes, so the
  USB drive fills up on its own schedule.
- **Feature**: an opt-in `delete_local_storage_after_download` option, off by default.
- **Catch**: irreversible, and it removes the only copy Blink's own app can show from the USB
  drive. It would have to delete only after the file is verified on disk and recorded, never
  on a failed or partial download, and must be explicit in DOCS. Whether Blink keeps its own
  cloud copy depends on the user's plan. Confirm with Brian before building (it deletes
  user data on a device the add-on does not own).
- **Effort**: small to medium. **Risk**: high, which is why it should be opt-in.

### 3. Camera health fields the add-on already receives but drops

`BlinkCamera.update()` fills these on every refresh, at no extra API cost:

| Attribute | Meaning | Idea |
| --- | --- | --- |
| `temperature` / `temperature_c` / `temperature_calibrated` | camera temperature (the calibrated value costs one extra request per camera per refresh, already being made) | show on the Sync Module tab, alert on freezing or overheating cameras (a cold battery explains short life) |
| `sync_signal_strength` | camera to sync module link quality (`lfr`) | show next to Wi-Fi, since weak lfr is the usual reason for missed clips |
| `battery_check_time` | when Blink last measured the battery | stop alerting on a stale reading |
| `last_record` / `motion_detected` | recent motion per camera | cheap "last seen" column |
| `serial`, `version` (camera firmware), `status` | identity and firmware per camera | show firmware, flag cameras on old firmware |

- **Effort**: small (extend `get_sync_module_snapshot`, the Sync Module tab and `ha_entities.py`).
  Anything exposed as a Home Assistant sensor becomes a user-facing contract (see CLAUDE.md,
  `ha_entities.py`).
- **Catch**: `ONLINE` / `status` strings are mapped by blinkpy and unknown values log an error
  there, so keep reading `online` rather than `status`.

### 4. Account notification switches

- **blinkpy**: `Blink.get_status()` and `Blink.set_status({"motion": False, ...})`, wrapping
  `GET/POST /api/v1/accounts/{account}/notifications/configuration`.
- **Feature**: a card that shows and edits which of the Blink app's own push notifications are
  on (motion, low battery, camera offline and so on). Useful for people who now get alerts from
  this add-on and the Blink app both.
- **Catch**: the key names are whatever Blink returns; there is no documented list, so the
  card has to render what comes back rather than a fixed set. Changing them affects the user's
  phone, outside this add-on, so every write needs a clear confirmation.
- **Effort**: medium. **Risk**: medium.

### 5. Night vision (illuminator) setting

- **blinkpy**: `await camera.night_vision` (property that makes a request) and
  `await camera.async_set_night_vision("on" | "off" | "auto")`, through
  `request_get_config` / `request_update_config`.
- **Feature**: per-camera night-vision mode on the Sync Module tab or a script for Home
  Assistant, which pairs with the add-on's night-time analysis.
- **Catch**: only implemented for `owl` (Mini) and `catalina` (Outdoor 4 / Indoor 4) product
  types; any other returns `None`. Changing it alters recorded footage and so what the AI sees.
- **Effort**: medium. **Risk**: low to medium.

### 6. Floodlight and "record now" / "snap now"

- **blinkpy**: `camera.async_set_floodlight(True)` (wired floodlight camera, `superior`
  product type); `camera.record()` (`request_new_video`); `camera.snap_picture()`
  (`request_new_image`).
- **Feature**: a "Record clip now" button and Home Assistant script, floodlight on/off as a
  scripted response to a suspicious verdict.
- **Catch**: deliberately not used for snapshots today (`snap_picture` costs a request to Blink
  and wakes the camera; the Security Feed was built to avoid it, see CLAUDE.md). A manual
  record also uses battery. The floodlight call returns `None` while any camera on the network
  is recording (Blink code 307), so a "turn on when suspicious" automation will sometimes
  silently not fire.
- **Effort**: small each. **Risk**: medium (acts on the physical world).

### 7. Live view session details (**new in 0.26.0**)

- **blinkpy**: `camera.get_liveview_info()` returns a `LiveViewSessionInfo` (session duration,
  continue interval and warning, extended duration, multi-client flag, polling interval);
  `camera.liveview()` is an async context manager; `BlinkLiveStream.iter_mpegts()` yields the
  MPEG-TS bytes directly.
- **Today**: `live_view.py` uses `init_livestream()`, a localhost TCP socket and ffmpeg, and has
  its own idle timeout and hard cap, including a work-around for `recv()` (see its docstring).
- **Opportunity**: `iter_mpegts()` could replace the raw socket and ffmpeg's `tcp://` input
  with a pipe, removing a port and a class of "socket closed" races; `LiveViewSessionInfo`
  would let the UI show Blink's own session length instead of the add-on's guess.
- **Catch**: changing the live-view bridge is the riskiest item here. It can only be proven
  against a real camera stream, which the test suite cannot do. A spike, not a feature.
- **Effort**: medium to large. **Risk**: high.

### 8. Doorbell configuration (**new in 0.26.0**)

- **blinkpy**: `api.request_doorbell_config()`, used by `BlinkDoorbell.get_sensor_info()`; it
  fills `wifi_strength`, `temperature` and the battery voltage of a doorbell from
  `GET .../doorbells/{id}/config`. The add-on gets this automatically on 0.26.0.
- **Opportunity**: the raw reply likely holds more (chime, quiet hours, motion zones). Log one
  real reply from a doorbell owner before deciding anything.
- **Effort**: unknown until a reply is seen.

### 9. Clip list metadata the add-on discards

The media list entries carry `watched`, `type`, `source`, `device_name`, `network_name`,
`thumbnail`, `time_zone`, `partial`, `clip_length_ms` and more, of which the add-on keeps a
subset. `Blink.download_videos(skip_watched=True)` exists upstream but not here, since the
add-on has its own tracker. Reading `watched` could mark clips as already viewed in the Blink
app. This is a small enrichment, not a feature by itself.

- `blinkpy.api.request_clips(blink, time, pagination_key)` (**new in 0.26.0**) is what the
  add-on now reads the list through (BCD-83), so the extra fields are already in each entry
  it receives; they are only not used.

### 10. Smaller or niche calls

| blinkpy call | What it returns | Why it is low value here |
| --- | --- | --- |
| `request_video_count` | total clips on Blink's cloud | a cloud-quota gauge; the add-on already manages its own library |
| `request_user` | account profile (email, region, tier) | personal data; the add-on has no use for it |
| `request_networks`, `request_homescreen` | raw topology | blinkpy already reads them for `start()`; the add-on's own topology rebuild uses blinkpy's |
| `request_network_update`, `request_command_status`, `request_command_done` | command plumbing | internal to blinkpy |
| `request_sync_events` / `sync.get_events()` | the sync module's own event list | superseded by the clip list; could give event types (motion vs doorbell press) |
| `camera.recent_clips`, `save_recent_clips()`, `video_to_file()` | blinkpy's own clip download | the add-on's downloader replaces them with retries, quotas and atomic renames |
| `request_logout` | invalidates the session | could be called on add-on stop; today the token just ages out |
| `request_camera_usage` | camera usage (noisy) | blinkpy already calls it and the add-on silences its log line (`__main__.py`) |

## Suggested order, if Brian wants to pick

1. **#1 (USB usage)** and **#3 (temperature, signal, firmware)**: read-only, cheap, and each
   explains a real failure mode (full USB, weak link, cold battery).
2. **#9**, now that the add-on reads the list through `request_clips` (BCD-83).
3. **#4 and #5** as one "camera settings" spike once someone can try them on real hardware.
4. **#6, #2** only as explicit opt-in features, after a decision on safety.
5. **#7 and #8** as spikes against a real camera, never as a refactor first.

Nothing above changes the add-on; this file only records what is available. Re-check against
blinkpy's changelog when the pin moves.
