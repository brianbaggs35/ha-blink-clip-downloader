# Changelog

## 6.3.1

## 6.3.0

### Bug fixes

- BCD-8: You can now choose how many frames clips over 30 seconds send to the AI, separately from shorter ones (`ai_max_frames_long_clips`, **Max Frames per Long Clip**). `0`, the default, keeps the old behaviour of twice `ai_max_frames`, so nothing changes until you set it. More frames cost more; the log at start-up and the **Current Provider** card on the AI Usage tab show how many each length sends.

- BCD-8: Removed the `openai_escalation_model` option, deprecated since 5.0.0. If you still have it saved, you do not need to do anything: the add-on turns it into **Enable Tier-2 Escalation**, **AI Escalation Provider** and **AI Escalation Model** when it starts, and takes the old option out of your saved configuration. Escalation settings you had already turned on are left as they are.

- BCD-11: the Storage tab's archived clips can now be shown 100 or 200 to a page as well as 50, from a list beside the page numbers in any archive holding more than 50 clips.

- BCD-13: added limits for Google Drive backups, on a new Backup Cleanup card on the Storage tab: delete backups older than a number of days, and set a size limit that either pauses uploads (deleting nothing) or deletes the oldest backups. Both are off until you set them. They apply only to the clips the add-on uploaded to your backup folder, a starred clip's backup is never deleted, deleted files go to Google Drive's trash, and you are told how many would go before rules that delete anything are saved.

- BCD-149: A network drop or a Blink outage no longer deletes the saved Blink sign-in or gets reported as a wrong password. The add-on keeps the session, retries by itself (from 1 minute up to every 10 minutes) and no longer needs a restart or a new 2FA code afterwards. The saved sign-in is cleared only when Blink turns it down.

- BCD-150: fixed retention deleting every old `.mp4` and `.jpg` under `download_path`, including videos and photos the add-on never downloaded. It now deletes only the add-on's own clips and thumbnails, and leaves your other folders alone. A clip's age is now counted from when it was recorded instead of from the file's date, so copied or restored clips that are older than `retention_days` are deleted at the next check. A system folder or relative path as `download_path` is now refused (`/share/blink-clips` is used instead), and a whole share such as `/share` or `/media` logs a warning.

- BCD-151: fixed `watch_ha_events` doing nothing on current Home Assistant installs. The add-on only recognised motion sensors named `binary_sensor.blink_<camera>_motion`, while Home Assistant's Blink integration now names them after the camera (`binary_sensor.front_door_motion`), so motion never started a fast poll. It now asks Home Assistant which motion sensors the Blink integration made, so renamed ones work too and sensors from other integrations are ignored; the old naming still works. The log says at start-up how many were found, and warns if there are none.

- BCD-152: a full storage limit now pauses only downloading. The daily digest, the Home Assistant sensors and everything else carry on, and instead of a notification on every poll there is one **Storage Full** notice, sent even with `notify_ha` off, which says how much of the folder is clips and how much is monthly archives and is dismissed once there is room again.

- BCD-153: Cleanup now leaves clips you care about alone: `retention_days` never deletes a starred clip or one still waiting for its Google Drive upload, and the new `retention_keep_suspicious` option keeps suspicious clips too. A new `storage_full_action` option can delete the oldest unprotected clips to make room at `max_storage_gb`; it is off unless you turn it on, and the Storage tab shows what is protected.

- BCD-154: fixed a failed Moondream request being saved as an all clear. When Moondream could not look at a frame (a rejected key, a rate limit, a server error, a timeout or an unreadable reply) the clip could be stored as reviewed with "No person detected". The analysis now fails and is retried, with the reason under Failed Analyses, unless another frame of the clip already showed something suspicious. This applies to Moondream Cloud and Moondream Local.

- BCD-155: fixed a clip that no picture could be read from being saved as reviewed and not suspicious. An empty, damaged or partly downloaded video, or a failing ffmpeg, now counts as a failed analysis: it is retried, then listed under Failed Analyses with the reason, and Analyze Now and Test Analysis show that reason.

- BCD-156: Failed AI analyses can now be retried. The AI tab's Failed Analyses list has Retry on each row and Retry All, which queue the clips again with their retries unused, and say when a clip's video is no longer on disk. A clip analyzed with Analyze Now also leaves the list and its count.

- BCD-157: fixed false suspicious alerts when a model's answer was not clean JSON. An answer such as "not suspicious" or "no signs of theft" no longer counts the words it denies, a `suspicious` value in a cut-off or incomplete JSON reply is now read, a verdict without a description is accepted, and a JSON reply with no readable verdict marks the clip failed instead of guessing one.

- BCD-158: a failed Blink sign-in and a pending 2FA code are now reported with `notify_ha` off (its default), which silenced them before. Each raises one Home Assistant notification that is removed once the problem ends, and also goes out on the mobile, email and Discord alert channels you have turned on. `/health` now reports the sign-in state and the age of the last poll, and the add-on's Watchdog switch can restart it if the poll loop is stuck (never for being signed out or a Blink outage). The log no longer says the daily digest was sent when it was not.

- BCD-159: A power cut, a restart or a full disk while something was being saved could leave a settings file empty or cut short, losing camera prompts and car zones, marked assets, camera rename history or the ID Blink knows this install by. Every such file is now written beside the old one and only then put in its place, so a save that fails leaves the old one as it was. The saved Blink sign-in is also readable by the add-on only now.

- BCD-160: Clips re-imported from the download folder (after a reinstall, for example) now keep their real time. The file name carries local time but was read as UTC, so each clip was off by your UTC offset and could land on the wrong day. Clips already imported that way are corrected once, at the first start after updating.

- BCD-161: The `blink_clip_analyzed` event now carries the clip's file path in `path`. It was always empty for clips analyzed by the automatic queue, so an automation that attached or copied the clip got nothing.

- BCD-162: AI Usage now counts every request made for a clip. With the `sequential` frame strategy, and with a second-opinion model whose answer could not be used, only part of what the provider charged was recorded, so tokens and estimated cost read low.

- BCD-163: Sorting the Library by camera, size or duration could show some clips twice and never show others while loading more pages. Searching or filtering by tag also treated `%` and `_` as wildcards, and a tag containing a quote, a backslash or an accented letter matched nothing.

- BCD-164: A time option typed without its leading zero now works: a download window from `7:00` to `9:00` downloaded nothing, and `7:00` to `22:00` ignored the start time. A value that is not a time is now named in the log at start-up and treated as not set.

- BCD-165: The "never seen at this hour" check now works: a clip is scored against what its camera saw before it, not against itself, so a first-ever visit at an unusual hour is treated as unusual (including by routine door use). Activity hours are now your local ones, so a routine stays put when the clocks change.

- BCD-166: Clinking or clattering glass no longer counts as breaking glass. The audio model's general "Glass" and "Smash, crash" sounds now raise the critical event only when the same clip also has another breaking sound, such as "Shatter" or "Breaking"; "Shatter" still raises it on its own.

- BCD-167: Clips downloaded from a Sync Module's USB drive now follow the camera filter, time window, minimum duration and `max_clips_per_poll` settings, like cloud clips. A drive clip that keeps failing is retried less and less often and no longer holds up the others. `motion_only` still cannot apply to drive clips, because the drive does not say what triggered them.

- BCD-168: a failing housekeeping step, such as archiving to a network share that is offline, no longer stops that poll from downloading clips or running the other steps. The log names the step, and repeats it at most once an hour. Retention waits when an archiving run fails, if clips were to be archived before they expire.

- BCD-169: The `media_server_port` option no longer changes the port the web server listens on, because any value but 8099 left the sidebar panel and the direct port with nothing behind them. It is deprecated: the web UI always listens on 8099, a saved value is ignored with a warning, and the host port is changed under **Network** on the add-on's Configuration tab.

- BCD-170: fixed clicking a day on the Status tab's activity chart opening the wrong clips. The chart counts each day in Home Assistant's time zone, but the Library was asked for that date in UTC, so clips near midnight were missing or came from the next day, and **Load more** then listed clips from any date. The day is now part of the Library's filters: it shows as a chip above the grid, stays while you load more, sort or filter, and removing the chip returns to all dates. Days on either side of a clock change are counted correctly too, and the chart's oldest day is now a whole day instead of only the part within the last seven times 24 hours.

- BCD-171: Bulk download and bulk delete in the Library now report what really happened. A ZIP used to
  stop at 25 clips without saying, drop archived clips, and keep only one of several clips that
  shared a file name; a bulk delete said every clip was deleted even when some were not.

- BCD-172: closed three small privacy leaks. Clips and pictures are no longer marked as cacheable by a proxy or CDN in front of Home Assistant, a failed `webhook_url` call logs only the server's address instead of the full URL with its secret, and deleting an archived clip or its monthly archive now also deletes the copy made to play it.

- BCD-173: fixed Home Assistant backups copying the clip database while it was being written to, which could restore to a library that does not open. The add-on is now stopped while its data is copied and started again afterwards, and clips recorded meanwhile are downloaded once it is back. Downloaded models and unpacked archive copies are left out, so backups are smaller. A backup made with an earlier version may not restore to a working library, so make a new one after updating.

- BCD-173: fixed stopping the add-on, which stopped the database at the same time as the app and could leave it to be killed and recovered at the next start: the app now stops first and the database is then shut down cleanly. A first start that was interrupted before the database was fully set up is now repaired at the next start.

- BCD-174: archived clips are now stored in their ZIP without compression, which only cost CPU on video, and the
  settings and pages that said archiving saves space no longer do. Existing archives keep working.

- BCD-175: checking for new clips no longer walk the whole download folder, which made a large library slow on an SD card or a network share. The folder's size is now kept as a running total, counted again once an hour, so each check is much faster. A file you add or delete by hand is noticed within an hour, or within five minutes while the folder is at its storage limit.

- BCD-176: The web page loads faster, most noticeably on a phone away from home: each tab is downloaded only when you first open it and the video player follows once your clips are showing (the first visit downloads about a third as much before the page appears), your browser keeps those files until an update, and a page that is out of sight stops polling the add-on. If the add-on is updated while the page is open, a tab that can no longer be loaded offers to reload the page.

- BCD-177: When clips are waiting for AI analysis, the newest recording now goes first instead of the oldest, so an alert about something happening now no longer waits behind a backlog; older clips still get turns, the AI tab says how old the longest-waiting one is, a late alert says how many hours later the clip was analyzed, and the Suspicious Activity Feed lists and filters clips by when they were recorded

- BCD-178: suspicious-activity alerts that fail to send are no longer lost. Each channel keeps the alert and tries again (after 30 seconds, 2 minutes, then every 10 minutes, for about 2 hours), including after a restart, without holding up the other channels. Problems that trying again cannot fix, such as a deleted Discord webhook or a refused mail login, are not retried. The Automations tab shows each channel's last problem, and a channel that keeps failing raises one Home Assistant notification.

- BCD-179: One alert per incident: suspicious clips recorded close together, on any camera, now share one alert that updates quietly and sounds again only if the incident becomes more severe. Security Events gains an **Incidents** view that plays them in order. On by default; change or switch off on the **Settings** tab.

- BCD-180: The Library search now finds clips by what the AI saw, not just by camera name: the description from each clip's latest analysis, detected objects, security events and tags, so `white van` or `package` finds them without scrolling through days of clips. Several words must all match, quotes match a phrase, and each result shows the matching words marked. A new **Relevance** sort puts the best match first, and while a date range limits a search the page says so and offers to search all time. It runs in the add-on's own database with no AI request. The first start after updating adds existing clips to the search index.

- BCD-181: added Home Assistant sensors, so automations and dashboards can follow what is going on without reading events: whether the add-on is connected to Blink, how many clips are waiting for or have failed AI analysis, and for each camera `binary_sensor.blink_<camera>_suspicious` (on for `ha_suspicious_minutes`, 10 by default, after a suspicious clip, and off early when it is marked Not a threat), `sensor.blink_<camera>_last_verdict` and, with MQTT set up in Home Assistant, `image.blink_<camera>_last_frame`. No port has to be opened. Recognized people's names are left out of their attributes unless `ha_entity_names` is on, and `ha_camera_entities` turns the per-camera ones off. The Automations tab has three new automations (lights on while a camera is flagged, connection to Blink lost, clips failing analysis), a dashboard option for these sensors and their rows in Entities & Events. Existing entity and event names are unchanged.

- BCD-182: Selected clips can now be exported as an evidence package for the police or an insurer: one ZIP with the original video files, a still from each, a report that opens offline (timeline, local time and UTC, security events, your notes) and SHA-256 checksums for every file. AI descriptions and household members' names are left out unless you tick them, and face photos are never included. The Library's bulk action bar also wraps onto more rows on a phone instead of cutting off its button labels.

- BCD-183: The AI Usage tab has a monthly budget for paid AI providers: a bar shows what has been used, you are warned at 80% and 100%, and you can choose to pause automatic analysis once it is used up.

- BCD-186: fixed the start-up library scan adding every `.mp4` under `download_path` to the library, after which archiving could move unrelated videos into its ZIPs. Only files laid out the way the add-on writes clips are added now. Entries for other videos that were added before stay in the library, but their files are no longer archived or given thumbnails.

- BCD-187: When Blink failed just after accepting a 2FA code, the add-on said the code was wrong and lost the new sign-in, so another code was needed later. It now keeps the sign-in, says Blink can't be reached, and connects by itself. A code that could not be checked is no longer called incorrect.

- BCD-188: fixed a clip being cleared although some of its frames got no answer under the `sequential` frame strategy. If a request for one frame failed, or its answer was cut off before the verdict, the verdict came from the other frames and the clip could be stored as not suspicious although part of it was never looked at. The analysis now fails and is retried, with the reason under Failed Analyses, unless another frame already showed something suspicious. This applies to every AI provider.

- BCD-189: fixed clips that were never analyzed or announced when a step after their download failed (the database restarting, a full disk, or the Sync Module USB download raising). The add-on now keeps each downloaded clip on a to-do list until it is in the library and queued, and finishes what is left on the next poll, without announcing anything twice.

- BCD-190: A `filename_format` that names clips alike, such as `{camera}_{date}`, downloads every clip again: a clip whose name belongs to another one has its Blink ID added to the file name, where it was skipped and marked downloaded. The documentation now says `{timestamp}` is local time, not UTC.

- BCD-191: fixed a power cut, restart or update during archiving being able to remove a whole month of archived clips from the Library. A monthly ZIP left half-written is now put back as it was at the next start, and the clip being added is archived again. A ZIP that cannot be opened for any other reason is no longer treated as empty: it is left where it is with the Library records of its clips, Home Assistant is told, and new clips for that month go into a numbered ZIP beside it.

- BCD-192: When more than five clips arrived in one poll, the older ones were never analyzed, even if they were only minutes old. Every clip recorded in the last hour (plus one poll interval) is now analyzed; only an older backlog is limited to the five newest per batch, and the AI tab says how many clips that left out.

- BCD-193: A network outage or a temporary Google Drive error no longer marks queued uploads as failed. They stay queued and upload by themselves once Drive can be reached again, and a clip that cannot be uploaded is now announced in a notification.

- BCD-194: A Blink verification code that nobody entered no longer makes the add-on sign in again every 11 minutes, sending a new code each time, all day. It now sends a second code after 10 minutes and a third an hour later, then no more. The 2FA popup stays open, so a code you type is still tried at once, and it has a new **Send a new code** button for when you want another.

- BCD-195: you are now told when AI analysis stops working, for example after an expired API key, a provider outage or an empty balance. Before, clips just waited or showed as failed on the AI tab and suspicious-activity alerts stopped without a word. After `ai_outage_alert_minutes` (60 by default, 0 turns it off) one notice goes to Home Assistant and your alert channels, and another once clips are being analyzed again. Time outside the analysis schedule does not count.

- BCD-196: The daily digest now covers everything since the previous one, so an 8 AM digest no longer leaves out yesterday's clips. It also reports how many clips were flagged suspicious, and its library total counts archived clips like the size beside it does.

- BCD-198: One night's visit no longer makes that hour look normal for a camera. The activity anomaly score now treats an hour as very rare until the camera has seen it on three different days, however many clips it holds, so later clips of the same unusual visit still count as unusual and routine door use stays off for them. An install upgraded from an earlier release keeps what it has already learned.

- BCD-199: Deleting the last clip of a monthly archive now deletes its ZIP, which used to stay on disk, hidden, and count toward the storage limit. ZIPs left like that by earlier releases now show on the Storage tab as "No clips in the library", where you can delete them; the add-on never deletes those on its own, and no longer adds new clips to them.

- BCD-200: a full Google Drive is now reported with `notify_ha` off (its default), which silenced it before while backups stayed paused. It raises one Home Assistant notification, also goes out on the mobile, email and Discord alert channels you have turned on, and is removed once you press Resume Uploads or disconnect Drive.

- BCD-201: An alarm clock no longer counts as an alarm. Audio Analysis now treats it as a hint only, so it adds no risk points and no "alarm or siren heard" row on the Security Events tab, including when the audio model also labels the same ringing with its general "Alarm" sound. Car alarms, fire alarms, smoke detectors and sirens work as before.

- BCD-203: In the clip window, the buttons of a closed **AI Analysis** panel can no longer be reached with the Tab key or a screen reader. A face report pressed there was sent without a name, even with several people enrolled, and nothing asked who it was about.

- BCD-206: **Restoring a backup brings back what your cameras had learned**: if this install had already recorded even one clip from a camera, Restore skipped the backup's activity baselines, clip lengths, scene background and vehicle position for it. It now keeps whichever was built from more clips, and the summary says how many records are replaced.

- BCD-207: In Live View, switching to a camera that fails to start no longer leaves a black player with a Stop button. The tab goes back to the camera picker, or keeps showing the stream you were watching when the request never reached the add-on.

- BCD-208: With Ollama or Ollama Cloud, reaching a usage or rate limit (HTTP 429) or running out of usage credit (HTTP 402) no longer marks queued clips as failed. They stay queued with their retries unused, as with the other AI providers, and are analyzed once the limit resets or the account is topped up. Clips already marked failed this way can be put back with **Retry All** on the AI tab.

- BCD-209: A Sync Module whose USB drive is full is no longer skipped without a word. The Sync Module tab shows **Local Storage full** with a warning, the log warns once, and the clips already on the drive are still asked for and downloaded if Blink allows it (not tried with a real full drive).

- BCD-212: A clip analyzed one frame at a time (the `sequential` frame strategy, a one-image Replicate model, or Moondream) is now flagged when one frame's answer is plain text that reports suspicious activity, even if the other frames are clear. That answer was thrown away before.

- BCD-213: stopped Replicate models that take one image per request (Claude) from clearing a clip when one frame got an empty or cut-off answer. The analysis now fails and is retried, with the reason shown in the AI tab's Failed Analyses list, unless another frame has already shown something suspicious.

- BCD-214: fixed clips that an earlier version saved as not suspicious without having read a single frame ("No frames could be extracted") still counting as checked and clear. The first start after upgrading removes those verdicts and lists the clips under Failed Analyses on the AI tab, where Retry or Retry All analyzes them; nothing is analyzed or alerted on until you do. Archived clips and clips whose video is missing are not listed.

- BCD-215: added how full the Sync Module's USB drive is: a percentage on the **Sync Module** tab, a `sensor.blink_usb_storage` sensor in Home Assistant, and one Home Assistant notification when a drive reaches 90% full or is reported full. It only reads from the Sync Module. Blink does not document the reading and it has only been seen on a Sync Module 2; a Sync Module that does not report it shows none of this and works as before.

- BCD-217: An AI analysis that fails after the provider has charged for it now counts: its tokens show on the AI Usage tab on their own "(failed attempts)" rows and count toward the monthly AI budget, for every retry too. Before, neither recorded them, so both read low. With a one-image Replicate model, the frames already answered are also counted when another frame's request fails.

- BCD-218: The Sync Module tab no longer shows a Blink Mini or doorbell with no Sync Module as Offline when it is enabled: it now shows what Blink reports for the device itself, and says "Status unknown" where Blink does not say.

- BCD-220: Fixed duplicate date folders in Google Drive once the backup folder held more than 200 of them. Every page of folders is now read, so the Storage tab's folder browser lists them all too, and no folder is made when the listing cannot be read. Folders already duplicated are left as they are; you can merge them in Drive.

- BCD-221: Deleting an archive no longer trashes the Google Drive date and camera folders its backups were in. The add-on only sees files it made, so a folder holding files you put there yourself looked empty to it. The backups are still moved to Drive's trash; empty folders now stay, and you can delete them in Drive.

- BCD-222: Deleting a clip, by hand, by retention or by the storage limit, no longer lowers the tokens, estimated cost and analysis counts on the AI Usage tab. What was spent now stays until Clear Stats. Usage of clips deleted before this update cannot be recovered.

- BCD-223: installs still set to a deprecated YOLO11 object-detection or pose model now use the YOLO26 model of the same size, downloaded once on first use. The saved option is not rewritten; choose the YOLO26 model on the Configuration page to stop the start-up warning. If the new model cannot be downloaded and the YOLO11 file is already on the device, it keeps running until the next restart. The start-up warning about the pose model now also appears when object detection runs on Hugging Face.

- BCD-224: fixed a clip being cleared as a household member's when the recognized face was seen at one moment and someone else turned up alone at another, or when object detection failed and so counted nobody. Everyone seen now needs a recognized face in the same stretch of the clip. This is on by default and can leave more of your own household's clips flagged than before; turn off "Check who is there at each moment" in the Biometrics tab's Detection settings to go back.

- BCD-225: When Blink asked for a second verification code while the web panel was still open, the Verify button stayed disabled until the page was reloaded.

- BCD-226: Fixed a flaky end-to-end test of the AI tab's Test Analysis button, which failed the Home Assistant integration check when the first analysis of a run took more than five seconds.

- BCD-228: Google Drive Backup Cleanup now keeps the backups of suspicious clips when Keep Suspicious Clips is on, as it already keeps the backups of starred ones.

- BCD-231: Deleting a whole monthly archive on the Storage tab now also removes the clips' thumbnails, so no frame of the deleted footage is left in the clip folder.

- BCD-232: With Moondream (Cloud or Local), a frame whose answer was cut off before any verdict no longer counts as checked. A clear answer on another frame could store the clip as not suspicious; the analysis now fails and is retried, and a suspicious frame is still reported.

- BCD-233: With two-tier escalation on a camera that views a protected car or marked asset, a second opinion written in plain text (or in JSON cut off after its verdict) that reports suspicious activity now flags the clip; it was ignored before. On other cameras, a first answer in plain text that reports suspicious activity is now sent for a second opinion like any other suspicious one.

- BCD-234: Retention no longer deletes a clip that could not be added to its monthly ZIP, for example because the archive disk was full. It is kept until it has been archived, and the other expired clips are deleted as before.

- BCD-236: With two-tier escalation on, a second opinion that gave no verdict, such as an empty JSON object or an error
  reported as JSON, cleared a clip the first model had flagged (on cameras that view no protected car or
  marked asset). The first model's verdict is now kept.

- BCD-237: With Moondream, a frame showing only another vehicle beside the protected one no longer raises an alert when the answer was cut off after saying it was suspicious. Such a frame is never flagged when the answer is complete, and the same now applies to a cut-off one.

- BCD-238: clips archived with **Run Archiving Now** are now queued for Google Drive, like those the add-on archives
  by itself. Before, they were not backed up unless you pressed **Back Up Existing Clips Now**.

- BCD-239: fixed the archive age limit being saved in a way a power cut could leave empty, which would have meant keeping archives for ever.

- BCD-240: An AI reply that gives no verdict, such as an empty JSON object or an error message, is no longer saved as a clear (not suspicious) clip. The analysis fails and is retried, as for any other failed answer. A model that always replies under its own field names now shows its clips as failed instead of clear.

- BCD-241: An AI reply that says `"suspicious": "yes"` now flags the clip. It was read as not suspicious.

- BCD-242: fixed Live View showing nothing when you left the tab while a camera was starting, came back and picked it again: the page you had left stopped the stream you were now waiting for.

- BCD-243: fixed Live View after a stream ended or failed: the page asked the add-on for its status twice a second for up to 20 seconds, then removed the message saying why. It now stops asking, keeps the reason on screen until you pick a camera again, and no longer calls a stream Blink simply finished an unexpected failure.

- BCD-244: fixed Live View taking up to 15 seconds to notice that Blink had ended or dropped a stream (a frozen picture, or "Starting live view…" that kept spinning), and leaving the live view open on Blink's side when its relay could not be reached, which could make Blink refuse the next one.

- BCD-245: Live View now asks Blink again when a live view request is refused (for example because Blink is busy) or gets no answer, so a camera fails to come up less often, and the message that is shown if it still fails says what may be wrong

- BCD-251: fixed hard-to-read text in both themes: green and amber status text and the red buttons (Disarm Entire System, Clear Stats, confirm dialogs) in light mode, and grey labels, the selected camera, links and the Security Assistant's question bubbles in dark mode, were fainter than the usual 4.5:1 contrast minimum.

- BCD-252: fixed screens that broke on a phone: the Security Assistant was unusable with the phone turned sideways, Live View's camera choices ran off a narrow screen, and the clip viewer listed keyboard shortcuts on touch screens with no keyboard.

- BCD-253: Every tab now has the same heading size, position and introduction style. On a phone, a long introduction is cut to three lines with a **Show more** button, so the page's controls are on the first screen.

- BCD-254: On a phone, the three rows of unnamed icons at the top are now one bar with the current tab's name, Refresh, Sync and a menu button. The menu lists every tab by name, with the cameras and the other buttons, so no tab is hidden off the side of the screen.

- BCD-255: An AI reply that describes the clip in JSON but gives no yes or no verdict is no longer saved as clear (not suspicious). It flags the clip if the description uses a suspicious keyword, and otherwise the analysis fails and is retried.

- BCD-256: An arm or disarm that was refused or cancelled left its switch showing the wrong state, for example on while the system was disarmed. The Sync Module, schedule and "Approved for alert bypass" switches now always go back to the real state.

- BCD-257: The Live View tab no longer keeps showing "Live view playback failed" after you press Stop.

- BCD-258: light or dark now follows Home Assistant. Inside Home Assistant the add-on takes the look Home Assistant is showing and changes with it, and on the direct port it follows the phone or computer, so a light setup sees a light add-on after this update. A theme picked with the light/dark button is kept, and pressing the button back to the surrounding look starts following it again.

- BCD-259: New **Settings** tab with rules for suspicious-activity alerts: quiet hours, only when nobody is home, a minimum severity and timed mutes (also from a button on the phone alert), for all cameras or one at a time. All are off until turned on and critical alerts get through by default.

- BCD-260: added charts to the AI Usage tab: analyses per day for each camera, what each model accounts for, the cost per day over the last 14 days, and small trend lines on the headline figures.

- BCD-261: The menu is grouped into Watch, Security, System, Artificial Intelligence and Storage, with Settings below them. Select a heading to close or open its section; your browser remembers it. The icon-only menu still shows every link, with its name when you point at it.

- BCD-262: The add-on now opens on a new Dashboard, the first link in the menu. It shows today's clips, what needs a look (flagged clips, offline cameras, weak Wi-Fi and low batteries), a ring of today's verdicts, activity by hour and every camera's state.

- BCD-263: Added an Insights page under System: how much of the set-up is done, the people, vehicle, assets and AI model at a glance, and per-camera switches for AI analysis and watching the car.

- BCD-264: The camera list has moved from the menu to the Library page: choose a camera from the list beside the search box, with each camera's clip count. On a phone it is inside Search & Filters, and the chosen camera is shown above the clips.

- BCD-265: The Blink two-factor code is now typed into six boxes, one per digit. A phone still shows its number keypad, and a pasted or suggested code fills all six at once, also when it is written with a space.

- BCD-270: Pressing F in the clip player straight after going fullscreen now leaves fullscreen, instead of sometimes doing nothing.

- BCD-272: The **Event Cameras** option again accepts a camera written the way its old entity id spelled it, such as `kid s room` for Kid's Room. Since 6.3.0 reads camera names from Home Assistant, such an entry no longer matched and motion on that camera was ignored.

- BCD-273: A suspicious-activity alert is no longer left unsent until the next restart when the database is briefly unavailable while the result of a send is being saved. The result is now saved a few seconds later.

- BCD-274: When Hugging Face's price list can't be reached, the add-on now waits five minutes before asking again. It asked around every clip, which could add up to 40 seconds to each analysis.

- BCD-275: The Storage tab no longer waits for a whole month of clips to be archived before it loads; it now gets its turn after each clip. A clip that was archived while the database was briefly unavailable no longer starts an extra ZIP for its month on the next run.

- BCD-276: The name of someone removed or renamed on the Biometrics tab is now also replaced with "a household member" in evidence packages, in what the Security Assistant sends to the AI provider and in the Home Assistant camera entities. Older clip summaries kept naming them, and only the names enrolled at that moment were taken out.

- BCD-277: Downloading several clips as a ZIP no longer fails completely when one video can't be read all the way through. That clip is left out and listed in the ZIP, as other missing clips already were.

- BCD-278: The incident view on the Security Events tab keeps the incidents added with **Load more** when a new clip or analysis refreshes the list, instead of going back to the first 20. **Load more** also waits while the list is being replaced after a filter change, so two different lists can't be mixed.

- BCD-279: A days value typed into **Archive Age Limit** is no longer cleared when a new clip refreshes the Storage tab before you save it.

- BCD-279: Playing an incident in order no longer turns off **Auto-play next clip** in the clip player if you had it on.

- BCD-279: The Dashboard no longer shows "0 MB" and "0 clips kept" when the library's figures can't be loaded. It shows a dash and says they are not available right now.

- BCD-281: Email, Discord and notify groups are sent every suspicious clip of an incident when the clips have no severity rating (Enhanced Detection off), instead of only the first. Phone and Home Assistant notifications are still updated quietly.

### Dependency Updates

- BCD-184: updated the frontend, backend and Dockerfile packages to their newest releases. Web UI: Video.js 10.10.0 (`@videojs/html` and `@videojs/hlsjs-video`), Vue 3.5.48, Pinia 4.1.1, Vite 8.4.5, `@vitejs/plugin-vue` 6.1.2, vue-tsc 3.4.4, `typescript-eslint` 8.77.0, `eslint-plugin-vue` 10.14.0, js-yaml 5.6.1, globals 17.15.1 and Playwright 1.66.1, with the packages they depend on refreshed in both lock files. TypeScript stays on 6.0.3 until the other packages support 7, and hls.js stays on 1.7.4, which `@videojs/hlsjs-video` 10.10.0 requires exactly. Python: the minimum versions of `anthropic` (2.24.0), `openai` (3.74.1) and `ultralytics` (8.4.253) in `pyproject.toml`, `requirements.txt` and, for ultralytics, the Dockerfile's computer-vision pins, which also move `filelock` to 4.7.0. CI uses Ruff 0.17.8, pip 26.3.1 and zizmor 1.33.1. ultralytics 8.4.253's tracker was checked against the ByteTrack subclass the add-on registers: with a real model (yolo26n) it reported the same people and track ids as 8.4.240 on the same test frames.

- BCD-249: updated `blinkpy` to 0.26.1 and the other packages, images and CI tools that had newer releases. blinkpy 0.26.1 fills in the status, firmware and thumbnail of a Blink Mini Pan-Tilt 2K+, which showed as offline with no picture, keeps the full address of the newer thumbnail links, and logs a request Blink answers with "not found" as a warning instead of a connection error. Python: the minimum versions of `aiosmtplib` (5.1.5), `anthropic` (2.25.0), `openai` (3.76.1) and `ultralytics` (8.4.255, also pinned in the Dockerfile). ultralytics 8.4.255 found the same objects and track ids as 8.4.253 on the same test frames. Web UI: Vite 8.4.6, `glob` 15.0.12 and `minimatch` 11.0.23, with the packages they depend on refreshed in both lock files. The web UI is now built in a Node 26 image on Debian trixie. CI moves to Node 26, Ubuntu 26.04 Arm runners, Trivy 0.77.0, `actions/setup-node` 7.2.0, `actions/checkout` 7.0.1 everywhere, `astral-sh/setup-uv` 10.4.2, CodeQL action 4.39.7, the add-on linter 2.21.3, the Codecov action 7.2.0, the SonarQube scan action 9.0.0, registry 3 and the current Home Assistant devcontainer image. TypeScript stays on 6.0.3 until the other packages support 7, hls.js on 1.7.4, which `@videojs/hlsjs-video` 10.10.0 requires exactly, Python on 3.14.11, because `moondream` does not support 3.15 yet, and PostgreSQL on 17, the version Debian trixie ships.

### Release Workflow

- BCD-148: this release is version 6.3.0. Nothing else changes in this entry; the fixes and updates that follow it are listed below as they land. The version moves in `config.yaml`, `pyproject.toml`, `blink_downloader/__init__.py`, the Dockerfile's `BUILD_VERSION`, the About dialog (and the Playwright spec that opens it), both `package.json` files and their lockfiles, and the installed package's `PKG-INFO`.

- BCD-174: the Storage tab has a new Archive Age Limit, which deletes a monthly archive and its clips once the
  whole month is older than that many days, after showing what it would delete. It is off by default
  (`0`), and a month holding a starred clip, a clip waiting for Google Drive or, with
  `retention_keep_suspicious` on, a suspicious clip is kept.

- BCD-216: added camera health alerts. The Status tab now shows which cameras and Sync Modules are offline or have weak Wi-Fi, `sensor.blink_camera_health` counts them, and with the new `camera_health_alerts_enabled` option on you are told once a problem has lasted `camera_health_alert_minutes` (15 by default), and again when the device recovers. A reading Blink does not give for a model is shown as not reported and never raises an alert.

- BCD-224: added a settings button to the Biometrics tab. Its window sets whether a recognized, approved face clears a clip, how many frames that face must be seen in, whether unclear faces are ignored, whether brief trips through a marked door are cleared, whether summaries name people, and how sure an alert needs to be. Changes apply to clips analyzed from then on, without a restart. Settings that also exist in the add-on configuration follow it until you change them in the window.

- BCD-247: A frame answer's unused check was removed and a missing test added, so branch coverage is back to 100%.

- BCD-250: The Playwright end-to-end tests now cover about 93% of the web UI's branches, up from 90%.

- BCD-268: A browser test of the archive age limit no longer fails at random on a slow machine.

- BCD-269: Fixed a container smoke test that could fail on a slow runner because it looked for loading spinners only once.

- BCD-271: Removed the workflow that ran a Claude code review from an `@claude review` pull request comment. Commenting that no longer starts anything.

- BCD-280: Removed code nothing used any more: an unused fine-tune details endpoint, unused Moondream fine-tuning calls and a few unused helpers. Nothing changes in how the add-on works.

## 6.2.5

### Bug fixes

- BCD-116: The `ai_cv_concurrency` option is described accurately. Its description (the add-on configuration, all six translations and DOCS.md) said it caps heavy computer-vision stages across every clip being analyzed, but clips are analyzed one at a time, so raising it changes nothing for clip analysis; it only decides whether a stage started from elsewhere, such as a clip scan on the Biometrics tab, may run alongside the clip being analyzed.

- BCD-117: this release is version 6.2.5. Nothing else changes in this entry; the fixes and updates that follow it are listed below as they land. The version moves in `config.yaml`, `pyproject.toml`, `blink_downloader/__init__.py`, the Dockerfile's `BUILD_VERSION`, the About dialog (and the Playwright spec that opens it), both `package.json` files and their lockfiles, and the installed package's `PKG-INFO`.

- BCD-120: AI analysis no longer records a guessed verdict for an answer the provider cut off at its token limit. OpenAI, Anthropic and Ollama now treat a half-finished JSON reply the way Hugging Face already did: the clip fails visibly and is retried, instead of the broken text falling through to keyword matching and being stored as a "not suspicious" (or falsely suspicious) result. A complete reply that happens to end at the limit is kept. The OpenAI and Anthropic clients also now give up after two minutes like every other provider, instead of waiting the SDK's ten, which held every queued clip and the Security Assistant behind one stalled connection, and a confidence of `NaN` in a model's reply is read as no confidence rather than as full confidence.

- BCD-121: Audio analysis no longer lets everyday sounds hide an alarming one: only the three most confident sounds were passed on, and that same list was what raised the breaking-glass, gunshot and alarm events, so a clip where speech, a door and footsteps all scored higher than breaking glass raised no event for it. The security layer now reads every relevant sound, and the three shown in the prompt and the clip modal always include any sound that raises an event.

- BCD-122: Reviewing the Security Events, Assets and Vehicles tabs found three faults, now fixed: the Security Events camera filter matched the camera's spelling exactly, so a clip recorded under different capitals ("front door" for "Front Door") vanished from a filtered timeline; the Assets tab's recent-activity counts were split across two rows for such a camera, and the tab showed only one of them; and the Vehicles tab's zone save accepted a clip from a different camera, storing the protected-vehicle zone against a picture of somewhere else (the Assets tab already refused that).

- BCD-123: A phone's HDR or depth photo (a JPEG with a second picture attached, which Pillow calls "MPO"; every Android Ultra HDR photo is one) uploaded to the Biometrics tab is now decoded at a reduced size like any other JPEG. It used to be decoded in full when under 50 million pixels, with the memory cost the reduced decode exists to avoid, and refused as "too large to read" when over it.

- BCD-126: A computer-vision model that keeps failing to load no longer takes clip analysis down after about six weeks. The retry back-off doubled its wait from a failure count that was never capped, so after 1,024 failed attempts (about six weeks at the hourly ceiling) the calculation overflowed and the error escaped the stage, failing every clip's analysis instead of the stage reporting itself unavailable. The wait now stays at the one-hour ceiling.

- BCD-127: The protected vehicle is no longer read as an ambiguous choice when the object tracker gives one parked car two ids. The tracker renames a car it loses and finds again, and (since BCD-111) a car's first sighting can have no id while the rest do; scored as two cars at one spot they tied, so confidence fell from 0.88 to 0.31 for the same car, every security event about it was cut by the ambiguity factor, the prompt said it might be looking at the wrong car, and the camera stopped learning its parking spot. Vehicles that were never seen in the same frame and overlap at the same place are now one car, the same rule the clip modal's counts already used. People and the tracks the event rules read are unchanged.

- BCD-128: The analyzer now finds a camera's settings whatever the capitals in its name: a clip recorded as "front door" against settings saved under "Front Door" was analyzed with none of them (no protected-vehicle rules or car zone, no custom prompt or camera description, no marked assets), and when other cameras were marked as seeing the protected vehicle its prompt even said this camera does not view it. A camera whose spelling already matched is read exactly as before.

- BCD-129: The Biometrics routes that enroll a person and that approve or rename one now refuse an `approved` that is not a real true or false (a 400, before anything is written). They used to read it by truthiness, so a request carrying the text "false" approved the person for the face bypass and `null` quietly withdrew an approval; the Biometrics tab always sent a real boolean, so only another client could trigger it.

- BCD-115: the Google Drive settings and sign-in files (`google_drive_settings.json`, which holds the OAuth client secret, and `google_drive_credentials.json`, which holds the Google tokens) are now saved readable by the add-on only and rewritten in one step, so a crash part way through a save can no longer leave a half-written copy. Both used to be created with the container's default file mode, and an install from an earlier release has its two files tightened the next time Drive settings are saved or Drive is reconnected. Nothing changes in how Drive works: the client secret still has to be stored as plain text inside the add-on's private `/data` folder, because the add-on reads it back to refresh Google sign-ins.

- BCD-132: fixed face recognition not loading its models on torch 2.16, which the add-on's image started installing on 2026-12-16 (its pin is `torch>=2.15.0,<3`): every face feature (Biometrics enrollment, recognition, the suspicious-flag bypass) reported "The face-recognition models could not be loaded" with `UnpicklingError: Cannot use weights_only=True with a checkpoint that is not in the zipfile format`. facenet-pytorch's four weight files are in torch's pre-1.6 format and it calls a bare `torch.load`, which torch 2.15 still read under its safe default and 2.16 no longer does. The models are now built inside `face_weights.trusted_facenet_weights()`, which lets `torch.load` read a file with `weights_only=False` only when the caller did not set it and the file's SHA-256 is one of the four facenet-pytorch 2.6.0 ships or downloads; any other file, or one changed upstream, keeps torch's safe default and fails as before. Found while checking BCD-130 (the `HA Supervisor Integration Test` had gone red on `feature-version-6-2-5` itself).

- BCD-124: a camera whose view changes now relearns its learned background in five clips instead of about ten or more, and a camera put back slightly differently after its batteries were changed is picked up too. The visual scene baseline blended half-way towards the new view after five clips in a row that differed, so a camera that had been moved or re-aimed was still reported to the AI as "differs from its usual background" on its tenth clip, and a camera that was only a few percent off (below the old threshold) was never noticed at all and re-learned at the slowest rate. A clip that differs from the background is no longer blended into it: it is held back as a candidate, and once five clips in a row differ in the same way (so a visitor in one clip never counts) the background is replaced by their average at once, separately for the daylight and the infrared night view. The log now says `The view of camera ... changed slightly` for a nudge and warns `changed a lot` for a move, in which case check the camera's car zone and marked assets still line up. Pressing Analyze now or Test Analysis on a clip that was already analysed also used to feed its picture into the background again, so a few presses on one odd clip looked like several clips showing a changed view; only a clip's first analysis teaches the camera now. The 2%, 12% and five-clip figures are judgement calls tried on drawn scenes (a 4% sideways shift read 0.04, a 10% exposure change 0.05, sensor noise 0.003), not measurements on real cameras, and nothing is configurable.

- BCD-141: The image scan no longer reports CVE-2026-59890 (setuptools MANIFEST.in exclusion bypass when building an sdist, fixed in setuptools 83.0.0, code scanning alert 3379). The setuptools the add-on installs is 84.2.1, past the fix; what the scan found was the copy of `pkg_resources` that pip vendors from setuptools 70.3.0, which holds none of the sdist code and is never used to build one. `.trivyignore` now lists the CVE with the date, the reason and when to remove it, the same way CVE-2025-47273 already is. Nothing in the add-on changes.

- BCD-146: fixed a flaky end-to-end test of the Sync Module tab's schedules, which failed with two "Schedule saved" toasts on screen at once when the second schedule was saved before the first toast had gone.

- BCD-147: the analysis queue no longer teaches a camera's learned background from a clip that already has a verdict: pressing Analyze now on a clip still waiting in the queue, or a restart that requeued an analyzed clip, folded that clip's opening frame into the background a second time, so one odd clip could count as several and pass for a changed view.

### Dependency Updates

- BCD-118: updated every frontend, backend and Dockerfile package that has a newer release, except TypeScript (stays on 6.0.3 until the other packages support 7) and hls.js (stays on 1.7.4, which `@videojs/hlsjs-video` 10.9.0 requires exactly). Web UI: Prettier 3.10.3, `typescript-eslint` 8.76.0, Vite 8.4.4 and vue-tsc 3.4.2. Python: the minimum versions of `python-slugify` (9.2.1), `anthropic` (2.21.0), `openai` (3.71.0), `PyYAML` (6.0.5), `ultralytics` (8.4.240) and `transformers` (5.27.1) in `pyproject.toml`, `requirements.txt` and, for the last two, the Dockerfile's computer-vision pins, which also move `filelock` to 4.6.1. The image now ships Python 3.14.11 (was 3.14.10), and CI, `.python-version` and CLAUDE.md follow. The root `e2e` scripts get ESLint 10.17.0 and Playwright 1.66.0, and CI and CLAUDE.md use Ruff 0.17.7. Every other Python dependency was already on its latest release, and so was npm (12.2.3). ultralytics 8.4.240's tracker code was read against the ByteTrack subclass the add-on registers (`byte_tracker.py` and `bytetrack.yaml` are unchanged), but not run with a real model.

### Release Workflow

- BCD-119: made sure changelog fragments are put back into `CHANGELOG.md` when a release is made, because Home Assistant shows `CHANGELOG.md` when the add-on is updated and never reads `changelog.d/`. Found by review: 6.2.4 was published with 20 fragments (BCD-74, 82, 84, 93, 95 to 101, 104 to 107, 109 to 112 and 114) still in `changelog.d/`, so none of their entries appeared in the release notes; they are now built into the `## 6.2.4` section, where they belong. A new `changelog_fragments.py release` command fails when any fragment is left over, or when the first section of `CHANGELOG.md` is not the version in `config.yaml` or has no entries. The `Changelog` workflow runs it on a pull request into `main` (the release pull request), and `build.yaml` runs it as a new first job, so an image is not built or published for a release whose entries were never assembled. The routine is in `changelog.d/README.md`, `CONTRIBUTING.md` and `CLAUDE.md`. Nothing in the add-on changes.

- BCD-125: the project's agent and contributor documentation now states the same pull request rules everywhere. `CLAUDE.md` has a new "Tickets, commits and pull requests" section, repeated in short in `.github/copilot-instructions.md` and `CONTRIBUTING.md`, and the four agents in `.claude/agents/` (`pr-reviewer`, `ticket-planner`, `safety-reviewer`, `workflow-reviewer`) follow it: a commit message is one line that starts with the Jira key; the user decides whether pull requests are grouped, and every pull request is still based on and targets the release branch, never `main` and never another pull request's branch; a changelog fragment is added so users can see what changed; and a problem found during a review gets its own Jira ticket before it is fixed. Nothing in the add-on changes.

- BCD-131: the release gate no longer leaves you guessing why it failed or what version it expected. When entries are still in `changelog.d/` it now prints the exact command to run, with the version taken from `config.yaml` (`build --version X.Y.Z`) and the heading the entries will land under, instead of a command with no version. A new `versions` command in `scripts/ci/changelog_fragments.py` checks that every place the add-on's version is written (`config.yaml`, `pyproject.toml`, `__version__`, the About dialog and the four npm files) agrees with `config.yaml`, and it runs in the `Changelog` workflow on a pull request into `main` and in `build.yaml` before an image is built, so a version that was only half moved stops the release instead of publishing under one number and reporting another. The release pull request for 6.2.5 failed its changelog check because the 12 fragments had never been assembled; this change assembles them (BCD-116, 117, 119 to 123 and 125 to 129) into `CHANGELOG.md` under `## 6.2.5`. Fragments merged after this point still have to be assembled by running `build` once more on the release branch before the release pull request is merged.

- BCD-134: the agent and contributor documentation now says that a branch which changes only documentation (Markdown files, anything under `.claude/` or `docs/`) ends in `-no-ci`, so CI is skipped for it, matching what the `No-CI guard` allows. The rule is in `CLAUDE.md`, `CONTRIBUTING.md` and `.github/copilot-instructions.md`, `ticket-planner` names such branches that way, and `pr-reviewer` flags a documentation-only pull request that does not use the suffix. Nothing in the add-on changes.

- BCD-130: made the Claude code review manual: `claude-code-review.yml` no longer runs on every pull request open and push, and runs only when an owner, member or collaborator comments `@claude review` on a pull request (`claude.yml` skips that comment so the two do not both answer it). Both workflows now authenticate with the `ANTHROPIC_API_KEY` repository secret instead of `CLAUDE_CODE_OAUTH_TOKEN`, and the review posts through the workflow's own token with `pull-requests: write` instead of needing the Claude GitHub App. `README.md` and `CLAUDE.md` document the trigger. Nothing in the add-on changes.

- BCD-135: the changelog heading for a version is now created when the version is bumped, so the release gate can no longer fail for a missing `## X.Y.Z` section (the 6.2.5 release PR did). `scripts/ci/changelog_fragments.py start [--version X.Y.Z]` adds an empty `## X.Y.Z` heading above the newest one in `CHANGELOG.md` (running it twice changes nothing), and `build` fills it at release time. A new `heading` command, run by the `Changelog` workflow, fails a pull request into a `feature-version-*` branch that changes the version in `config.yaml` unless `CHANGELOG.md` has that version's heading, and says to run `start`; pull requests that do not move the version are never asked, and a pull request into `main` is still judged only by `release`. `changelog.d/README.md` and `CLAUDE.md`'s Versioning section describe the step. Nothing in the add-on changes.

- BCD-140: raised the web UI's end-to-end branch coverage from 81.7% to over 90% by adding Playwright specs, with no change to the coverage thresholds. The new specs script the add-on's answers (`page.route`) where the real test backend cannot reach a state, and cover the Library's paging, bulk actions and modal hand-over, the arming schedules, the Security Assistant, the Biometrics tab and its face finder, the Assets tab, the AI Connection card (every provider's model list, the second tier, the local Moondream install and Test Analysis), AI Usage, the clip AI panel and its face reports, Fine-Tuning, Security Events, Archived Clips, Google Drive, and Backup and Restore (a dropped upload piece, a resumed one, a cancelled send, a failed restore and a failed check). One more spec empties and fills every field of every automation and script recipe and checks the YAML still builds. Nothing in the add-on changes.

- BCD-143: the Changelog check on the release pull request no longer fails because fragments merged after the last `build`: `changelog_fragments.py release --advisory` tries the assembly in memory, warns with the exact `build` command, and still fails for a malformed or already-written fragment or a missing or empty section; `build.yaml` still refuses to publish an image while fragments remain, and a release checklist (build, `release`, `versions`, open the release PR) is added to `CLAUDE.md`, `CONTRIBUTING.md` and `changelog.d/README.md`.

- BCD-144: commenting `@claude assemble the changelog` on the release pull request (feature-version-X-Y-Z into main) now builds the changelog fragments into `CHANGELOG.md` and commits the result to that branch, so no "assemble" pull request is needed. It is a deterministic workflow (no AI) that acts only for the owner or collaborators with write access on an open pull request into `main` from a release branch of this repository, never runs the comment, and starts `ci.yaml`, `ha-integration.yaml` and `signin-ui-e2e.yaml` on the new commit, because a push made with `GITHUB_TOKEN` starts none by itself. `claude.yml` ignores the phrase, `ha-integration.yaml` gains `workflow_dispatch`, and the SonarCloud scan skips manual runs of `ci.yaml`.

- BCD-145: added `scripts/assemble_changelog.py`, a manual way to assemble the changelog if the `@claude assemble the changelog` comment (BCD-144) is not working. It lists the fragments it finds (the count, and per type each ticket with the start of its entry), asks before building, runs the release and version checks afterwards and, with `--commit`, commits just the changelog as one line (`--dry-run` only lists, `--yes` skips the question). It stops with a clear message, changing nothing, for a misnamed, empty or already-written fragment, a missing `config.yaml` or `CHANGELOG.md`, a bad version, or, when committing, a branch that is `main`, has no ticket key or has uncommitted changelog files.

## 6.2.4

### Bug fixes

- BCD-67: this release is version 6.2.4. Nothing else changes in this entry; the fixes and updates that follow it are listed below as they land.

- BCD-70: fixed a test that failed only between midnight and 2 am. `test_assistant.py` created clips up to two hours old and then asked the assistant about "today", so a run in that window looked at clips from yesterday and found nothing; it has failed once on a CI run for that reason. The test's idea of "now" is now never earlier than 03:00 local time. Nothing in the add-on changes.

- BCD-65: fixed the last open CodeQL alert (information exposure through an exception, `media_server/backup.py`). When the Backup & Restore tab refuses a file, the page used to show the error's own text, which was built from wording this add-on wrote plus whatever the file said (the name of a part it holds that this version does not know, a format number). It now shows one of a fixed list of sentences (`Problem` in `backup/archive.py`), looked up by problem, and the particulars from the file go to the add-on log only. The sentences are the old ones with the file's own words left out: "The backup holds data this version does not know" no longer ends with the name in brackets, and "The backup is incomplete" says a part is missing rather than naming it. The restore report's per-file reasons follow the same rule. Nothing else about backing up or restoring changes.

- BCD-71: fixed the `HA Supervisor Integration Test` workflow, which has failed on every pull request since Home Assistant's own sidebar changed. The test's click on the "Blink Clips" sidebar item timed out because a launch-screen overlay covered the page for the first moments after login and, once that was gone, the sidebar item's own container (`ha-list-item-button`) took the pointer events the label text was meant to get. A new helper (`e2e/lib/ha_sidebar.mjs`) waits for the launch screen to go and then tries the sidebar item, its label, its link and finally a forced click on the item, accepting the first that actually opens the panel and reporting what each attempt said if none does; the integration scripts (including the one that signs in for the Playwright specs) and the `Settings` click in the Supervisor-tabs check use it. With the click fixed, the suite got far enough to show a second problem, the three Video.js 10 specs from BCD-60 need `ffmpeg` on the machine running Playwright and this job's runner has none, so the job now installs it. Nothing in the add-on changes. This could not be run here (it needs Home Assistant Supervisor), so the pull request's own run is the first check.

- BCD-78: fixed the Python tests failing to start on a fresh install (`ModuleNotFoundError: No module named 'requests'` in `tests/test_downloader.py`), which turned the `Tests` jobs red on every pull request opened after blinkpy 0.26.0 was released. That test file builds camera maps with `requests`' `CaseInsensitiveDict`, but nothing declared `requests`: it only came along because blinkpy 0.25.9 depended on it, and 0.26.0 does not (it has its own). `requests` is now in the `test` extra. Nothing in the add-on itself imports it, so the add-on is unchanged.

- BCD-75: fixed the Library's clip player on phones, where Fullscreen could not be tapped. Below about 520 px wide the Video.js 10 skin moves its Fullscreen button to the top-right corner of the picture, and the modal's round close button was drawn on top of it. On screens 560 px wide or narrower the close button now sits in a row of its own above the picture; wider screens (and theater mode on them) look as before. Found while reviewing the 6.2.4 player change; checked with Chromium at 375 to 620 px, not on a real phone.

- BCD-76: fixed Space in the Library's clip modal doing two things when a control has keyboard focus. The modal treats Space as play/pause for the whole page, so with focus on a button it ran the button's own action *and* toggled playback: on the player's own Play/Pause button the two cancelled out and Space could not resume a paused clip, on Mute it muted and also started playback, on Delete it opened the confirmation and also toggled playback. Space on a focused button, link, menu item, switch, checkbox, tab or option now does only that control's action; Space anywhere else still plays and pauses, and the other keys (arrows, F, M, L) are unchanged. Nothing changes for a mouse. The check looks through the event's composed path, because the player's controls are in shadow DOM, where the event's target is the skin instead of the button. Found while reviewing the 6.2.4 player change; the handler is older than the new player, but the new skin made it easy to hit.

- BCD-80: video in the Library's clip modal plays with far less CPU, which matters on slow hardware. The dark backdrop behind the modal had a 3 px blur, and because the playing video sits inside it the browser redid that blur over the whole screen for every video frame. In a test with software rendering (no GPU), 720p playback used about 2.3 times the CPU with the blur than without it (about 10 against about 4.3 CPU-seconds per 10 seconds of playback) and dropped roughly one frame in ten; without it, none dropped. The backdrop is now a plain, slightly darker tint (88% instead of 82% opaque), so the page behind still reads as dimmed and the modal looks the same. The Help, prompt and 2FA overlays share that backdrop and lose the same blur. Measured in headless Chromium on 4 cores, **not on an Orange Pi or any real device**; how much it helps there is an inference. This predates the player change and is not a regression from it.

- BCD-81: fixed the red "Blink authentication failed" banner (for example "Invalid credentials") on a phone. Its position still counted the sidebar that a phone does not have, so it ran off the right edge of the screen with its text cut off and its Dismiss button out of reach, and it sat on top of the clip window's Close button. It now fits inside the window at any width and can be dismissed; on a wide window it looks and sits exactly as before. Found while reviewing the Video.js 10 release (BCD-75).
- BCD-73: the Status tab's Storage card now shows the used storage in GB, to two decimals (for example `14.21 GB`), once it passes 1 GB, instead of a raw MB figure such as `14552 MB`; it matches the Free and Quota rows beneath it, and under 1 GB it still reads in MB. The Library's storage figure already did this, and both now use one shared formatter (`fmtUsedStorage`), so they cannot drift apart. Only the display changes: the figure underneath (`used_mb` in the API and the Home Assistant sensor attributes) is unchanged.

- BCD-72: a clip that fails AI analysis now shows the whole reason, and you can copy it. On the AI tab, the Queue Status card's **Failed** count opens the Failed Analyses list; each entry now shows the first line of its error, and clicking it opens a second dialog with the full error text, the camera, clip, time of failure and number of retries, and a **Copy error** button (a new reusable `ErrorDetailDialog` and a `copyText` helper that falls back to showing the text in a toast when the browser refuses clipboard access). The list used to show a short message because that is all that was stored: the stored error was cut at 500 characters, and for the commonest failure, a provider call that was refused (wrong key, unknown model, rate limit, bad request), it read only "returned an empty response, see the warning logged above", with the real cause in the add-on log. The analyzer now collects the warnings and errors the provider logged during that one analysis (`analyzer/failure_notes.py`; only from the analysis that is running, so a Security Assistant question at the same moment cannot leak in) and puts them in the error, up to five lines of 800 characters; the stored error is now the exception's class and message, up to 4000 characters. Failures recorded before this update keep the text they were stored with. Tests: Vitest for the dialog, helper and list; pytest for the collector and the stored text; two new Playwright specs (open the full error, copy it).

- BCD-89: fixed Live View showing only a black box with the new Video.js 10 player. The stream played (the video's time advanced and frames decoded) but the player, its controls and the picture were all 0 × 0 pixels, because the Live View box centres its contents with flexbox and the player was sized by its own content, which is a percentage of the player. The player is now as wide as its box. Found by running the release branch's CI build in Docker with a camera stand-in that streams real H.264 through the add-on's own ffmpeg, in desktop Chrome 156; 6.2.3 shows the same stream at full size. The Live View end-to-end test now also checks that the playing picture is as wide as the player area, which fails without this fix. The Library's clip player was not affected.

- BCD-90: fixed Live View never starting some cameras with the new Video.js 10 player. The page asked the player to play straight after giving it the stream, but the player loads a new stream a moment later and that load drops the request, leaving it to the autoplay setting. Autoplay waits for video at 0:00, and a camera stream whose first segment starts later (the add-on copies the camera's own timestamps) never has any there, so the player sat paused at 0:00 with 25 seconds of video downloaded. The page now asks for playback once the stream has loaded, and only if it is still the session on screen, so a stopped or switched-away stream cannot restart. With a test stream with 2-second keyframes (1080p, 15 fps), playback now starts about 5.4 s after picking the camera; before, it never started. A stream with 1-second keyframes started either way.

- BCD-91: fixed Live View ignoring a click on the camera you had just watched. After pressing Stop, after a start that failed, or after the session timed out or ended with an error, that camera stayed highlighted in the picker, and clicking it again did nothing, so another camera had to be picked first. The picker now clears the selection whenever a session ends, so any camera can be started again. This was already the case in 6.2.3; it turned up while testing the new player.

- BCD-92: fixed Live View showing a false "Live view playback error" for a camera that was still starting. With the new Video.js 10 player, stopping a session or switching cameras only paused the old stream, and the player kept asking the add-on for its playlist, which no longer existed. When it gave up a few seconds later, its error was shown against the next camera. 6.2.3 did not do this. A session's stream is now unloaded as soon as the session is stopped, ends or is replaced, so nothing more is requested for it. A player error is now only shown when it comes from the stream of the session on screen. In my test, a camera that sends no video now shows only "Starting live view…" until the add-on reports that it did not start in time, as in 6.2.3.

- BCD-84: the Status tab now shows each camera's temperature. Every tile in the battery strip carries the reading from the camera's own temperature sensor underneath its battery state, in °C (hover it for °F), and the window that opens when you click a tile starts with "Temperature now" in both units. The figure is whatever Blink reported at the last refresh (blinkpy's calibrated reading where the camera has one, the raw reading otherwise), so it is always current rather than a history: the battery history only records a row when the battery state changes, a temperature stored that way would be hours old, and nothing is added to the database or to backups. A camera that reports no temperature shows nothing, as does every camera before the add-on has connected to Blink. `GET /api/battery/status` gains `temperature_c` and `temperature_f` (both `null` when there is none). Only cameras that report a battery have a tile, so a wired camera's temperature is not shown. Tested with the real route, tile and window against a stand-in for the live readings; **not checked against a real Blink account**, so please look at one tile after updating and tell us if a camera reads oddly (the units and the calibrated-versus-raw choice come from reading blinkpy 0.26.0, not from a camera).

- BCD-93: stopped the web UI's unit tests (Vitest) from filling their output with `[vjs-store] TypeError: target.addEventListener is not a function`. The test environment (jsdom) hands a media element its audio, video and text track lists as plain arrays, where a browser has event targets, and Video.js 10 binds listeners on them as soon as a `<video>` sits inside a `<video-player>`, which the App specs mount through the Library's clip player. The shared test setup now gives those lists the three event-target methods the first time they are read, so the player attaches as it does in a browser and a real error is no longer lost among the noise. Nothing in the shipped add-on changes; the tests passed before and still do.

- BCD-95: fixed clips that counted 2 people when only 1 appeared. The detector sometimes boxes one person twice in the same frame (the upper body inside the whole body), and the second box can carry a track id of its own, so the Library clip modal's chips read "2 people" and the Security Events timeline could report "2 separate people were tracked". A person box that lies at least 70% inside a more confident person box in the same frame is now treated as that person, in the chips and in the multiple-people event, using the same rule the face-recognition bypass already used for its own people count (that rule is now one shared function, behaviour unchanged). Two people standing apart, or one standing partly in front of another, are still counted as two, and the raw box total shown when you hover a chip still includes every stored box. Tested with stand-in detections; **not checked against a real clip that showed the problem**, so if a clip still counts two, please tell us its id. This does not merge two different track ids of one person who moves between frames, which would risk calling two people one.

- BCD-96: a camera now learns your routine door visits from your own verdicts, so coming and going through your front door stops being flagged suspicious. With `ai_routine_door_use_enabled` on and a door marked on the Assets tab, the rule that clears a flag on a clip that is nothing but one brief trip through the door used to accept only a model that was plainly unsure (under 0.70 confidence), so a model that was a little surer (0.70 to 0.85) about someone with their back to the camera at the lock kept raising the alert every time. Once three such clips on a camera have been marked **Not a threat** (the Library's thumbs-down or the button on a phone alert), that camera accepts a flag raised at under 0.85, the same allowance a matched household member already gets. Only clips that were nothing but one door visit count towards the three, and **one real alarm switches the learning off for that camera**: confirming a flag on a door-visit clip, or marking a door-visit clip the AI cleared as one it should have flagged, puts the camera back to 0.70 until that feedback is withdrawn. Nothing else is loosened: a second person, lingering, a stranger's face, an hour the camera rarely sees activity in, a visit that is not brief, a model that gave no confidence, a confident finding (0.85 and above), the risk score and sounds all still stand in the way, and nothing here applies unless the option is on. No new setting. The 3 clips and the 0.85 are judgement calls, not measurements (there is no corpus of real front-door clips), and this has been tested against hand-built tracks and a real database, **not against your real clips**: please watch the log lines "Routine door use cleared suspicious flag" and "Routine door use not applied ... too sure" after updating, and tell us if a door visit you would not want cleared is cleared.

- BCD-99: The clip player's Volume and Seek sliders ignored the arrow keys (the clip modal took them to switch clips or seek 10 seconds); a focused slider now keeps its own arrow keys, as it did before Video.js 10.

- BCD-100: The clip player's Fullscreen button now follows fullscreen entered with the F key: it reads "Exit fullscreen" and leaves fullscreen when clicked, where before it kept saying "Enter fullscreen" and did nothing.

- BCD-105: fixed the clip viewer's **Boxes** overlay drawing detection boxes in the wrong place and losing them in fullscreen. The boxes were laid over the whole player, but the player letterboxes the picture inside itself (it is capped at 62% of the window height, 82% in theater mode), so on an ordinary 16:9 clip in a laptop-sized window every box was drawn about 90 px too wide on each side, and on a 4:3 or portrait clip much worse. They are now drawn on a box of the picture's own shape, worked out in CSS from the clip's size, so they stay on the right spot through resizing, theater mode and fullscreen. The overlay also sat outside the element that goes fullscreen, so Boxes said "on" while nothing was drawn; it now lives inside the player and goes fullscreen with it. Checked in Chromium with real clips of five shapes and window sizes; not checked in Safari or against a real Blink camera's own H.264 clip.

- BCD-106: fixed the clip viewer taking the keyboard from the face report's person dropdown (AI Analysis > Report a missed face match, when more than one person is enrolled). With the dropdown focused, the Up and Down arrows switched to another clip instead of moving through the names (so the dropdown never opened and the report was filed against a different clip's screen), the letters F, M and L, which PrimeVue uses to jump to a name starting with them, toggled fullscreen, mute and loop, and Escape with the list open closed the whole viewer instead of just the list. A focused dropdown now keeps the arrows, Space and letters, and Escape closes the open list first and the viewer on the next press. Checked in Chromium by keyboard with three enrolled names; the same dropdown was only ever tested by mouse before.

- BCD-107: fixed the clip viewer showing a blank black area, with no message and no Download link, for a clip that cannot play and has no thumbnail either (typically one whose file is gone). The "Video preview isn't available for this clip" panel took its height from the thumbnail, so with no thumbnail it collapsed to nothing and its message and **Download instead** button, which are positioned inside it, could not be seen. It now holds the same 16:9 area as the player (capped at 62% of the window height, 82% in theater mode) and shows its message on black instead of a broken-image icon when the thumbnail will not load. Checked in Chromium at desktop and phone sizes with a clip whose video and thumbnail both 404.

- BCD-109: The clip modal's AI Analysis header now shows the clip's verdict (a warning or a tick) as soon as the clip opens. It used to appear only after the panel was expanded, so a collapsed panel gave no sign of a suspicious clip. The verdict is fetched quietly when the modal opens, and the glyph is announced to screen readers as text.

- BCD-111: Object detection no longer misses people and animals who moved between the sampled frames. ByteTrack only confirms a new track on a clip's first frame, and ultralytics dropped the unconfirmed boxes from every later frame, so with frames seconds apart a moving person could be absent from most of them (one tracked where plain detection found three). That made the "no person detected" line, the people count that guards the face bypass and the security events too optimistic. Those boxes are now kept, without a track id. If the tracker cannot be set up this way, the add-on logs a warning and uses the stock one.

- BCD-112: Face recognition now treats a person as approved for the suspicious-flag bypass only when every photo enrolled under their name is approved, which is how the Biometrics tab already shows them. It used to take the flag of whichever single photo a face was closest to, so a person you had switched off could still clear a flag if a restored backup brought back one approved photo of them.

- BCD-114: A very large photo uploaded to the Biometrics tab (a modern phone's 100-megapixel JPEG) is now decoded at a reduced size instead of in full, so enrolling it no longer takes over a gigabyte of memory and can no longer push a small device out of memory; a non-JPEG image over 50 million pixels is refused with a clear message.

### Dependency Updates

- BCD-68: updated every frontend and backend dependency that has a newer release, except video.js (stays on 8.24.2, its version 10 is BCD-60) and TypeScript (stays on 6.0.3, no patch release is out). Frontend: Vue 3.5.47, PrimeVue 5.0.6, PrimeIcons 8.1.0, Inter 5.3.1, Vite 8.4.1, `@vitejs/plugin-vue` 6.1.1, vue-tsc 3.4.0, ESLint 10.16.0, `eslint-plugin-vue` 10.13.0, `eslint-config-prettier` 10.1.9, globals 17.15.0, Prettier 3.10.2, js-yaml 5.5.1 and Playwright 1.65.2, plus the lockfile's transitive packages. The root `e2e` scripts get ESLint 10.16.0, globals 17.15.0 and Playwright 1.65.2. Backend: the minimum versions of `anthropic` (2.17.0), `openai` (3.65.0), `ultralytics` (8.4.228) and `transformers` (5.26.0) in `pyproject.toml`, `requirements.txt` and, for the last two, the pins in the Dockerfile's computer-vision block, which also moves `filelock` to 4.3.3. CI and CLAUDE.md use Ruff 0.17.6. Every other Python dependency was already on its latest release, and so was npm (12.2.3).

- BCD-66: the add-on now runs on Python 3.14.10. Until now the image installed Debian trixie's own Python, which is 3.13, so the build logs and the running add-on showed 3.13 even after the CI and development pin moved on. The Dockerfile now takes Python 3.14.10 from the official `python:3.14.10-slim-trixie` image (same Debian release and C library as the Home Assistant base image) and installs the Debian libraries it links against; every `pip3 install` after that step uses it, and the build stops if `python3` is not 3.14.10 or cannot load one of the modules that depend on those libraries. Debian's `python3`, `python3-dev` and `python3-pip` packages are no longer installed, which also removes the workaround for the `wheel` copy that package owned. All the pinned packages (PyTorch 2.15, torchvision, OpenCV 5.1, ultralytics, transformers, numpy, Pillow, asyncpg and the rest) publish Python 3.14 wheels for both amd64 and aarch64, which was checked against PyPI; the PyTorch CPU wheel index could not be reached from where this was prepared, so the image build is the first place those two wheels are exercised. CI's 3.14 test leg, the development pin (`.python-version`), the smoke-test jobs and the sign-in end-to-end workflow use 3.14.10 too; the 3.13.18 leg stays because the add-on still supports 3.13 (`requires-python = ">=3.13"`).

- BCD-60: the video player is now Video.js 10 (10.8.0), for both the Library's clip player and Live View. **Video.js 10 is a rewrite, not a newer 8**: its `video.js` npm package no longer contains a player, and the player is built from web components in `@videojs/html` instead, so this was a port, not a version bump. The Library plays clips in its `<video-player>` with the packaged skin; Live View plays through `<hlsjs-video>` (new dependencies `@videojs/html`, `@videojs/hlsjs-video` and `hls.js`), asking hls.js to play the stream everywhere except Safari, which keeps its own HLS player as before (Chromium's built-in one cannot play Live View's live MPEG-TS playlist). What you will notice: a new look for the controls (frosted bar, accent colour follows the app); playback speed is in the ⚙ menu on the player, there are no ±10 s buttons any more (the `←` `→` keys, and `J` while the player has focus, still seek 10 s); a disabled "Start casting" button is shown, because the skin always includes one; the picture sits in a 16:9 box and letterboxes inside it where it used to resize to the clip's own shape. The keyboard shortcuts in the Library are unchanged, including when the picture has focus, where the player's own bindings would have turned `↑` `↓` into volume and `L` into a seek (and doubled up `M` and `F`), so the modal keeps those keys to itself. The Content-Security-Policy is unchanged: hls.js uses the same blob worker the old engine did. Tests: the specs for both pages now drive a real `<video>` element, and Playwright plays a real VP9 clip and a real fragmented-MP4 HLS playlist through the new player (the Chromium Playwright ships cannot decode H.264, so those use VP9); three new e2e tests cover playback, the keys, and hls.js. **Not checked**: Live View against a real Blink stream (hls.js playing live_view.py's actual H.264 MPEG-TS output, and Safari's native path), neither of which can be exercised without a real camera or an H.264-capable browser here.

- BCD-83: the add-on now reads Blink's clip list through blinkpy 0.26.0 and the temporary workaround from 6.2.3 (BCD-61) is gone. blinkpy 0.26.0 (released 2026-12-07; PR 1339, "the clip list now uses the endpoint the current Blink app uses") makes the same request the workaround made, `POST /api/v4/accounts/<id>/media` with `start_time` and `pagination_key`, drops entries with no video and takes the host off the video and thumbnail addresses, so `blinkpy>=0.26.0` is now required (`pyproject.toml`, `requirements.txt`). Removed: the add-on's own request code, the GET attempt, the fallback to the old `media/changed` list (which blinkpy 0.26.0 no longer has), the hourly "ask v4 again" timer, the one-time 30-day catch-up for clips the old list never returned (`list_api` in `downloaded_clips.json`, which an old file may still carry and which is ignored) and the library query that served it. Kept, in `clip_list.py` (was `clip_list_v4.py`): paging by key until a whole page is older than the cursor, the conversion of an entry to what the downloader reads (blinkpy does not turn `event_type` into `source` or `clip_length_ms` into a duration), and the rule that a list that failed part way does not move the cursor. Kept too, unchanged: the quiet-feed warning and Home Assistant notice, the Status banner, the Library's widening and archived-clip browsing. **Not verified against a real Blink account**: the new code was checked by reading blinkpy 0.26.0's source against the add-on's request and by tests that run blinkpy's real `request_clips` with only the HTTP call faked, so please watch one poll cycle after updating (a clip recorded after the update should appear once, with nothing missing or doubled). If you skipped 6.2.3 and your Library has a gap from when Blink's old list went empty (about 19 to 23 November 2026), those clips are no longer fetched automatically.

- BCD-101: updated the Video.js 10 player (`@videojs/html` and `@videojs/hlsjs-video` 10.8.0 to 10.9.0) and the web UI's other npm packages to their latest releases (`@fontsource/inter`, `@playwright/test`, `eslint`, `eslint-config-prettier`, `js-yaml`, `jsdom`, `typescript-eslint`, `vite`, `vue-tsc` and `@types/node`). `hls.js` stays at 1.7.4 because `@videojs/hlsjs-video` 10.9.0 requires exactly that version, so pinning it there keeps a single copy in the build instead of two. TypeScript stays on 6.0.

- BCD-104: cleared the open Dependabot alerts for `glob` and `minimatch` in the web UI's lockfile. They were only pulled in by test and build tooling (`@vue/test-utils`' `js-beautify` and `vite-plugin-istanbul`'s `test-exclude`), never shipped in the add-on, and an npm `overrides` entry now makes every copy resolve to `glob` 14.0.6+ and `minimatch` 11.0.10+. `npm audit` reports no vulnerabilities.

### Release Workflow

- BCD-74: added `docs/blinkpy-unused-features.md`, a list of what blinkpy 0.26.0 offers that the add-on does not use yet, for choosing future features from: the sync module's USB storage usage and full flag (new in 0.26.0), deleting a local-storage clip after it is downloaded, camera temperature, sync-link signal and firmware (already fetched on every refresh and dropped), Blink's account notification switches, night vision, floodlight and record-now, live view session details and `iter_mpegts()`, doorbell configuration and the clip list's extra fields. Each entry names the call, what the add-on does today, the catch, and a rough effort and risk. It was read from blinkpy's source, not run against a real Blink account, and says so per entry. Nothing in the add-on changes.

- BCD-82: pull requests no longer add their line to `CHANGELOG.md` themselves, because every merge made the next pull request conflict on the same spot under the release heading. Each pull request now adds its own small file under `changelog.d/` (`BCD-82.release.md` is this one: `<ticket>.<bug|dependency|release>.md`, holding the entry's text), so two pull requests never touch the same lines. `scripts/ci/changelog_fragments.py build` writes the files into `CHANGELOG.md` under the release's heading at release time (adding to the section if it exists, in ticket order) and deletes them. A new `Changelog` workflow validates the files on every pull request and fails a pull request into a `feature-version-*` branch that adds none, unless it only changes files under `.github/`, carries the `skip-changelog` label, or is the release assembly. Nothing in the add-on changes. Entries already in `CHANGELOG.md` stay where they are; `CLAUDE.md`, `CONTRIBUTING.md` and `changelog.d/README.md` describe the new routine.

- BCD-97: fixed the `-no-ci` branch rule (BCD-94), which made every pull request show four skipped checks named `Build Add-on Image (${{ matrix.arch }})`, `Lint & Quality Checks (${{ matrix.label }})`, `Tests (${{ matrix.label }})` and `Analyze (${{ matrix.language }})`. The rule's stand-in jobs were skipped on every normal branch and GitHub reports a skipped matrix job under its unexpanded name. The matrix jobs (`lint`, `test`, `build`, `smoke-test`, CodeQL's `analyze`) now always run under their real names and, on a branch whose name ends in `-no-ci`, skip each step, so the required checks pass in seconds; the jobs without a matrix skip with a job-level condition, which now also covers the SonarCloud scan, both sign-in smoke tests, the sign-in UI end-to-end run and the Changelog check. `CLAUDE.md` explains the rule and why a `@claude` comment does nothing until `claude.yml` is on `main`. Nothing in the add-on changes.

- BCD-98: fixed the changelog fragment tooling so the release build can no longer write an entry twice. `BCD-74` and `BCD-84` had moved their entry into a fragment but left the original bullet in `CHANGELOG.md`, so building 6.2.4 would have listed both twice; the two bullets are removed from `CHANGELOG.md` (the fragments supply them at release) and `check` (which `build` runs first) now fails for a fragment whose entry is already in `CHANGELOG.md`. `build` also now puts a blank line between the entries it adds, like every entry already written. Only the release tooling changes; nothing in the add-on does.

- BCD-110: a branch whose name ends in `-no-ci` can now only be what the rule is for. That name makes every CI check pass without doing any work, which is meant for a pull request that changes only documentation or agent files, but nothing enforced it: a `-no-ci` pull request that changed code got all-green required checks, and so did one from a fork, whose branch name is the fork author's to choose. A new `No-CI guard` workflow (`no-ci-guard.yaml`, with `scripts/ci/no_ci_guard.py`) fails a `-no-ci` pull request that comes from a fork or that changes any file other than a Markdown file, something under `.claude/` or something under `docs/`, and lists the files. It is skipped on every other branch. It is not one of the required checks, so whether to require it is a branch-protection decision. Nothing in the add-on changes.

## 6.2.3

### Bug fixes

- Fixed seven of the ten CodeQL alerts that were still open, changing nothing for anyone using the add-on as intended apart from the two notes below. The page's ingress path is now HTML-escaped as well as checked before it goes into the page (the output is identical for the paths Supervisor sends). The sign-in cookie is now a random token with nothing from the sign-in form in it; who it belongs to is kept in `/data/web_access.json` as a hash, up to 200 sessions at once, and pressing the sign-out button now ends the session itself, so a copy of the cookie stops working too (before, it was a signed copy of the username that only expired). `face_outcomes.py` no longer names `vision/faces.py`, even for type checking, which removes the two import cycles between them. The Backup & Restore tab and Live View now answer an operating-system or live-view failure with only wording this add-on wrote (a file name or a library's own text is in the log, not on screen). A test no longer reaches the real filename-format call with a format CodeQL reads as having too few arguments, and a test's `__bool__` raises `TypeError`, which `_resolve_url` now also tolerates.
- **Because sessions are now kept by the add-on, everyone signed in on the direct port signs in once more after updating** (the Home Assistant sidebar panel and the access token Home Assistant's own calls use are not affected). Live View reports a failure to start with the name of a built-in error (`RuntimeError`, `OSError` and so on) as before, and `Error` for one named by a library; a failed backup says "Permission denied" or "No space left on device" without the file's name.
- Not changed, on purpose: the Google OAuth client secret stays in `/data/google_drive_settings.json` (the add-on has to read it back, and encrypting it with a key kept beside it would only silence the alert), and the text of a refused or damaged backup, which is wording this add-on writes for the person at the screen. Those two alerts need dismissing in GitHub's Security tab.

- Renaming a camera no longer rewrites the camera name on every clip it ever recorded. Clips, their analyses and queue entries, security events and rating records now keep the name the camera had when it recorded them, so the Library's camera list still shows the old name for old clips and a new camera that later takes the old name does not inherit them. Only what describes the camera as it is today (its battery history, enrolled faces and the ratings used to tune it) follows the rename. What the camera has learned (ratings, corrections, its normal-activity baseline and the thresholds drawn from them) is looked up under its current name, so rating or re-analyzing a clip from before the rename still teaches the right camera and never starts a second one; analyzing such a clip still reports the clip's own camera name. A rename that changes only capitals (`Front door` to `Front Door`) still relabels everything, since it is the same camera. This applies to renames from this version on: a library that was already merged under one name by an earlier rename cannot be split back out, because nothing recorded which clips came from which name.

- Reviewed the whole vision pipeline (BCD-57: object detection and tracking, depth, contact segmentation, pose, audio, face recognition, the security layer and the remote detection backend) and fixed the one defect that was a plain bug. Preparing the prompt's frames (contrast enhancement plus denoising, only when Enhanced Detection is on) ran on the same thread as the web server, so for the seconds it took on a slower board every page, Live View segment and sign-in request waited; it now runs in a worker thread like every model stage. What it produces is unchanged. The rest of the review changed nothing on purpose: detection, thresholds, security rules and the face bypass were left exactly as they are, because each is either measured or safety-critical. Two things it found are written up for a decision rather than changed: the temporal scan can use fewer frames than `ai_temporal_scan_frames` (a stride of whole frames keeps durations exact, so 13 frames with a cap of 12 scans 7), and `ai_cv_concurrency` above 1 has no effect on clip analysis, which is serialized.

- BCD-61: an empty Library no longer looks like lost clips. The Library opens on **This week**, so when nothing was recorded in the last seven days (or any other filter matches nothing) it showed only "No clips found", which reads exactly like a library that had been wiped; Home Assistant's own sidebar counts, which ignore the filter, still showed every clip. The empty grid now says how many clips the library holds, names the range that is empty ("There are none in the last 7 days") and gives the date and time of the newest clip, with **Show all time** and **Clear all filters** buttons. `/api/stats` gains `newest_clip_at` (the newest clip the Library can list, empty when there is none) to supply that. The Library's list and counts themselves were checked and are not at fault: with 40,000 clips the first page, the date filters and the statistics each answer in about a tenth of a second or less, and clips stored with a `Z`, a `+00:00`, a local UTC offset or no offset at all are all found by the date filters. Reconnecting Google Drive does not touch the clip list either: nothing in the Drive code changes a clip's date, source or archived flag, or deletes a row. If **This week** really is empty, the add-on has not stored a clip for seven days, which points at downloading (the Status tab's last download and Blink connection, and the add-on log), not at the Library.
- BCD-61: **new clips are downloaded again.** Since about 19 November 2026 Blink's cloud returns an empty list for new recordings from the clip list `blinkpy` reads (`/api/v1/accounts/<id>/media/changed`, blinkpy issue 1354): the request succeeds, nothing is logged as an error, and nothing new arrives, so the Library eventually looks empty (the reporter's showed 3,591 clips, none from the last seven days). The add-on now asks Blink's newer clip list (`/api/v4/accounts/<id>/media`, new module `clip_list_v4.py`) first and falls back to the old one when it is unavailable or empty; the first time the newer list works it looks back 30 days once, so clips recorded in the gap are fetched (already saved ones are skipped, and a clip's own id keeps a clip from being downloaded twice). Download URLs are reduced to a path, so the sign-in token is only ever sent to Blink's own server. **This is a temporary workaround, marked as one in the module, to be deleted when `blinkpy` reads the newer list** (a note for a blinkpy change is in the project files). It is built from reports on the blinkpy issue, not tested against a live Blink account.
- BCD-61: the add-on now says when Blink goes quiet. If Blink lists no new clip for 12 hours while saved clips exist, the Status tab shows a warning, a "Newest clip" row shows when the last one arrived (`newest_clip_at`), the log carries one warning, and a Home Assistant notification is sent once per silence and again only after clips have flowed again. A poll whose clips were all removed by your filters (cameras, motion only, minimum duration) is also logged, so that cannot be mistaken for Blink being silent.
- BCD-61: the Library no longer looks empty because of archiving or a quiet feed. It lists archived clips too (marked **Archived**; `GET /api/clips?archived=all`, while `archived=1` still lists only archived ones for the Storage tab), plays one by taking it out of its monthly ZIP into `/data/archive_cache` (20 most recently opened kept; not part of backups), and when the untouched default range **This week** is empty it opens on all time with a notice instead of an empty grid. A regression test covers the reported case: Blink returns nothing, the archiver has run, and the Library still lists every older clip.
- BCD-62: **Load more…** no longer loses its clips. A background refresh of the Library (after rating a clip, for example) replaced the whole grid with the first page, dropping everything added with **Load more…** and the scroll position with it. It now swaps the first page in place and keeps the rest, without repeating a clip.
- BCD-61: the Library's **This week** and **This month** filters now start at a local midnight, like **Today**, **Yesterday** and the Status tab's This week count. They used to start exactly seven (or thirty) days before the current moment, so the Library and the Status tab disagreed about the first hours of the oldest day. A new test runs the day, yesterday and week counts at the turn of a month and of a year (1 December, 1 January and a leap day, in a UTC-4 timezone) and finds the same clips the filter does; the month change itself does not move any clip out of the Library. Archiving is by age (`archive_after_days`), so on 1 December with a 30-day setting it correctly moved clips from before 1 November into the monthly ZIPs and left newer ones alone.
- BCD-63: a Security Feed snapshot that Blink was still writing no longer logs a WARNING. The add-on holds back a picture that ends early, asks Blink again and shows the whole one, so the first notice ("is not a whole picture") is now INFO. The WARNING remains for when every ask fails and no whole picture can be shown.
- BCD-64: a stale local-storage manifest is now asked for again instead of being logged as an error. When Blink answers a manifest request with "Manifest stale, please rerequest" (code 2102), the add-on waits two seconds and requests it once more, and blinkpy's `ERROR` line for that answer is logged at INFO. If the second request is also stale, the add-on logs one warning and tries again on the next poll. This only affects sync modules with USB storage and `download_local_storage` on.

### Dependency Updates

- Face recognition can now run on OpenCV instead of facenet-pytorch, which has not had a release since April 2024 and is installed with `--no-deps` because its pinned Pillow will not build on Python 3.13. The new `ai_face_recognition_backend` option (`facenet`, the default, or `opencv`) selects it: `opencv` uses YuNet to find faces and SFace to recognize them, both run by `opencv-python-headless`, which the add-on already ships and which needs no PyTorch. **Nothing changes unless you opt in**: `facenet` is the default, its thresholds and the suspicious-flag bypass are untouched, and an existing install keeps working with every enrollment it has. The two backends describe a face with different numbers (128 against 512) that cannot be compared, so each enrolled photo now records which model made it (a new `face_enrollments.model` column, existing rows read as FaceNet's), photos from the other backend stay on the Biometrics tab marked as not in use, and people have to be enrolled again after switching. The OpenCV backend is experimental: its thresholds are conservative choices above OpenCV's published SFace figure, not measurements on camera footage, so it never sets an unclear face aside (`ai_face_recognition_ignore_unclear_faces` has no effect with it), and the Biometrics tab says so. Its two small model files are downloaded once, from OpenCV's model zoo at a pinned commit, into `/data/model_cache/opencv_faces/` (the file sizes are checked, but the zoo publishes no hash to verify them against, so the add-on logs each file's SHA-256). `/api/ai/faces` gains `backend`, `backend_measured` and a per-photo `other_backend`. The other packages the Dockerfile pins were checked against PyPI on 2026-11-22: OpenCV 5.1.0.95 and `lap` 0.5.14 are the latest releases, and Transformers 5.23.0, Ultralytics 8.4.215 and `filelock` 4.2.12 are one release behind a version published that week, so facenet-pytorch (last release 2024-04-29) is the only one that has stopped being developed.

- Deprecated YOLO11 for object detection and pose (BCD-4). YOLO26 has been the default since an earlier release, and YOLO27 is announced but not released: as of ultralytics 8.4.216 its README says models are "not yet available" and its list of downloadable weights has no `yolo27` entry, so it is not offered yet (a choice that could only fail to download would be worse than none). `yolo11n/s/m/l/x.pt` and `yolo11n/s/m/l/x-pose.pt` **keep working and stay in the options' lists**, because Supervisor refuses a saved value its schema does not list and removing them would stop the add-on starting for anyone who chose one. What changes: while one is in use (Enhanced Detection on, the local detection backend, and for pose the pose switch on), the add-on logs a warning at start-up naming the option and the same-size YOLO26 file to switch to; the Object Detection Model and Pose Model descriptions in all six languages, `config.yaml`, DOCS.md and CLAUDE.md say it is deprecated and to be removed. The add-on never swaps your model for you, since a different model detects differently. Adding YOLO27 once it exists is one entry in `model_catalog.YOLO_CURRENT_GENERATIONS`, the two schema lists and the translations, and a new test fails if the schemas and that list ever disagree.

- Updated vue to 3.5.46
- Updated @types/node to 26.6.11
- Updated @vitest/coverage-v8 to 5.1.2
- Updated vitest to 5.1.2
- Updated typescript-eslint to 8.74.0
- Updated anthropic to 2.14.0
- Updated openai to 3.59.0
- Updated PyYAML to 6.0.4
- Updated ultralytics to 8.4.219
- Updated transformers to 5.24.1
- Updated torch to 2.15.0
- Updated torchvision to 0.29.2
- Updated filelock to 4.3.1

### Release Workflow

- Updated the add-on to version 6.2.3 (add-on manifest, Python package, web UI About dialog and the npm package files).

## 6.2.2

### Bug fixes

- Face recognition no longer retries a failed model load on every frame, and the Biometrics tab now says when it has failed. A model that could not be loaded (a download blocked by the network, a package missing, a CPU PyTorch cannot run on) used to be attempted again for each frame of each clip, holding up analysis and logging a full traceback every time, while the tab gave no sign that nothing was being recognized. The load is now retried after a minute, then at doubling gaps up to an hour (a scan on the Biometrics tab retries at once), the log carries one warning per distinct reason, and the tab shows the reason and what it means for clips. The `/api/ai/faces` response gains a `models` field for it. Recognition itself, its thresholds and the suspicious-flag bypass are unchanged. The retry timings are judgement calls, not measurements.
- Object detection no longer retries a failed model load for every clip, and the AI tab now says when it failed. A YOLO model that could not be loaded (a blocked download, a missing `ultralytics` package, a CPU PyTorch cannot run on) used to be attempted again for each clip, holding up analysis and logging a full traceback every time. A failure waiting cannot fix is not retried until the add-on restarts; any other is retried on the same minute-then-doubling schedule as face recognition, and the AI Connection card shows the reason and when the next attempt is. Face recognition's loading now shares this code, so one failed reason is logged once for both. `/api/ai/status` gains `vision_stages`. Detection results, thresholds and the Hugging Face detection backend are unchanged.
- Pose estimation no longer retries a failed model load for every clip either. It uses the same load handling as object detection and face recognition: a missing `ultralytics` package or an incompatible CPU is reported once and not retried until restart, anything else backs off from a minute to an hour, and the AI Connection card shows the reason. Posture results and the pose model setting are unchanged.
- Depth estimation uses the same load handling: a failed load is no longer retried for every frame, the log carries one entry per distinct reason (a rejected Hugging Face token is reported as an error once, and not retried until restart), and the AI Connection card shows the reason. Depth results and the depth model setting are unchanged.
- Audio analysis now backs off after a failed model load instead of retrying on every clip. It already logged a failure only once, but still attempted the load again (in the background) for each clip. A missing `transformers` package, an incompatible CPU or a rejected Hugging Face token is not retried until restart, anything else backs off from a minute to an hour, and the AI Connection card shows the reason. Sound labels, the audio model setting and the sound events are unchanged.
- Contact segmentation (SAM2) uses the same load handling, which makes it every optional vision stage: a failed load is no longer retried for every frame, one entry per distinct reason is logged (a rejected Hugging Face token once, as an error), and the AI Connection card shows it. Contact verdicts and the security rules built on them are unchanged. The Hugging Face detection backend loads no model here and is not affected.
- Closed the remaining critical and high CodeQL alerts without changing what the add-on does for anyone using it as intended. A fine-tune id is now checked to be a plain identifier (letters, digits, `_` and `-`) before it goes into a Moondream request address, and one that is not is treated as not found rather than sent. The vehicle and asset snapshot files, and the Storage tab's delete-archive action, now work from a path the add-on resolved or recorded itself: a snapshot path is checked to be inside its own folder after symlinks are resolved, and an archive is deleted using the path the library holds for it instead of the text in the request. An `X-Ingress-Path` header that is not a plain path (Supervisor always sends `/api/hassio_ingress/<token>`) is now ignored instead of being written into the page, as well as being escaped. One test asserted a web address with a substring check and now compares the whole address. Left alone on purpose: the Google Drive client secret stays in `/data/google_drive_settings.json` (the add-on has to read it back to talk to Google, and `/data` is private to the add-on), and the empty `password` default in `config.yaml` (Supervisor requires the option to have a default).
- Cleared the medium-severity CodeQL alerts that can be fixed without changing what the add-on does. Camera names, clip ids, usernames and similar outside text are now written to the add-on log with any line break spelled out, so one cannot start a second, forged-looking log line (new `log_text.py`). When Live View fails to start for a reason the add-on does not word itself, the browser is now shown the kind of failure (for example `RuntimeError`) and told the add-on log has the details, instead of the library's own error text; the log carries the full error as before. One test no longer binds a socket to every network interface. Left alone on purpose: the sign-in cookie, which holds the username base64-encoded and signed, so nothing in it can break out of the cookie, and the Backup & Restore error texts, which are the add-on's own wording or the operating system's reason (such as a full disk) and are shown so the person can act on them.
- Cleared the remaining low-severity and note CodeQL alerts with no change to what the add-on does. Every `except` that deliberately ignores an error now says why in a comment, two methods no longer mix `return <value>` with falling off the end, a Protocol stub and a few test statements that only awaited a task now say so, and test assertions that made a request inside the `assert` now make it first. Private constants and messages that sibling modules share are listed in an `__all__` (a list of names, nothing is imported by it), and the unused `_LOGGER` in fifteen modules that never log is gone, together with the `import logging` it needed wherever nothing else used it. Left alone on purpose: the two `TYPE_CHECKING`-only imports between `face_outcomes.py` and `vision/faces.py`, which never run and so cannot form an import cycle, the test whose `__bool__` raises `AttributeError` on purpose to check the fallback, and the `filename_format` option, which is free text a person writes and is already checked, with a warning, when a clip is named.

### Dependency Updates

- Updated the development and CI Python pin to 3.13.18. The Home Assistant container continues to use Debian Trixie's Python 3.13; its patch release is supplied by the base image's configured Debian packages. CI continues to check Python 3.14 separately.

### Release Workflow

- Cleared the CodeQL alerts raised on the Playwright setup scripts, the build's gzip step and two frontend files, with no change to what the add-on does. The scripts that wait for the add-on's page in Home Assistant now compare the address as text instead of building a regular expression from the add-on's name, the gzip step reads the asset folder once instead of checking each file and then using it, the navigation tab list moved into its own module (`components/layout/tabs.ts`) so the `?tab=` check in `App.vue` can be followed by static analysis, and the Live View tab reads its unmount flag through a function after the await that a bare read of the variable made look dead.

## 6.2.1

### Bug fixes

- Stopping the add-on no longer logs `Failed to restore the pool connection floor; retrying` with a traceback. The bundled database stops while the add-on is still shutting down, and the database connection pool answered by trying to reconnect in the background and warning each time. The pool now makes its first connection at start, as before, but no longer keeps a minimum number of connections open: a query that needs one reconnects when it runs. Nothing changes in the add-on's settings or UI.

### Google Drive

- When Google stops accepting the saved Google Drive sign-in, the add-on no longer forgets everything and goes quiet. Backups stop as before, but you now get a **Google Drive Disconnected** notification in Home Assistant (sent even if `notify_ha` is off, and replaced rather than repeated after a restart), the Google Drive card says so, and its button becomes **Reconnect Google Drive**. Clips waiting to upload stay queued, and the account and your backup folder are remembered, so reconnecting resumes into the same folder; signing in as a different account forgets the folder, as it belongs to the old one.
- The add-on also keeps trying the saved sign-in in the background, first after five minutes and then at longer gaps up to once an hour, and carries on by itself if Google accepts it again, replacing the notification with **Google Drive Reconnected**. The retry timings are judgement calls, not anything Google documents.
- **Disconnect** is unchanged and still forgets everything. No new settings, so nothing to add to the translations. `/api/storage/gdrive/status` gains a `needs_reauthorization` field.

### Security Assistant

- The assistant can now find a specific clip. Before each question is sent, the add-on reads it on this machine (no model, no cost) for a camera name, a time (*today*, *yesterday*, *last night*, *this morning*, a number of days), *flagged* or *starred*, and the words that describe what happened, and searches the stored AI descriptions and the objects the detector saw for them. The best matches are added to the report as **Clips matching your question**, and the section says what was searched, so an empty result is not mistaken for "nothing happened". A question with none of those is answered from the report exactly as before.
- Each clip in the report now also lists the objects the detector saw and the sounds it heard. Nothing new leaves the device beyond that text: no picture, face data or enrolled name, and the question's words reach the database only as values. No new settings, so nothing to add to the translations.

### Sync Module

- The Sync Module tab can now arm or disarm the whole system, or one sync module, on a schedule: pick Arm or Disarm, a time and the days of the week, with presets for every day, weekdays and weekends. Times follow the add-on's own clock, which the card shows. A schedule runs at most once a day and only within five minutes of its time; if Blink refuses, it is retried and then reported with a Home Assistant notification, and if the add-on was not running it is marked missed rather than run late. A new or changed schedule starts from now. Each row shows what it last did. The list is saved in `/data/arming_schedules.json` and is part of a Backup & Restore. No new add-on option, so nothing to add to the translations. New routes: `GET`/`PUT /api/sync-modules/schedules`.

### Dependency Updates

**Frontend**

- Updated @playwright/test to 1.65.1 (and playwright in the root e2e project)
- Updated @primeuix/themes to 3.1.1
- Updated primevue to 5.0.5
- Updated @vitejs/plugin-vue to 6.0.11
- Updated jsdom to 31.0.1
- Updated typescript-eslint to 8.73.0
- Updated vitest and @vitest/coverage-v8 to 5.1.1
- Updated @vue/test-utils to 2.6.0
- Updated eslint to 10.15.0 (frontend and the root e2e project)
- Updated prettier to 3.10.1

**Backend**

- Updated anthropic to 2.10.0
- Updated openai to 3.55.0
- Updated numpy to 2.5.5
- Updated python-slugify to 9.2.0
- Updated pytest-asyncio to 1.5.0
- Updated ultralytics (floor and Docker image pin) to 8.4.215
- Updated opencv-python-headless (floor and Docker image pin) to 5.1.0.95
- Updated transformers (floor and Docker image pin) to 5.23.0

**Docker image**

- Updated filelock to 4.2.12

**CI tooling**

- Updated ruff to 0.17.5 in CI and in the pin CLAUDE.md tells contributors to match
- Updated npm to 12.2.3, in the image's frontend build stage and in CI

Not updated, on purpose: TypeScript 7 (typescript-eslint 8 supports TypeScript below 6.1) and Video.js 10 (a rewrite of the player's API, which the clip modal is built on) stay on their current major versions. Prettier 3.10 re-wrapped a few lines of Vue templates and a refused `play()` on Space in the clip modal now has a test; neither changes behaviour. The opencv-python-headless 5.1 calls the add-on uses were checked to give identical output to 5.0 (decode, colour conversions, CLAHE, denoising, histogram, resize, dilate, encode).

### Release Workflow

- CodeQL now analyses the Python and TypeScript code and the workflow files on every pull request, on `main` and weekly, and lists what it found in the job log and summary as well as under Security > Code scanning. It runs as a workflow, so GitHub's default setup for code scanning has to be off.
- A new **Workflow security** check runs zizmor over the workflow files and fails on any finding. To pass it, every action in every workflow is now pinned to a full commit SHA (the version stays in a comment), every checkout stops keeping its credentials, and the few places that put a `${{ }}` expression straight into a shell script, among them the release tag name in the image build, pass it through an environment variable instead. The pinned `npm install -g npm@...` steps are marked as deliberate.

- SonarCloud's issues now have a job of their own, **SonarCloud Issues**, so a pull request shows it failing, with the issues listed, apart from the scan having run. The scan job hands the scanner's report of the analysis (a project key and two URLs, no token) to it as an artifact. It lists, besides the open issues on the new code (which still fail a pull request), the security hotspots still to review and the issues already open on the branch the pull request merges into, so those can be fixed along the way; neither decides the result, and SonarCloud has no analysis of a ticket branch, so on a stacked pull request the second list says so instead of listing anything.
- A new **Clear old caches** workflow keeps the repository's Actions caches from filling its allowance: a pull request's caches (the image's build layers, npm and pip) are deleted when it is closed, a weekly run deletes the ones nothing has used for three days, and it can be run by hand from the Actions tab. Main's own caches are left alone.

## 6.2.0

### Security Assistant

A new **Security Assistant** tab: a chat that answers questions about your security system in plain language. Ask what was flagged overnight, which cameras have low batteries, whether the system is armed, or how face recognition is doing, and it answers from the add-on's own records and links the clips it mentions (they open in the Library player without leaving the tab).

- **Which model.** It uses the AI provider you set in the Configuration tab (`ai_provider`), never the escalation provider. The model it uses is chosen separately from the gear button on the tab, from the list the provider itself reports (no typing, so no typos), and is independent of the main model that analyzes clips. The same dialog sets how far back it looks (1 to 30 days, 7 by default). Anthropic, OpenAI, Hugging Face and Ollama (local and Cloud) can answer; Moondream and Replicate cannot, and the tab says so. There is no new add-on option, so nothing to add to the translations.
- **What it can see.** System status, the library and per-camera totals, sync modules and camera arming, battery health and history, security events and marked-asset activity, face-recognition counts, and the most notable and most recent clips with their one-line summaries.
- **Local-only face data.** Questions are text only: no frame, thumbnail or picture is ever sent, no face photo, crop or embedding is read, and face recognition reaches the model only as counts. Every enrolled person's name is replaced with "a household member" in the report, the question and the conversation so far before anything leaves the add-on.
- **Several chats.** Start a **New chat**, rename a chat or delete it from its menu; each has a small name listed in a side list, and the first question names a new chat. Chats are saved in the database and appear on every device.
- **Cost.** Each question's tokens are recorded and shown on the AI Usage tab as Assistant Questions, Assistant Tokens and Assistant Cost, included in the totals and the per-model and daily tables, without counting as analyzed clips (Avg. Cost / Clip is unchanged). The spend is kept when a chat is deleted and Clear Stats resets it.
- **Backup & Restore.** Chats, the assistant's token record and its settings file (`/data/assistant_settings.json`) are carried in a backup. A restore only adds: a chat already here is left exactly as it is, and nothing is added twice.
- Its routes are not reachable with the access token Home Assistant's own calls use.
- Limits: 1,000 characters a question, 200 messages a chat, 50 chats, the last 8 messages sent as history, one question answered at a time, and three minutes at most for an answer.

### Bug fixes

- Importing a pre-5.0.0 SQLite library reads each row as a plain dictionary rather than indexing a `sqlite3.Row` by column name. SonarCloud flagged all 14 of those accesses (rule `python:S6663`). The import behaves exactly as before; nothing changes in the add-on's settings or UI.

### Dependency Updates

**Backend**

- Updated anthropic to 2.8.0
- Updated openai to 3.49.0
- Updated ultralytics to 8.4.210

**Frontend**

- Updated eslint-plugin-vue to 10.12.1
- Updated typescript-eslint to 8.72.2
- Updated vite to 8.3.8

**Docker image**

- Updated setuptools to 84.2.1
- Updated wheel to 0.48.0
- Updated filelock to 4.2.10
- Updated lap to 0.5.14
- Updated transformers to 5.22.2
- Updated ultralytics to 8.4.210
- Updated kestrel to 0.9.2
- Updated moondream to 2.6.1

### Release Workflow

- The CI step that fails the `SonarCloud Scan` job on new SonarCloud issues (added with the Security Assistant) is replaced by a tested version, `scripts/ci/sonar_new_issues.py`. The scanner only uploads its analysis and exits, so the job used to pass while sonarcloud.io showed new issues on the PR. The step waits for SonarCloud to finish processing, then prints each open new issue with its rule, `file:line`, message and a link, in the job log, the job summary and as annotations on the PR, and fails the job for a pull request that has any. A push to `main` lists them without failing, it skips with a notice when `SONAR_TOKEN` is not available, it fails with a distinct message if SonarCloud cannot be queried rather than passing silently, and it also prints failing quality gate conditions, which do not decide the result. The add-on itself is unchanged.

## 6.1.8

### Bug fixes

- The object chips in the Library clip view could count one parked car more than once: a clip with 6 cars in it showed 8. The detector's tracker gives a car a new identity when it loses sight of it for a few frames and finds it again, and each identity was counted. Two identities whose boxes sit in the same place, and that were never in the same frame, now count as one. This applies to everything except people, who are still counted by the tracker's identities so the chips agree with the security events. No setting changes, and the security events are not affected.
- The count is worked out when a clip is opened, so clips analyzed before this update show the corrected number too.

### Dependency Updates

- Updated npm to 12.2.2, in the image's frontend build stage and in CI.
- Updated trivy to 0.76.2 in the CI and release workflows.

### Release Workflow

- A release no longer adds three `sha256-…` entries to the image's package page on GitHub. They were the build provenance attestations, which the 6.1.7 release workflow also pushed to the registry, where each one is listed as a package version of its own. The attestations are still made and signed, and are kept in the repository's attestation store on GitHub, which is where `gh attestation verify` looks.
- The command under "Verifying the release image" in DOCS.md named the image tag without its `v`. The published tags are `v6.1.8`-style.
- The add-on itself is unchanged by either.

## 6.1.7

### Pricing

- GPT-6 Luna now has a price, so the AI Usage page shows its cost instead of only its tokens. The price is OpenAI's standard rate: $0.10 per million input tokens and $0.50 per million output tokens.
- GPT-6.1 Sol and Terra now have prices too: $2 / $10 and $1 / $5 per million tokens at the standard rate, checked against OpenAI's pricing page on 2026-11-09.
- GPT-6 Sol, GPT-5.3 Codex and GPT-5 Search API now have prices too, at their standard token rates: $2 / $10, $1.75 / $14 and $1.25 / $10 per million tokens, checked against OpenAI's pricing page on 2026-11-09. The Search API's per-call fee is not included.
- Claude Opus 5.5 was priced at Opus 5's $5 / $25 rate on the AI Usage page. It is now $4 / $20 per million tokens.
- Claude Sonnet 5.5 now has its own price entry, $2 / $10 per million tokens, the same as Sonnet 5.
- Claude Haiku 5.5 now has a price, $0.10 per million input tokens and $0.50 per million output tokens for prompts up to 100K tokens. Above 100K tokens the rate is higher, which the price table does not model.

### Storage: a Refresh button for Google Drive

- Once Google Drive is connected, its card on the Storage tab has a **Refresh** button. It re-reads the account, the quota, the backup queue and the folder list, so a folder created in another open tab appears without reloading the page.
- A folder made in Google Drive's own website still does not appear in the folder browser, because the add-on's `drive.file` permission only covers folders it creates. DOCS.md explains this under Storage Tab — Google Drive Backup.

### Release Workflow

- Each published release image now gets a build provenance attestation: one for each architecture image, and one for the multi-arch image that Home Assistant pulls. The release workflow signs them and pushes them to the registry beside the images, which are not changed. The DOCS.md section "Verifying the release image" shows how to check one.
- An attestation step that fails does not stop the release. It shows as failed in the workflow run, and the images are still published.
- The add-on itself is unchanged apart from its version number.

### Bug fixes

- The audio analysis no longer reports "an animal" from AudioSet's general "Animal" label on its own. The classifier can rate that label above its floor on a clip with no animal in it, so a quiet clip could be described as having one. A specific animal sound, such as a dog, a cat or a bark, is still reported when it is heard.

## 6.1.6

### Code Quality

- Fixed the 19 open SonarCloud findings, all in the web UI, without changing what the app does.
- Replaced `a && a.b` and `!a || a.b` guards with optional chaining in the Assets zone canvas, the Vehicles zone picker, the Security Events timeline, the AI analysis and camera configuration saves, the Vehicles save, and the adaptive learning card.
- Marked the fire-and-forget calls in the face scanner and the two-factor sign-in overlay explicitly with `void`.
- A rejected play request from the clip modal's Space shortcut is now caught, instead of being left as an unhandled promise rejection.
- The activity chart sorts its dates with an explicit `localeCompare` comparison. The dates are ISO format, so their order is unchanged.
- The Google Drive folder browser reads the current folder with `.at(-1)`.
- Decorative SVG overlays and icons are hidden from screen readers with `aria-hidden`. They had no accessible name before, so no information is removed.

## 6.1.5

### Dependency Updates

# Backend Updates

- Updated anthropic to 2.6.0
- Updated openai to 3.46.0
- Updated python-dateutil to 4.0.0
- Updated ultralytics to 8.4.208 (optional vision extra)
- Updated transformers to 5.22.2 (optional vision extra)
- Synced requirements.txt with pyproject.toml. Its minimum versions for anthropic, openai, python-dateutil and Pillow had fallen behind.

# Frontend Updates

- Updated vue to 3.5.45
- Removed the js-beautify override. @vue/test-utils now depends on js-beautify 2.x itself.

# Dev Dependency Updates

- Updated @playwright/test to 1.65.0
- Updated @vitest/coverage-v8 to 5.1.0
- Updated vitest to 5.1.0
- Updated vite to 8.3.6
- Updated vue-tsc to 3.3.14
- Updated eslint to 10.14.0
- Updated globals to 17.14.0
- Updated jsdom to 31.0.0
- Updated pytest to 9.2.0
- Updated ruff to 0.17.4 in CI, and removed the unused noqa comments it reports.

# E2E Dependency Updates

- Updated playwright to 1.65.0
- Updated eslint to 10.14.0
- Updated globals to 17.14.0

### Frontend Test Fixes

- Updated the RestoreSection upload test for jsdom 31, which gives an element that is not attached to the document no computed style.

## 6.1.4

### Dependency Updates

# Github Action Updates

- Updated trivy to 0.76.1

# Backend Updates

- Updated python-dateutil to 3.0.0
- Updated pillow to 13.0.0
- Updated anthropic to 2.3.0
- Updated openai to 3.41.0
- Updated pytest-asyncio to 1.4.1
- Updated ultralytics to 8.4.189
- Updated transformers to 5.20.2
- Require filelock 4.2.1 or newer to fix CVE-2026-112940.

# Frontend Updates

- Updated @primeuix/themes to 3.1.0
- Updated pinia to 4.1.0
- Updated primevue to 5.0.4
- Updated video.js to 8.24.2
- Updated vue to 3.5.44

# Dev Dependency Updates

- Updated @playwright/test to 1.64.1
- Updated @types/node to 26.6.6
- Updated @vitest/coverage-v8 to 5.0.5
- Updated vitest to 5.0.5
- Updated eslint to 10.13.0
- Updated eslint-plugin-vue to 10.12.0
- Updated js-yaml to 5.5.0
- Updated jsdom to 30.1.3
- Updated typescript-eslint to 8.72.1
- Updated vite to 8.3.5

# E2E Dependency Updates

- Updated playwright to 1.64.1
- Updated eslint to 10.13.0

### Frontend Test Fixes

- Updated PrimeVue Select and Accordion tests for the dependency updates.

## 6.1.3

### Backup & Restore

A new **Backup & Restore** tab saves everything this add-on has learned into one
ZIP and puts it back, so reinstalling the add-on (or Home Assistant itself) does
not start you from scratch. Everything lives under `/data`, which Home Assistant
removes when the add-on is uninstalled; this is the way to keep it.

- **What a backup holds.** The clip library and its AI analysis (clips, analyses,
  object detections, security events, your thumbs-up/down feedback and face-match
  reports), the household's enrolled faces, what each camera has learned (vehicle
  positions, activity baselines, clip-length statistics, scene backgrounds),
  battery history, the AI Usage reset point — and the settings under `/data`:
  camera settings, camera rename history, the protected-vehicle description,
  protected assets, the Security Feed layout, the Moondream fine-tune choice, the
  clip manifest, the list of clips already downloaded from Blink, and the
  reference pictures for vehicle zones and assets. The records are written as
  readable JSON lines rather than as the database's own files, so a backup from
  one release restores into a later one: columns a newer release added take their
  defaults.
- **What it leaves out, on purpose.** Every password and sign-in (Blink, Google
  Drive, this add-on's own sign-in and the access token Home Assistant's calls
  carry), the add-on's options (Home Assistant keeps and restores those itself),
  downloaded models, and the clip **videos** — too large for a backup file, so
  they stay where they are (`download_path`, `/share/blink-clips` by default).
  The two work queues (clips waiting for analysis, uploads waiting for Drive) are
  not carried: the add-on refills them as new clips arrive, and a restored clip
  that was still waiting can be analysed again from the Library.
- **Download it, or send it to Google Drive.** **Download backup** makes the ZIP
  in your browser. **Back up to Google Drive** (once Drive is connected and a
  folder chosen on the Storage tab) puts the same ZIP in a `Backups` folder inside
  your chosen Drive folder. The records are read from one consistent snapshot of
  the library, so a backup made while clips are arriving is still one moment in
  time.
- **Restoring is four steps, none automatic.** Choose the file; read a summary of
  what is in it and exactly what restoring will do; confirm; read what was done.
  The summary is not an estimate: the add-on runs the real restore without
  writing anything, so what it promises is what happens. The add-on refuses to
  restore a file nobody has looked over, even by a direct request.
- **A restore only adds.** What is already here is never overwritten or deleted,
  and running it twice changes nothing the second time.
  A clip whose id is already in the library is left exactly as it is, with its
  analysis, and so is everything in the backup that belongs to it. A clip whose
  video file another record already tracks is skipped rather than doubled — except
  when that record is only the stand-in the library scan made from the file name
  after a reinstall and nothing has been added to it (no analysis, star or tag),
  in which case the real record replaces it. Enrolled faces, camera baselines,
  battery readings and the rest are matched on what identifies them and added only
  where missing. The list of clips already downloaded is merged into the running
  downloader's, so clips you already have are not fetched and analysed again; the
  clip manifest gains only the lines it lacks. A clip that appears while the
  restore is running (the downloader fetching it again) is left as the add-on
  wrote it.
- **Settings are written only where there are none** — or replaced, if you tick
  **Replace settings and pictures that are already here**. They are read when the
  add-on starts, so the report says when to restart it.
- **Verified afterwards.** Every restore ends with checks on its own result: every
  record in the backup was either restored or deliberately left alone, the clips it
  added are really in the library (read back after the change was committed), and
  each file written reads back identical to what the backup held. A restore that
  fails part-way changes nothing: the database part is one transaction.
- **A damaged or tampered file is refused before anything is read into the
  library.** Each part of a backup carries a checksum and a record count, the ZIP
  may hold nothing its manifest does not list, a backup from a newer version says
  so and asks you to update first, and nothing in it can name where a file is
  written.

### Restored clips without their video are kept

The archiver deletes the record of any clip whose video file has gone, and the
start-up check does the same for an archived clip whose ZIP has gone. A restored
record with no video on the device would have been erased — analysis and all — by
the next archive run. Such clips are now flagged (`clips.media_missing`) and both
leave them alone; they come back as records only, with their analysis, stars and
tags, and the flag is cleared at start-up once the video is copied back to its
folder. The summary says how many clips come back without a video before you
restore.

### Enrolled faces in a backup

The Biometrics tab promises that face data never leaves the device. A backup file
is a deliberate exception, so the page now says so: **Include enrolled faces**
(on by default; photos and face data for the people on the Biometrics tab) can be
switched off for a backup that has none, and the Biometrics banner names the
Backup & Restore tab as the one way face data can leave. A backup is not
encrypted; keep it somewhere private.

### Bug fixes

- **Security Feed: tiles that stayed black, or showed only the top of a picture.**
  6.1.2 stopped a tile going black when a refresh *failed*; this is the other
  cause, which nothing ever reports as a failure. blinkpy keeps whatever bytes
  Blink returned for a camera's thumbnail and fetches that thumbnail only once, so
  a picture Blink was still writing when it was fetched (this add-on polls fastest
  right after motion) stayed cached until the camera's next event. A browser draws
  a JPEG that ends early without any error and leaves the rows that never arrived
  empty, so the tile showed its black backing: everything under the top part of
  the picture, or all of it, with no text and no *Couldn't refresh* note. Every new
  image is now decoded in full before the Security Feed serves it. A damaged one
  is replaced by that camera's last whole picture, and the thumbnail is downloaded
  again (up to four times, thirty seconds apart, and only while the latest one is
  damaged) so a picture that was merely unfinished is picked up once Blink has it.
  When Blink never gives a whole one the add-on log says so, once per picture, with
  the reason and the size. Why Blink hands out an unfinished thumbnail is not
  known; the check does not depend on the reason.
- **Security Feed: a tile waiting for its first picture was an empty black box.**
  It now says *Loading snapshot…*. The text on a tile (that, and *No snapshot
  available yet*) is a fixed light colour: the theme's grey was about 4:1 against
  the tile's black in the light theme, under the 4.5:1 minimum.

### Inside

- Uploads to the restore are sent in 4 MiB pieces: Home Assistant's ingress proxy
  reads a whole request before passing it on and refuses one over 16 MiB (limit
  read from Supervisor's source), so a backup sent whole would work on the direct
  port and fail in the sidebar. A piece repeated after a dropped connection is
  recognised and not written twice.
- None of the backup endpoints is reachable with the access token Home Assistant's
  own automations carry.
- `tests/test_backup_catalogue.py` walks the package for every path it keeps under
  `/data` and fails until each is either carried by a backup or listed with a
  reason it is not, the same way the database tests fail for an unclassified table.

### Not yet proven against live accounts

Uploading to Google Drive reuses the Drive client's existing upload and folder
code and was tested against a stand-in for it, not a real Google account. The
chunked restore upload was built to Supervisor's request limit and tested over
real HTTP here, not through a running Home Assistant ingress. Restoring backups
from Google Drive is not built: download the file from Drive and choose it on the
Backup & Restore tab.

## 6.1.2

### Two new AI providers: Hugging Face and Replicate

Both are cloud providers, billed to your own account with them, and both are
available as the main provider and as the tier-2 escalation provider.

- **Hugging Face (`ai_provider: huggingface`).** Uses Hugging Face Inference
  Providers: one token, and any vision model the providers behind it currently
  serve (Qwen, Gemma, GLM and more). `huggingface_api_key` takes a token with the
  *Make calls to Inference Providers* permission — left blank, the existing
  `hf_token` is used, so one token can serve both. `huggingface_model` is
  `org/name`, optionally with a routing suffix (`:cheapest`, `:fastest`, or a
  provider such as `:novita`). **Fetch Models** lists the vision models available
  right now, cheapest first, with their price per million tokens, and the AI Usage
  tab prices the tokens from the same catalog (an estimate: which provider serves
  a request is Hugging Face's choice; a backend currently running a model free of
  charge is priced at $0). A backend that refuses a response schema is asked
  again without it, and when a provider's error says a model takes only one image
  per request, the log names the fix (`ai_frame_strategy: sequential`).
- **An answer cut off by the token limit is a failed call, never a verdict.** Many
  models in Hugging Face's catalog think before they answer and can use the whole
  1,024-token allowance. A reply that stops mid-JSON would otherwise be read by the
  keyword fallback and recorded as "not suspicious"; it is now reported in the log
  and the clip is retried like any other failed call. (A complete answer that
  happens to end at the limit is kept.)
- **The health check is gentle with Hugging Face.** It asks the Hub's `whoami`
  endpoint, which Hugging Face's own client documents as rate-limited on purpose
  and tells callers to cache, so a good result is reused for ten minutes (a
  failure is rechecked after thirty seconds).
- **Replicate (`ai_provider: replicate`).** Uses Replicate's official vision
  models. `replicate_api_key` is the API token and `replicate_model` an official
  model written `owner/name` (default `openai/gpt-4o-mini`). Replicate models name
  their inputs differently — Gemini `images`, GPT `image_input`, Claude one
  `image` — so the add-on reads the model's own input schema and arranges the clip
  to fit it. A model that takes one image is asked once per frame and the most
  alarming answer is kept. Replicate's API carries no prices, so the AI Usage tab
  estimates cost from the per-token rates on each official model's page (copied
  in on 2026-10-12, so they can drift; `openai/gpt-5.6-sol` is left unpriced
  because its page's promotion text and billing data disagree). Token counts come
  from the prediction's optional `metrics`; a model that reports none shows no
  tokens rather than an estimate.
- **Free is not free.** Hugging Face's own pricing page lists *no* monthly credit
  for free accounts (PRO includes a small amount; everything else is
  pay-as-you-go), and Replicate bills every account. A Hugging Face request it
  will not bill (HTTP 402) is reported as exactly that, stops the batch, and
  leaves the clips queued so topping up resumes them; Replicate's documented rate
  limits tighten as an account's credit runs low, which shows up as rate-limit
  warnings and likewise leaves the clips queued. The Models tab has the Hugging
  Face and Replicate cards with documentation and pricing links.
- **Not yet proven against live accounts.** Both providers were built from the
  services' published APIs and catalogs and tested against stand-ins for them. The
  default model for each was chosen from the live catalog, not benchmarked on
  security footage — judge a model on your own clips.

### Object detection can run on Hugging Face (opt-in)

For hardware that cannot run the detector, **`ai_vision_backend: huggingface`**
(with `ai_remote_detection_model`, default `facebook/detr-resnet-50`) sends the
object-detection stage to Hugging Face's serverless inference. It is off
(`local`) by default, and with it off nothing changes.

- **Only detection can move.** Hugging Face's serverless tier serves object
  detection (DETR) but no depth-estimation model, no box-prompted segmentation
  model and no pose model. In this
  mode depth estimation and contact segmentation are not run — and not loaded, so
  they do not weigh on the hardware this is for; the AI is told that evidence was
  unavailable. Pose estimation, face recognition and audio analysis stay on this
  device under their own switches.
- **It uploads the sampled clip frames.** Enrolled photos, face data, names and
  audio never leave the device, and face recognition is never remote. But the
  frames can show faces, so this is announced in the log at start-up, shown on the
  AI tab, and stated on the Biometrics tab's privacy notice while it is on. If you
  chose a local AI provider to keep footage at home, this sends detection frames
  out again.
- **Boxes without tracks.** The server returns no track ids, so continuity between
  frames is inferred from box overlap and marked as inferred. The tracking hint is
  not produced, "N separate people" is not raised, event confidences are lower, and
  routine door use cannot clear a clip (a warning says so at start-up if it is on).
  The 0.5 confidence floor is this add-on's own choice (sent as the task's
  documented `threshold`), not a value measured on footage like yours.
- **A frame that cannot be examined fails the clip's detection** instead of
  reading as an empty driveway. Transient failures are retried; a refused token or
  an empty balance is not, and the log says which it was — even when a gateway
  answers with a web page instead of JSON. The request is Hugging Face's
  documented JSON form (base64 image plus a `threshold`), not raw bytes.

### Bug fixes

- **Hugging Face and Ollama-registry model ids were priced as OpenAI models.**
  Pricing matched a model id by substring, so any `org/name` containing `o1`, `o3`
  or `gpt-4o` took OpenAI's price — `Sao10K/L3-8B-Stheno-v3.2` came out at o1's
  $15/$60 per million tokens. An id with a `/` in it is never an OpenAI or
  Anthropic id and is no longer matched against their tables.
- **Security Feed: a tile could turn black and flicker.** Every refresh asked for
  each camera's snapshot again by pointing the tile's `<img>` at a new address, and
  a browser drops the picture an `<img>` was showing the moment its next load
  fails. So one failed request (Blink throttling the thumbnail, a dropped
  connection) replaced that tile's picture with a black box until the next refresh
  happened to work. Each tile now fetches the snapshot first and swaps it in only
  once it has arrived whole; if a refresh fails it keeps showing the previous
  picture, with a small *Couldn't refresh* note on it until the next one succeeds.
  A tile that has never had a picture still says *No snapshot available yet*.
  Related fixes on the same path: a snapshot download cut off part-way through
  (`ClientPayloadError`) or an empty one was served as a 500 or an undrawable image
  and is now reported as no snapshot; and a background reload of the tab (a camera
  renamed, the sidebar's Refresh button) no longer swaps the whole grid for a
  loading spinner and rebuilds every tile.

### Other

- The Models tab's provider count and the AI tab's model picker know the new
  providers (no *Best* star for either: Hugging Face's list is sorted by price and
  Replicate's is a roster, neither a ranking), and `hf_token`'s description now
  says what else it does.
- The option labels and descriptions are translated into every supported language.
- No other provider's behaviour changes. `price_for_model()`/`refresh_pricing()`
  are new optional hooks on the shared analyzer base (the defaults are the old
  static-table lookup), and a test now builds all eight providers through the real
  factory and the real usage route to hold that.

## 6.1.1

### Front door: coming and going no longer alerts (opt-in)

A camera that watches the front door alerted on almost every ordinary arrival
and departure. The person unlocking a door has their back to the lens, so the
face bypass has nothing to work with, and an AI model that cannot see what their
hands are doing at the lock hedges with a low-confidence "suspicious". What the
owner means by suspicious is different and describable: someone hanging around,
working at the lock for a long time, trying the handle and leaving. This version
teaches the add-on that difference.

- **New `ai_routine_door_use_enabled` option, off by default.** With it off
  nothing changes: no new event, no prompt text, no cleared flag. With it on,
  and a door marked on the Assets tab, the add-on looks at how each person used
  the door. A person who was at the door and was then **not seen again for the
  rest of the clip** went through it; a person who **starts at the door and
  moves clear of it** came out of it. Either is recorded as a `door_used`
  event, worded "consistent with going through it" — the shape of the movement,
  never who it was.
- **It has to be provably brief, and that is how it copes with frames that are
  far apart.** The time seen at the door is only a lower bound: someone may have
  arrived just after one frame and left just before the next. A visit counts as
  brief only when the time seen *plus one frame interval at each end* is still
  under 12 seconds — the same limit that makes lingering a flag. At 1 s between
  frames (a typical 10 s clip) a stay seen over ten frames qualifies; at 4 s only
  one or two sightings do; at 6 s only one. The wider the spacing, the less it
  will vouch for, so it errs toward leaving the model's verdict alone.
  `ai_temporal_scan_frames` is the knob for long clips.
- **More than dwell time.** A visit must be one continuous stay by a tracked
  person seen at least three times; the depth stage must not have placed them
  elsewhere; and the sighting that ends (or starts) the visit must be clear of
  the picture's left, right and bottom edges, so that walking off the side of a
  zone drawn over the whole porch is not mistaken for going indoors. Leaving the
  door and coming back — trying a handle, stepping away, trying again — is not
  one visit.
- **It only acts when the visit is the whole story.** Exactly one visit, by the
  only person in the clip (tracked or not), with nothing else going on: no
  lingering, nothing at or above the suspicious band, nothing about another
  asset, and evidence quality that is not "weak". Anything it does not
  recognise as part of a visit — a sound of breaking glass, a second person, a
  parcel carried off — stops it, including event types added in future.
- **The AI is told, and a hedge is cleared.** The prompt says what tracking
  found and no more — one person, at the door only briefly, then gone from view
  there or walking away — and that tracking cannot tell going through the door
  from trying it and walking off between two frames, so the AI should judge that
  from what it sees. It says a turned-away face or a few seconds with a key is
  not by itself suspicious, what *would* still count (the door tried and then
  left without anyone going through it, the lock worked at repeatedly or for a
  long time, forcing or prying, peering in, someone waiting or watching,
  something carried off), and to answer not suspicious rather than a
  low-confidence guess when none of it is visible. A flag the model raised below
  **0.70** confidence is then cleared — a confidence the model gave itself, so a
  model that reports none never has a flag cleared this way — and never when
  the risk score forces an alert. Cleared
  clips are recorded as *cleared as routine door use* (a new column and a line
  in the clip's AI panel), the visit is on the Security timeline, and the log
  says why; a visit that was found but not cleared is logged with the reason.
- **Faces are one factor, not the only one.** A visible face is still compared
  against the enrolled faces as before. An approved household member matching
  makes the rule more lenient (a model up to **0.85** confident, and the
  unusual-hour test waived — the face bypass has never cared when someone comes
  home). A face too hard to read — turned away, blurred, cut off, too small to
  judge — that matched nobody counts for nothing either way, which is exactly
  what someone at a lock with their back half turned produces. A **clear** face
  that matched nobody, a recognized person who is not approved, or a frame that
  could not be examined always stops it: no `door_used` event is recorded for
  that clip and the AI is not told it was ordinary use of a door, so a stranger's
  clear face can neither be cleared nor talked down. The face bypass itself is
  untouched and still runs first: a clip a recognized household member cleared is
  recorded as that.
- **"Coming and going regularly", made literal.** At an hour this camera's own
  history says it rarely or never sees activity in (the Smart Security Brain's
  anomaly score is 0.35 or more — the score adds the hour's rarity and how
  unusual the clip's length is, so an uncommon hour with an odd-length clip
  counts too), and no household member was matched, no visit
  is recorded for the clip at all — and the AI is not told anything about
  ordinary door use. Like a clear stranger's face, this is decided before the
  model is asked, because the visit also reaches the prompt, and telling the
  model a trip through the door is ordinary at three in the morning on a camera
  that never sees anyone then would soften its verdict on exactly the clip that
  most needs it left alone. A new install with under 30 events of history has no
  score yet, so the hour is not held against it. The log says when this stands
  down on a camera with a door marked.
- **What it cannot do.** A stranger who walks straight through an unlocked door
  looks, from behind, like you with a key. If the model was unsure about that
  clip, nobody was recognized, the hour was a usual one for the camera and
  nothing else happened, this rule will clear it. That is why it is off by
  default and why it only lowers a flag the model itself was unsure of. Frames
  far apart also cannot tell going through the door from trying it and walking
  out of view between two of them; the AI is told so and asked to judge it from
  the frames, but if it stays unsure the flag is cleared. Two
  people tailgating through the door can be tracked as one if the frames are far
  apart. The numbers (12 s, 0.70, 0.85, 0.35) are judgement calls, not
  measurements: there is no corpus of real front-door clips to calibrate against.
  Watch the Security Events tab after turning it on.
- **It needs a camera that can see the door.** A doorbell on the door frame does
  not see anyone go through the door — people leave its picture at the edges,
  which the rule does not read as going indoors — so there it will almost never
  apply.
- **To use it:** mark the front door on the Assets tab (type *Door*), keep
  Enhanced Detection and Structured Security Analysis on, turn the option on —
  and for the face half, enroll yourselves from the front-door camera's own
  clips and consider raising `ai_face_recognition_resolution` (with Ignore
  Unclear Faces), since a photo from the same camera at the same size is what
  recognition matches best. If the option is on and something it needs is off,
  the log names it.

### Face recognition: one blurred frame of a household member no longer costs the whole clip

The face bypass is all-or-nothing on purpose: a single face that matches
nobody counts as a possible stranger and withholds it. But a frame of someone
who lives there that is blurred by motion, cut off by the edge of the picture,
turned away or half hidden by a hand matches nobody either, and on a camera
that films people close up nearly every clip with two residents in it holds
one. The Library's **Recognized** badge and filter stayed almost empty (one
clip in 64 for the person who reported it), the alert was almost never
cleared, and the hint sent to the AI said a possible stranger was present
when nobody was.

- **New `ai_face_recognition_ignore_unclear_faces` option, off by default.**
  With it off nothing changes: every face that matches nobody still counts.
  With it on, a face that matched nobody is *set aside* instead of counted,
  but only when **both** of these hold:
  - It is at least 50px wide and is a poor look (rated below **Good** on the
    Biometrics tab, so blurred, small or turned away, or cut off by the edge
    of the frame) **or** it clearly resembles a person recognized in the same
    clip (a similarity of at least 0.55 to their photos, still well short of
    the 0.75 a match needs). A sharp, whole face that resembles nobody
    recognized is what a stranger looks like and always counts.
  - It can be put down to a recognized person: a different one for each such
    face, matched in that frame or the one before or after it and not already
    in it. A poor look could be any of them; a sharp, whole face only someone
    it clearly resembles, so two such faces that both resemble only the same
    person are not both that person.
- **A stranger is still counted wherever they can be told from a resident.**
  A stranger beside a resident has nobody left to be, one who walks in once
  the residents have gone has nobody nearby, and one who takes a resident's
  place beside the other passes only for as long as the resident they
  replaced was seen a frame earlier. A frame face detection could not examine,
  a recognized person who is not approved, more people seen at once by object
  detection than people recognized, and the events that always withhold the
  bypass (a possible impact, breaking glass, a gunshot) withhold it exactly
  as before.
- **Measured through this add-on's own detection and recognition.** 432 clips
  rendered from real faces (two residents, one resident, and seven ways for a
  stranger to appear: beside both residents or just one, in one resident's
  place, after they have gone, or far behind them, with a clear or a poor
  look at the face), put through H.264 and the real face models, with the
  option off and on, at each face resolution. Clips of residents only that
  cleared the bypass went from 9% to 16% at the default `standard` (640px),
  9% to 49% at `high` (960px) and 7% to 62% at `very_high` (1280px, which the
  person who reported this uses): most faces at 640px are narrower than the
  50px the rule needs to judge one, so turn the resolution up along with the
  option. Of the 336 clips with a stranger in them, none cleared it at any
  resolution, with the option off or on. These are synthetic daytime clips,
  not your camera, which is why it ships off: after turning it on, watch the
  Biometrics tab's Face-bypass activity card and turn it off again if the
  bypass ever clears a clip it should not have.
- **Privacy is unchanged.** Face photos, embeddings and names stay on this
  device, and the hint sent to the AI provider stays nameless: it never
  carries a name or a count. For a clip where faces were set aside it says only
  that a face "was too unclear to identify" and not to assume everyone present
  is a known resident. (The Recognition results panel below keeps counts, in
  this add-on's own database, never names.)
- The log line for a flag the bypass cleared now says how many unclear faces
  it set aside, so a clip that leaned on the option can be found afterwards.

### Biometrics: a Recognition results panel

A new panel under **Face-bypass activity** shows what face recognition made of
the last 30 days of analyzed clips, so you can see why a clip did not count as
recognized without reading logs.

- **The figures:** clips with a face in them, how many counted as recognized
  (the same "Recognized" the Library shows), and how many faces matched a
  household member against how many matched nobody, split into clear faces and
  unclear ones (blurred, cut off by the edge of the frame, small or turned
  away). A face is counted once for every sampled frame it appears in.
- **Why the rest did not count,** as a list of only the reasons that actually
  happened, each with what to do about it: a clear face matched nobody (a
  visitor, or someone to enroll); faces too small to identify (under the 50px
  recognition needs — most faces at the default 640px — so raise Face
  Recognition Resolution); only unclear faces matched nobody; unclear faces with
  no recognized person to put them down to; someone enrolled who is not
  approved; more people seen at once than faces recognized; a frame that
  could not be examined.
- **What Ignore Unclear Faces would change.** With the setting off, the panel
  says how many clips it would count as recognized; with it on, how many it
  has. That is the quickest way to tell whether it is worth turning on. It
  counts only clips the setting really would turn: one with more people in view
  than were recognized would still not count, and is listed under that reason.
- **Each clip says what recognition made of it.** The clip's AI panel has a
  sentence under *Face recognition* — "No face was found in the frames checked",
  "A clear face matched nobody enrolled", "A face was too small to identify",
  "Faces too blurred, cut off or small to tell…" and so on, with how many faces
  were seen and matched. For the front
  door that answers the question the totals cannot: whether a clip went
  unrecognized because nobody was facing the camera, because a visitor needed
  enrolling, or because a housemate's face was too hard to read. Analyses from
  before this version say nothing.
- Counts and reasons only, never who. They are recorded from this version on
  (four new columns on each analysis); earlier analyses are left out rather
  than read as "no faces". The panel is hidden while recognition is off and
  nothing has been recorded, and recording it changes nothing that is decided:
  with Ignore Unclear Faces off, a face that matches nobody counts exactly as
  it always did.

### Bug fixes

- **Re-analyze and the AI tab's Test button now see what the background queue
  sees.** They handed the analyzer nothing but the video file, so a clip
  analyzed by hand had no time of day, no anomaly score for its hour and none of
  the corrections people have made on that camera. They now get all of it, from
  the same code the queue uses. It mattered most for the new routine door use
  rule, whose unusual-hour test a manual run would otherwise have skipped,
  clearing clips the queue would have kept; it also makes a re-analysis a
  faithful repeat of the original.
- **The Security Events tab no longer says "AI: nothing unusual" about a clip
  the AI flagged.** A clip whose flag the face bypass cleared is stored as not
  suspicious, and the tab read that as the model's own verdict — and marked one
  the code had rated highly as a disagreement between code and model, though
  both had flagged it. Those rows now say *Cleared: household member*, and a
  clip routine door use cleared says *Cleared: routine door use*: the rows to
  look through when deciding whether to keep either one on.

Found while reviewing this version's new features before release:

- **Routine door use only trusts a confidence the model gave itself.** A model
  that reports no confidence (some small local ones do not) has one filled in
  for alerts to show: 0.5, or 0.3 for each suspicious keyword in its answer.
  That figure says nothing about how sure the model was, yet the rule read it
  as unsure and cleared the flag — including on an answer that described
  someone forcing the door. Such a flag is now never cleared by the rule, and
  the log says why.
- **The prompt note for a door visit no longer claims more than tracking saw.**
  It told the AI the person *went through the door*. With frames seconds apart,
  going through it looks exactly like trying the door and walking out of view
  between two frames, which is the owner's own example of what is suspicious.
  The note now says what tracking found, asks the AI to judge that from the
  frames, and names a door tried and then left as something to report.
- **A face too small to identify is reported as that, and no longer taken for a
  stranger's.** Faces under the 50px recognition needs to judge one — most
  faces at the default 640px — were counted as *clear* faces that matched
  nobody. The Recognition results panel then told you to enroll a visitor, and
  routine door use treated such a face as a stranger's, though it was documented
  to count for nothing either way. They now count as unclear faces, with their
  own reason in the panel and the clip's AI panel (*Faces too small to
  identify*, pointing at Face Recognition Resolution), and count for nothing
  either way at the door. They still never count towards the face bypass, and
  Ignore Unclear Faces still never sets one aside.
- **"Ignore Unclear Faces would count these as recognized" is no longer
  overstated.** A clip with more people in view at once than household members
  recognized was counted among the clips the setting would turn, though it would
  still not count with the setting on. Such clips are now listed under *More
  people than faces recognized*, and a test runs hundreds of random clips to
  check that what the panel promises the setting would do is what it does.

### Internal

- `security/routine.py` holds the policy for routine door use, apart from
  everything that measures: `routine_door_visit` (does one `door_used` event
  explain the whole clip) and `flag_can_be_cleared` (how unsure the model must
  have been). It is pure and imports nothing from `vision`; the analyzer applies
  it in `_routine_visit_clears`, after the face bypass and before the risk
  override. `face_outcomes.py` gained `face_evidence`, which reads a clip's
  recognition result as *confirms*, *contradicts* or *neither* using the same
  "clear unfamiliar face" count the Recognition results panel already calls
  unfamiliar, so the two cannot disagree about what a stranger is.
- `DOOR_USED` is deliberately not in `BYPASS_BLOCKING_EVENTS`, and a new event
  type is blocked from the policy by default: it is an allow-list of what a
  visit explains, with a test that every other type stops it.
- `analysis_results.routine_visit_applied` is added by `_MIGRATIONS` as well as
  `_SCHEMA`; a database from before reads every row as never cleared.
- The set-aside rule is now worked out for every clip, so the tally can say
  what it would have done; it only decides the verdict with the setting on. A
  test runs hundreds of random clips to check that with it off a face that
  matches nobody (or a frame nobody could read) counts exactly as before.
- `face_outcomes.py` holds the tally, the outcomes and the panel's totals. It
  is standard library only, so the analyzer that stores the outcome does not
  have to import the optional computer-vision package.
- `FaceTally.small` counts faces too small to judge; they are also in
  `unclear`, which now means every face that matched nobody without giving a
  clear look at anybody. `classify_face_outcome` takes `extra_people` (object
  detection's people count, from `_unaccounted_people`) as a required argument,
  and stores the new `too_small` outcome. `BaseAnalyzer._model_confidence` is
  the confidence the model reported itself, `None` when `parse_response` had to
  supply one; routine door use reads only that.
- Face recognition now reads each detected face (with its quality, width and
  whether the frame's border cuts it) rather than a bare embedding, so
  `FaceEmbedder.embed()`, which nothing else called, is gone. MTCNN does not
  clip its boxes to the frame (faces pushed half out of a 1280px frame
  overran the border by 26-80px), which is the only place a cut-off face can
  be told apart: its quality score had a median of 0.91.

### Updated Dependencies

- Updated aiohttp to 3.14.5
- Updated asyncpg to 0.32.0
- Updated python-slugify to 9.1.3
- Updated anthropic to 1.13.0
- Updated openai to 3.29.0
- Updated numpy to 2.5.4
- Updated ultralytics to 8.4.175
- Updated transformers to 5.19.0
- Updated playwright to 1.64.0
- Updated @types/node to 26.6.5
- Updated @vitejs/plugin-vue to 6.0.10
- Updated js-yaml to 5.4.3
- Updated jsdom to 30.1.2
- Updated prettier to 3.9.10
- Updated typescript-eslint to 8.71.1
- Updated vite to 8.3.4
- Updated vue-tsc to 3.3.13
- Updated playwright in e2e/ to 1.64.0
- Updated trivy to 0.75.0

## 6.1.0

### HTTPS for the direct-access port

Signing in on port 8099 sent your Home Assistant password across the network
unencrypted, and `https://<ha-ip>:8099` gave an SSL error because nothing on
that port speaks TLS. It cannot: the Home Assistant sidebar panel (ingress)
reaches the add-on on that same port over plain HTTP.

- **New `ssl` option, off by default.** Turn it on and the add-on serves the
  same web UI a second time over HTTPS on port **8100** (published as
  `8100/tcp`; the host port can be changed under the add-on's Network
  section). It uses the certificate Home Assistant keeps in `/ssl`
  (`fullchain.pem` and `privkey.pem` by default, which is what the Let's
  Encrypt and DuckDNS add-ons write there), so a Home Assistant that already
  has HTTPS has nothing else to set up. `certfile` and `keyfile` name a
  different pair in that folder. The add-on now maps `/ssl` read-only for
  this. Restart it after the certificate is renewed.
- **Signing in moves to HTTPS.** With HTTPS running, a signed-out visit to
  `http://<ha-ip>:8099` is sent to `https://<ha-ip>:8100` to sign in, and a
  password posted to the plain port is not read at all. The sidebar panel, a
  browser that is already signed in, and Home Assistant's own calls with the
  access token are untouched and keep working over plain HTTP. The session
  cookie is marked `Secure` when it is set over HTTPS.
- **A certificate problem never takes the web UI down.** If the files are
  missing, outside `/ssl`, or do not belong together, the log says which and
  why, the web UI stays on plain HTTP, and nobody is redirected anywhere.
  Likewise if port 8100 is already in use on the host.
- No certificate is generated for you. DOCS.md shows how to make a
  self-signed one for a Home Assistant without HTTPS; browsers warn about
  it until you accept it, but the connection is encrypted.

### Sync Module: fixes to arming and disarming

Found by renaming cameras and then arming and disarming them one at a time
in the Sync Module tab, and checked against real blinkpy objects rather than
mocks.

- **A switch no longer jumps back after you flip it.** blinkpy only re-reads
  armed state in its own refresh, which runs once per poll cycle (five
  minutes by default), but the tab re-reads the add-on every 30 seconds — so
  a camera or sync module that had been armed or disarmed successfully
  showed its old state again within half a minute and kept it for minutes.
  What Blink accepted is now shown straight away and held until a refresh
  that started after the command has asked Blink for its real state (or ten
  minutes pass), so a command that was accepted but never took effect is
  corrected rather than remembered. Minis and doorbells, which are their own
  sync module and their only camera, update both.
- **A request that never reached Blink is no longer reported as armed.**
  blinkpy does not raise when a request fails on the wire; it logs the error
  and returns nothing, and that used to read as success, so the tab (and a
  Home Assistant script) was told the system was armed or disarmed when Blink
  had not been asked. It now answers 502 and the tab shows the failure.
- **A camera is armed by its id, not only its name.** The tab sends the camera
  and sync-module ids it was shown, which do not change when a camera is
  renamed, so a tab still showing the old name arms the right camera instead
  of failing with "not found" (and a renamed Mini or doorbell, whose sync
  module is named after it, the same). Home Assistant scripts that call by
  name are unchanged.
- **The switch you flip is the one that changes.** blinkpy keeps one flat
  name-to-camera map across every sync module, so with two cameras of the
  same name on different sync modules, flipping one armed the other — and
  both showed as updating. Ids and a per-module key fix both.
- **The tab no longer goes blank while Blink's devices are re-read.** A
  rename forces that re-read, and it runs every five minutes regardless;
  while it was in flight the Sync Module tab listed nothing and arming a sync
  module returned "not found". Sync modules now fall back to the previous
  list the way cameras already did.
- **A failed switch reloads the tab,** so a name or module that has since
  changed is replaced by what the add-on has now instead of failing the same
  way on the next click.
- **The arm endpoints now insist on `"armed": true` or `"armed": false`.** A
  body with no `armed`, or a misspelled one, used to mean *disarm*, and the
  string `"false"` meant *arm*. Anything else is a 400. The YAML the
  Automations tab generates already sends real booleans.

### Camera settings: automatic analysis no longer switches itself back on

Turning automatic AI analysis off for one camera, saving, and coming back to
find it on again. Renaming cameras was the common thread: each cause below is
a setting that was saved correctly and then looked for under a different name
than it was saved under, so the camera showed its defaults. Nothing about the
AI Analysis Configuration dialog itself was wrong.

- **A camera that takes over an old camera's name keeps its own settings.**
  Renaming "Garage" to "Driveway" leaves a note that "Garage" now means
  "Driveway". When another camera later became "Garage" (renamed into the name,
  or added under it), every save moved that camera's settings onto the
  Driveway camera, so the switch you flipped for one camera landed on the
  other and the right one never kept it. A name a camera carries now is never
  redirected, and renaming a camera into a name retires the old note for it.
  Notes already saved by earlier versions are handled too.
- **A rename that only changes capitals no longer deletes the camera's
  settings.** Renaming "Front door" to "Front Door" removed that camera's
  whole entry from the saved camera settings: its description, custom prompt,
  car-camera setting, car zone and the automatic-analysis switch all went back
  to their defaults.
- **Capitals no longer hide a saved setting.** The clip library, the saved
  settings and Blink can each spell a camera differently ("Front door" and
  "Front Door"), and settings were looked up by exact spelling. The camera then
  showed its defaults, with automatic analysis on, and could be listed twice.
  Cameras are now matched regardless of capitals and shown under the spelling
  Blink uses. The same applies when you save or clear a vehicle zone (which
  used to add a second entry with automatic analysis back on) and when a new
  clip is checked against the cameras you switched off.
- **Renaming onto a camera that already has settings keeps what you chose.**
  When Blink renames a camera to a name that already has a settings entry, the
  two are merged, and an entry that was only at its defaults used to win:
  automatic analysis turned off, or a camera marked as seeing the protected
  vehicle, was lost. Either one stays on the merged camera.

### Bug fixes

- Disable Ollama model thinking during clip analysis so thinking-capable models
  return their final JSON answer in `message.content` instead of leaving the
  analysis response empty. Empty responses are now logged explicitly.
- Fix the audio-model warning test flagged by SonarCloud by keeping its
  warning-producing invocation singular within the warning assertion context.
- Reconcile Blink camera topology immediately when a renamed camera is missing
  from its sync module's last-records map, avoiding blinkpy's repeated
  `KeyError` traceback. Camera-state refresh is skipped with a single warning
  until the topology is consistent, and overlapping rename migrations move
  the camera leaving a name before another camera moves into it.
- Suppressed Transformers' warning about one empty low-frequency mel filter
  when loading the default AudioSet AST model. This is also empty in the
  model's Kaldi filter bank; its expected 128-bin input is unchanged.
  Warnings from custom audio models and other warnings remain visible.

### Dependency Updates

- Updated openai to 3.24.0
- Updated anthropic to 1.11.0
- Updated ultralytics to 8.4.171
- Updated transformers to 5.18.0
- Updated primevue to 5.0.2
- Updated @types/node to 26.6.4
- Updated @vitest/coverage-v8 to 5.0.3
- Updated vitest to 5.0.3
- Updated eslint to 10.12.0
- Updated globals to 17.13.0
- Updated vite to 8.3.2
- Updated vue-tsc to 3.3.12
- Updated e2e eslint to 10.12.0
- Updated e2e globals to 17.13.0

## 6.0.9

### Bug fixes

- **Fixed local and Cloud Ollama clip analysis.** Both providers now use
  Ollama's `/api/chat` request and response format. Ollama Cloud now targets
  `https://ollama.com` instead of the retired `api.ollama.com` host. Failed
  and malformed responses now produce clear, bounded warnings rather than
  obscuring the provider's error or breaking analysis.
- **Improved Ollama model discovery.** Local Ollama lists every installed
  model, placing vision-capable ones first based on Ollama's `/api/show`
  capabilities. Ollama Cloud lists the account's available vision models
  from `/api/tags`, recommends Gemma 4 31B and GLM-5.3-Flash when available,
  and checks each model's documented capability metadata.

### Fixed SonarQube findings

- Confined vehicle-zone fallback thumbnails to the configured clip storage
  directory before reading or serving them. Sonar's remaining taint warning
  is suppressed at the checked read: the camera name only filters a
  parameterized database query, and the resolved thumbnail is verified to
  remain inside the configured storage directory first.
- Kept multi-photo face detection and bulk clip analysis sequential while
  removing unexpected `await`-in-loop warnings. This preserves CPU/provider
  concurrency limits and continues processing the rest of a bulk analysis if
  one clip fails.

## 6.0.8

### Rich alerts: the key frame, a tap to the clip, and "Not a threat"

Suspicious-activity alerts can now be judged from a lock screen.

- **The key frame.** Companion app pushes, email and Discord now carry a
  picture of the clip's key moment: the frame where object detection saw the
  most prominent person (then vehicle, then anything else), or, without
  detection, the frame with the most motion. Never simply the first frame,
  which is usually the empty scene just before someone walks in. Email shows
  it inline and Discord as the embed image; both carry the picture itself,
  so neither has to reach the add-on. The new `alert_include_image` option
  (on by default) turns pictures off everywhere.
- **Tap to open the clip.** Tapping a companion app alert opens the clip in
  the Blink Clips panel, through Home Assistant, so it works away from home
  and never uses port 8099. On Home Assistant 2026.2 and later that is the
  exact clip; older versions open the panel. Email gets an **Open clip**
  link and Discord's title links to the clip, using the external (or
  internal) URL set in Home Assistant.
- **Not a threat.** Companion app alerts get a **Not a threat** button that
  records the same feedback as the Library's thumbs-down, so dismissing a
  false alarm from the lock screen trains that camera's feedback learning.
  A locked phone asks to be unlocked first. The tap comes back through Home
  Assistant's own event, and each button is signed for its clip, so nothing
  else can mark clips that way. It works whether or not `watch_ha_events` is
  on.
- **When it happened.** Every alert says when the clip was recorded, in Home
  Assistant's time zone (`Recorded: Thu 24 Sep 2026, 21:03:04 CDT`), instead
  of the UTC time it was analyzed. Discord's timestamp is the recorded time
  too.

Nothing that worked before changes. A `mobile_app_target` that is not a
companion app (a notify group, say) keeps getting plain text, a push Home
Assistant refuses is resent as plain text, and a Discord upload that fails
is resent without the picture. Home Assistant persistent notifications stay
text only. A picture, link or button that cannot be produced is left out
and the alert goes out without it.

The add-on now maps Home Assistant's `media` folder: the companion app
fetches a picture only by a Home Assistant URL, and
`/media/local/blink_clip_downloader/alerts/...` is one it fetches with its
own sign-in. Pictures there are deleted after a week.

### The direct-access port now asks you to sign in

The web UI has always been on two doors: the **Blink Clips** panel in the
Home Assistant sidebar, which Home Assistant only opens after you have signed
in, and the direct-access port (`http://<ha-ip>:8099`), which answered
anything on your network with no questions asked. That covered far more than
browsing clips: any device on the network — or any web page someone in the
house happened to open, sending requests in the background — could change the
add-on's settings, arm or disarm the Sync Module, write automations and
scripts into Home Assistant, or link Google Drive backups to an account of its
own choosing.

A new **Direct Access Sign-In** option, on by default, closes that door:

- **The direct port shows a sign-in page.** Use your Home Assistant username
  and password — the add-on asks Home Assistant to check them, so there is no
  new password to manage. A browser stays signed in for 30 days, and a new
  sign-out button at the bottom of the sidebar ends it sooner. Five wrong
  passwords from one address make it wait 15 minutes.
- **The sidebar panel never asks.** Nothing changes there.
- **Changes have to come from the add-on's own page**, so a web page elsewhere
  cannot use your signed-in browser to send commands.
- **Home Assistant's own calls use an access token.** The Generic Camera
  snapshot URLs and the Sync now, Arm/Disarm and Archive scripts from the
  Automations tab are called by Home Assistant itself, which cannot sign in.
  The Automations tab now puts a token into that YAML and those URLs for you,
  and shows it at the top of the tab with a **Regenerate** button. The token
  opens only those endpoints — never the library or the settings.
- **The Security Feed iframe card** shows the sign-in page the first time;
  sign in inside the card once. The card's URL needs the same host name you
  open Home Assistant with, or the browser won't keep that sign-in.

**If Home Assistant already uses port 8099** — Generic Camera tiles, or the
Sync now, Arm/Disarm or Archive scripts — copy that YAML or URL from the
Automations tab again after updating, so it includes the token. Home
Assistant shows a one-time notification about this on the first start after
the update. To keep the port open as before, turn off **Direct Access
Sign-In** in the add-on's Configuration tab.

The add-on now requests Home Assistant's `auth_api` permission, which is what
lets it check a username and password.

### Bug fixes

- **Some clips were never downloaded.** Each poll asks Blink for the clips
  listed since a bookmark, and any successful download moved that bookmark
  to "now". So three kinds of clip fell behind it and were never asked for
  again: one that failed (every retry used up, or no video link yet) while
  another clip in the same poll succeeded; the backlog `max_clips_per_poll`
  had held back for the next poll, which the Sync Module local-storage step
  then undid by moving the bookmark again in the same cycle; and any clip
  Blink listed while the poll was still downloading, most likely during a
  burst of activity, which is when it matters most. The bookmark now moves
  to ten minutes before the poll asked Blink for its list, never past a clip
  that is still owed a download, and not at all when Blink's list stopped
  partway on an error. A failed clip is tried again a minute later, then at
  doubling intervals up to an hour, with clips never tried going first so a
  failing one can't slow the alerts for new ones. It is given up on only
  after at least 5 attempts and 6 hours, with a warning in the log naming
  its camera and recording time, so a clip broken on Blink's side can't hold
  the bookmark back forever.
- The Status tab's Blink Connection card shows **Retrying downloads** and
  **Downloads given up (7 days)** whenever a clip is failing to download,
  so it no longer only shows up in the log.

### Dependency Updates

- Updated openai to 3.20.0
- Updated anthropic to 1.9.0
- Updated python-slugify to 9.1.2
- Updated ultralytics to 8.4.165
- Updated primeicons to 8.0.2
- Updated @types/node to 26.6.3
- Updated @vitest/coverage-v8 to 5.0.2
- Updated vitest to 5.0.2
- Updated eslint-plugin-vue to 10.11.1
- Updated typescript-eslint to 8.71.0
- Updated vite to 8.3.1

## 6.0.7

### New Assets tab: mark what you want protected on each camera

A new **Assets** tab, between Vehicles and Biometrics, for marking the
things on each camera's view you most want watched — a front door, the spot
where parcels are left, a mailbox, a gate, a window, a bike, a barbecue.
Pick what it is, give it a name, and draw it on the camera's frame with a
rectangle or a freeform outline. Any camera can have assets, including ones
that watch the protected vehicle, and each camera keeps its own.

It is optional in the plainest sense: a camera with nothing marked is
analysed exactly as before, prompt for prompt. On a camera that does have
assets:

- The AI is told what each one is, what it's called and where it sits in
  the frame, with the rules for that kind of thing — at a door, knocking,
  ringing and deliveries are routine but trying the handle or hanging around
  is not; nobody should be handling your bike at all — and it names the
  asset in its description.
- The frames it's shown are chosen for activity at the assets, not for the
  busiest part of the view, and the prompt says which assets a clip's motion
  was concentrated at.
- With a second-opinion model configured, a clip the first model calls
  quiet is double-checked, as protected-vehicle cameras already were.
- The "short clip, probably routine" and "calm background" hints are
  withheld at marked assets, since a parcel is carried off in seconds.
- With Enhanced Detection on, the security layer checks every asset the way
  it checks the car: someone entering its area, standing at it, lingering,
  reaching for or touching it — never for a door, gate, mailbox or parcel
  spot, where that is ordinary use — and a new **asset disturbed** event when
  an asset's area looks different after someone was at it, which is the only
  evidence a camera holds that a parcel or a bike went missing. Each event
  names the asset, and the Security Events timeline now shows which asset
  (or the protected vehicle) each clip was about.

The `blink_clip_analyzed` Home Assistant event gains an `assets` list: the
marked assets a clip's security events were about, by name, so an
automation can act on activity at one asset in particular. The Automations
tab has a recipe for exactly that — **Activity at a marked asset** — with
your asset names to pick from, a severity floor, and an option to wait for
the AI to agree it's suspicious.

Each camera card shows its frame with every asset outlined and labelled,
hover-linked to the list beside it, with a switch to stop watching one and a
count of clips with activity at it this week. Works in light and dark themes
and on a phone, where the editor takes the whole screen for drawing.

### The scene baseline learns day and night separately

The add-on learns what each camera normally looks like and tells the AI when
a clip's opening frame doesn't match. It kept one average per camera, but a
Blink camera switches to monochrome infrared after dark, and the same view
by day and under infrared is two different pictures — so most night clips
were described as differing from the usual background, and every morning
and evening the average was dragged from one to the other. Each camera now
keeps a daylight baseline and an infrared one, told apart by whether the
frame has any colour at all. Existing baselines carry on as the daylight
one; the infrared one reports once it has learned from 20 night clips.

### Walking past a parked car no longer reads as possible contact

Someone on the pavement nearer the camera than a parked car overlaps it in
the picture, and that overlap was being reported as a possible contact —
in the analysis prompt and on the Security Events tab — even with their feet
in plain view several feet in front of it. A bare overlap now counts only
when the person was actually at the car, or on its far side where the car
hides their feet.

### Light theme: two more contrast fixes

The unselected options of every button group (such as Rectangle/Freeform)
and the placeholder text in form fields were below WCAG AA contrast in the
light theme. Both are now readable; the dark theme is unchanged.

### Frame Extraction Strategy lists the recommended choice first

On the add-on's Configuration tab, **adaptive** now appears at the top of
the Frame Extraction Strategy options instead of the bottom. It is the
default and the one to pick, and it was the last thing you read. Nothing
about the strategies themselves changed, and a configuration already set to
something else is untouched.

### Seven more recipes on the Automations tab

Mostly about getting the cameras onto a screen, which the tab could only do
for suspicious clips before:

- **Show the cameras whenever a clip arrives** — the "glance up and see who
  is at the door" version, restricted to the sources, cameras and hours you
  choose so the display is not on all day.
- **Take the display back** — a script that clears the cast on demand,
  rather than waiting out whatever timer put it there.
- **Alert only when nobody is home** — the suspicious-clip alert, silent
  while someone is in. Most of what a camera sees at home is the household.
- **Cloud backup stopped working** — an expired token is otherwise silent:
  clips keep queueing and nothing leaves the box until somebody notices.
- **Overnight camera lighting scene** — enough light for the cameras to see
  by, without lighting the house up the way the alert scene does.
- **Pause Blink alerts for a while** — one button for "quiet for the next
  half hour", which un-pauses itself.
- **Quiet hours you can change from a dashboard** — two `input_datetime`
  helpers, so the hours live in one place instead of being typed into every
  automation.

### Audio analysis could not hear a short sound

6.0.6's audio stage decided whether a clip carried any sound by averaging
its level over ten seconds. A security clip is the opposite shape — a brief
noise inside a long quiet stretch — so the average described the room tone
rather than the event, and clips carrying a perfectly audible door slam,
bark or knock were discarded as silent with a log line suggesting the
camera's microphone was switched off.

It now measures the loudest moment instead of the average. Measured on a
clip whose sound sits 18 dB above its own noise floor, the ten-second
average read -66.7 dBFS (below the silence threshold, so the sound was
thrown away) while the loudest tenth of a second read -54.9 dBFS. A muted
camera's noise floor is flat, so its peak barely exceeds its average and it
is still correctly skipped.

This also makes the answer independent of how long the clip is. The same
sound measured -59 dBFS averaged across a one-second clip and -67 dBFS
across a nine-second one, so the old gate heard short clips and went deaf to
longer ones; plenty of Blink clips are well under ten seconds, and both ends
of that range now behave the same.

### Biometrics: find faces instead of hunting for frames

Enrolling someone used to mean guessing which clip had them in it, then
paging through a frame a second — most showing nobody, every one looking
like the last — to click the few where their face happened to be clear. The
tab now does the looking:

- **Find faces in your clips.** Pick a camera (or all of them) and a time
  range, then click a clip, or scan every clip shown in one go with a
  progress bar and a Stop button. Only the faces come back, as close-up
  crops, each with the camera and moment it came from. Near-identical shots
  of the same second are collapsed into one, so a person standing in the
  doorway for five seconds is one choice, not ten. A clip that fails to
  scan says why on its tile, and picking it again tries again.
- **Grouped by person.** Faces from every clip scanned so far are grouped
  by who they look like, so "select all" on a group picks one person's faces
  from across several clips. A face analysis would already recognize is
  labelled **Already recognized as …**, with a one-click **Add to …** — and
  the label keeps up as you enroll, rename or remove people, rather than
  describing whoever was enrolled when the clip was scanned.
- **Rated for quality.** Each face is rated Good, Fair or Low quality from
  its sharpness, size and how squarely it faces the camera. Low-quality
  faces are hidden until you ask: a blurred face 40 pixels wide was
  measured matching the same person at 0.04, which makes it worse than no
  photo at all.
- **Photos work better too.** Every face in a photo is offered on its own,
  so a group photo is fine — the old flow refused any photo in which it
  found more than one face, and a single-person portrait was measured
  producing three (the real one plus two patches of background). Phone
  photos are straightened and shrunk in the browser before upload.
- **Add photos to someone already enrolled, from every camera.** A person's
  **Add photos** points the finder at them and keeps it there until you
  click **Done**: scan the Driveway and add their faces, switch to the Front
  Door and add more, upload a photo — each goes to the same person without
  retyping their name. Typing a name that differs only in capitals (`brian`
  for Brian) adds to the existing person instead of quietly starting a
  second one. It is worth doing: measured over 40 people, one face was
  recognized 56% of the time with one photo enrolled, 68% with two and 75%
  with three; and photos from a second camera raised recognition on *that*
  camera more than the same number from the first did (3 from each camera:
  80% and 67%). More photos never caused a wrong match — no stranger out of
  298 matched anyone, at any number of photos.
- **See who is enrolled, and from where.** Each person now shows the faces
  they were enrolled with, which cameras their photos came from (and how
  many from each), and a **Photos** list where individual photos can be
  removed. It flags any photo that doesn't resemble the person's others —
  usually someone else filed under their name, the one enrollment mistake
  that could later let a stranger clear an alert — or that also looks like a
  different enrolled person.
- **A warning before a mix-up.** Picking a face that is already recognized
  as someone else, then naming it as a different person, warns first.
- **Status you can act on.** The tab says when face recognition is switched
  off, or when no AI provider is configured (recognition runs inside clip
  analysis), rather than letting you enroll people who will never be
  recognized. A "Report a missed face match" from a clip's AI panel now has
  **Find faces in this clip** beside it on the activity card.

The same event saved twice — a clip and its backup to the Sync Module's USB
drive — is listed once. Face crops are stored alongside each enrollment so
you can see whose photo it is; like everything else here they stay in the
add-on's own database and never leave it.

People enrolled with an earlier version will match more reliably after
adding a few photos from a clip — see the fix below.

### Face Recognition Resolution

A new option, `ai_face_recognition_resolution`, is face recognition's
equivalent of the other stages' model size: facenet-pytorch has one
recognition network, so what there is to trade is how many pixels each face
gets. **standard** (the default, unchanged behaviour) matches in the 640px
frames analysis already extracts; **high** (960px) and **very_high**
(1280px) look again at the same moments in more detail. For a face about
60px wide in a 1080p frame — someone a few metres from the camera — standard
recognized it 11 times in 30, high 27 and very high 30, at roughly 1.2× and
1.7× the face stage's CPU time. No setting ever matched the wrong person.
Enrollment scans follow the setting, and after changing it the Biometrics
tab points out photos captured at the old resolution.

### Bug fixes

- **Walking past the protected car at night could force an alert.** With a
  zone drawn and no depth estimation to tell "in front of the car" from "at
  the car", someone walking close past its front collected five events from
  one overlap in the image — zone, approach, proximity, a possible contact
  and a "retreat after contact" — which summed to 79: the critical band,
  which flags the clip whatever the AI model concluded. A couple or a dog
  walk scored 100, each person (and the dog) counted in full. Now an
  unconfirmed contact can raise a clip but never be the reason it reaches
  the critical band (it is held at 74, saying why), and each kind of
  movement counts once per clip at its strongest, with the separate
  multiple-people event accounting for a group. Every real threat checked
  still alerts exactly as before: a touch confirmed by depth or
  segmentation, day or night, one stranger or two, and a rush at the car
  that leaves it looking different all stay critical.
- **Someone at the far side of the protected car was scored as further
  away than they were.** From a camera facing the car's passenger side, the
  driver's door is on the far side, where the car hides a person's feet:
  their box ends mid-car, and distance is measured from the feet, so they
  read as well behind it and the "within a foot of the car" event never
  fired. The same touch, confirmed by depth estimation and segmentation,
  scored 69 on the far side against 86 on the near one — below the alert
  band. When depth places someone at the car's own distance with their
  outline over it and their feet where the car could be hiding them, they
  now count as at the car. Feet in plain view in front of the car are
  still measured as they are — depth reads a passer-by overlapping a car
  in the image as "similar" more often than not, so it is not allowed to
  overrule a gap the camera can see. Without depth, or when depth places
  them elsewhere, nothing changes.
- **With two people in view, the checks that confirm a touch could examine
  the wrong one.** Depth estimation and contact segmentation look at one
  person per clip, chosen as whoever's outline overlapped the car most in
  the image — which is a passer-by near the camera, covering far more of
  the car than someone standing at its door. The person actually at the
  car was then left with a contact nothing could confirm. They now look at
  whoever stands nearest the car (feet the car hides, or up on it, count as
  at it), and still at that person's closest moment.
- **A dog could take those same checks from a person touching the car.**
  A stranger trying the door at night with a dog at their feet was held
  at 74, below the alert band, where the same stranger alone scored
  critical — the dog stood nearer the car's wheels, so depth and
  segmentation examined it and the person's touch stayed unconfirmed. A
  person within 3 feet of the car is now examined ahead of any animal:
  only a person's contact can raise a clip to suspicious or critical, and
  only a person has a pose to read. A dog on the car while its owner is
  further away is still the one examined.
- **Walking to your own car could read as a possible impact.** A "possible
  impact" needs a confirmed touch plus something sudden, such as the
  subject rushing at the car. The rush was measured anywhere in the clip, so
  a resident who stood at the front door and then set off at a normal pace
  — from standstill to walking speed, metres from the car — counted, and
  touching the car afterwards, confirmed by depth and segmentation, made a
  critical possible impact: a forced alert, and their face-recognition
  bypass withheld, since that is the one event it never excuses. The
  speed-up now has to happen at the car — rushing into it or bolting from
  it, both of which still raise a possible impact.
- **Walking away from your own car could read as a possible impact.** How
  sharply someone sped up was measured in frame widths per second, and a
  frame spans twenty feet on a camera close to the car and sixty on a wide
  one, so the bar a run cleared on a wide camera was cleared by a walk on a
  close one. Getting out of a parked car and walking indoors — standing at
  the car, then setting off at an ordinary 4.5 ft/s — was a sudden speed-up
  at the car, and with the touch confirmed by depth estimation and
  segmentation that made every homecoming a possible impact: a critical,
  forced alert, with the face-recognition bypass withheld. The speed-up is
  now measured in the person's own height per second, and has to be a jog
  or faster (1.2 heights a second; an ordinary walk is about 0.8). Running
  from the car, or rushing at it from a standstill, still raises one.
- **The prompt could talk the AI model out of a real approach to the car.**
  When under half of a clip's pixel motion fell inside the car zone, the
  prompt told the model "do not assume the vehicle is involved". Someone
  who crosses the frame to the car and then works quietly at its door puts
  most of the motion into the walk, so the model was told to discount the
  car right before reading evidence that someone was at it. When object
  tracking has placed a subject at the protected vehicle, the prompt now
  says the motion may just be them walking to or from it, and to judge by
  what they did there.
- **Depth estimation could silence someone genuinely at the protected
  car.** When depth says a subject is at a different distance from the
  vehicle, every zone, proximity and contact claim about them is dropped.
  It said so at 15% of the depth range, but measured with the depth model
  on 29 real photos of a person overlapping a car or truck, the 16 people
  actually at the vehicle — at its boot, in its cab, leaning into its
  engine, beside it — differed by up to 25%, so a real approach could be
  silenced one time in five. A difference now has to reach 30% before it
  vetoes anything; in between, depth says it can't tell, and the subject
  is judged exactly as on a device without depth. On the same photos no
  one at a vehicle is vetoed any more, and one fewer passer-by is.
- **An approved person's face could clear a clip that also held someone
  whose face never showed.** The suspicious-flag bypass required every
  *face* in a clip to belong to an approved person, so a stranger with their
  back to the camera — or hooded, or too far away for a face — was simply
  not counted, and walking beside a recognized resident cleared their clip.
  When object detection is on, the bypass is now also withheld whenever it
  confidently saw more people together in one frame than there were
  approved people recognized, and so is the known-person discount on the
  risk score and the "Brian walked up…" rewrite of the summary (the person
  who did it may be the one whose face was not seen). Measured on 100 real
  two-person scenes, it catches the second person in 66 by day and 50 at
  night. It is tuned so a resident alone is almost never miscounted as two
  — the detector boxing one body twice, or a low-confidence shape, does not
  count — which on 100 real one-person scenes cost the bypass in 2 by day
  (one of them a man pictured on a bus advert) and none at night.
- **People enrolled from a clip were recognized far less often than they
  should have been.** The old picker extracted frames 480px wide while
  recognition matches in 640px ones, and a face enrolled at one size matches
  poorly at another: for a typical doorstep face, 2 recognitions in 30
  against 20 in 30 when the two agree. Enrollment scans now use exactly the
  width recognition does.
- **A sideways phone photo could enroll a useless face.** Phones store most
  portrait photos sideways with a "rotate me" tag that enrollment ignored:
  either no face was found, or one was and the stored reference matched the
  same person upright at 0.07. Photos are now turned the right way up first.
- **A frame face recognition could not examine was treated as empty.** If
  detection failed on one frame of a clip (a decoding error, say) while an
  approved person was recognized in the others, the clip could have its
  suspicious flag cleared without every frame having been checked. A frame
  that cannot be examined now counts as an unrecognized face — it might have
  held anyone — so the bypass is withheld, as it would be for a stranger.
- **A person whose name contained "/" could be enrolled but never approved,
  renamed or removed.** Home Assistant's ingress decodes a URL before
  forwarding it, turning the name into two path segments; the name now
  travels in the request body.
- **Light mode had text too faint to read comfortably.** Buttons and links
  used a lighter violet than the rest of the app's light theme, "Remove"
  buttons a light red, and warning messages a yellow at 2.8:1 against their
  background — under the 4.5:1 minimum for readable text. They now use the
  app's own light-theme colours, one shade darker, which clears every
  contrast failure an automated audit found on the Biometrics, AI, Models,
  Vehicles and Storage tabs, and 10 of Automations' 11. Dark mode is
  unchanged.
- Renaming someone to an enrolled person's name in different capitals
  (`brian` when Brian exists) created a second person rather than merging
  the two; it now asks to merge, as the exact name always did. Screen
  readers also now hear a label on the name picker's dropdown button, and
  the AI tab's camera headers point at the right panel for a camera whose
  name contains a space.
- Renaming a person to an invalid name while also changing their approval
  applied the approval and then refused the rename, leaving half the change
  made. Both are now checked before either is written.
- A face-recognition report or an enrolled-photo request carrying a NUL
  character, or a photo id beyond the database's range, failed with a bare
  server error instead of being refused as a bad request.
- The Automations tab's **Reset to defaults** and **Create in Home
  Assistant** buttons sat edge to edge, reading as one two-tone control
  rather than two buttons. They now have a gap between them.
- A poll cycle that downloaded clips reported two very slightly different
  "last download" times — one on the Status card, one on
  `sensor.blink_downloader_status` — because each was generated from its own
  clock read. Both now report the one moment they are describing.

### Dependencies

- PyYAML is now declared as a dependency. The Automations tab's
  Create-in-Home-Assistant support (6.0.6) imports it at startup, but it only
  ever arrived as a dependency of the computer-vision packages, which the
  image installs on a best-effort basis — had that install failed, the
  add-on would not have started at all.

- Updated to openai 3.19.0
- Updated to anthropic 1.8.0
- Updated to jsdom 30.1.1
- Updated to prettier 3.9.9
- Updated to typescript-eslint 8.70.1
- The Docker image's `python-dateutil` floor said `2.9.0` where the package
  metadata said `2.9.0.post0`; both now say `2.9.0.post0`. No effect on
  what gets installed — the same class of mismatch 6.0.2 fixed for
  `transformers`, closed before it could matter.

### Internal

- `app.py`'s `run()`, `gdrive_queue.py`'s `_process_one()` and the security
  layer's `assess_evidence()` were each doing enough in one function to be
  hard to follow; the parts that stand alone — the poll loop, resolving an
  upload's source file and destination folder, and scoring the factors that
  depend on a clip's subjects — are now their own named pieces. No behavior
  changed.
- Clip analysis now extracts its frames through the same ffmpeg helper the
  Biometrics scan and the higher face-recognition resolutions use, instead
  of its own copy of the command. Re-extracting "the same moments" at a
  wider width is what lets face recognition vouch for a whole clip, so the
  two can no longer drift apart. No behavior changed.

## 6.0.6

### Create automations, scripts and scenes without leaving the tab

The builders no longer just hand you YAML. Automations, scripts and scenes
now have a **Create in Home Assistant** button that writes them through
Home Assistant's own configuration API — the same one its UI editors use —
so what appears is an ordinary automation you can open and edit there
afterwards. Each recipe carries a fixed id, so pressing the button again
updates what it made rather than leaving a second copy behind.

This works because the add-on already has `homeassistant_api: true`:
Supervisor validates the add-on's token and then re-issues the call to Core
as the Supervisor user, which Core creates in the admin group — which is
what Core's `@require_admin` config API wants. Core reloads the domain
itself afterwards, so nothing here asks it to.

Everything else keeps Copy and Download, because nothing can create it over
an API: blueprints and helpers are WebSocket-only, and `rest_command`,
template sensors and the Generic Camera platform live in
`configuration.yaml`. Those recipes now say so plainly and tell you where
the YAML goes.

### Eight more recipes, including ones only this add-on can offer

Several of them drive the add-on's own API, which is something no generic
blueprint can do:

- **Arm Blink when everyone leaves** — arms the Sync Module on the last
  person leaving and disarms it when someone returns.
- **Arm or disarm the Sync Module** — the `rest_command` and scripts behind
  that, usable from a dashboard button or a voice assistant.
- **Archive old clips when storage fills**, and **Archive old clips now** —
  runs the add-on's archiver instead of waiting for its next sweep.
- **Sound the siren when the alarm is armed** — ties a suspicious clip to
  your alarm panel, optionally tripping the alarm itself.
- **Add a to-do when a battery goes low** — puts it on a real to-do list,
  where it survives being dismissed at 2am.
- **Send a snapshot of every camera** — one tap, every camera on your phone.
- **All-clear lighting scene** — the other half of the alert scene, so an
  automation can end an alert as cleanly as it starts one.

The two notification recipes can also attach the camera's snapshot and open
a path you choose when tapped.

### Dashboards can now be a dashboard, not a paste

The Dashboards builder can deliver its output as a **YAML dashboard of its
own**: it generates the `lovelace:` block that registers it and puts it in
the sidebar, plus the file to save beside `configuration.yaml`. Pasting into
an existing dashboard still works and is still the default. The cast script
now points at the dashboard the builder just generated, rather than a
hardcoded path that was only ever right by accident.

### The notification tests are back at the top

The Notification Channels panel sits where it used to, above everything the
builders added.

### Optional: let the AI hear the clip, not just watch it

Blink cameras record sound, and until now the add-on threw all of it away
at analysis time. A new **Enable Audio Analysis** option classifies the
sounds in a clip's own audio track — breaking glass, a raised voice, a car
alarm, a door, footsteps, a power tool, a dog — and passes what it heard to
the AI as one more piece of evidence to reconcile against the frames. Off
by default, and it needs the computer-vision dependencies already used by
the other optional stages; no new dependency was added for it.

It classifies sound and never transcribes speech. There is no
speech-to-text model anywhere in this path, no transcript is produced or
stored, and the sound labels are the only thing that reaches the prompt.
Classification runs locally on CPU, so the audio itself is never uploaded —
not to Hugging Face, and not to whichever AI provider you configured, which
receives the labels as text. A raised voice outside at 3am is security
evidence; a readable transcript of your neighbours' conversation is
surveillance, and this add-on will not produce one.

The hint is deliberately hedged, for two reasons the analysis has to
account for. Camera audio is compressed, outdoors and low-quality, so the
classifier is often wrong — the prompt says so in as many words, and tells
the model the audio has to agree with the frames before it counts for
anything. And sound carries past what the camera can see, so the prompt
also warns that a clip may be tagged with something happening entirely out
of frame. Only sounds plausibly relevant to security are passed on, and
only the three most confident of those.

A clip whose camera has no microphone, or has it switched off, produces no
hint at all — the same pass that reads the audio detects its absence, so
this costs nothing on installs with no audio to analyze. Silence is not
recorded as missing evidence either: the evidence-quality score counts the
four *visual* stages it was calibrated against, and a quiet clip says
nothing about what the camera saw.

What it heard is shown back to you, as a **What was heard** row of chips in
the Library clip modal's AI panel, next to the existing **What was
detected** ones — the same one heading and one chip row, so the panel keeps
its shape. Each chip's tooltip carries the classifier's confidence and says
again that it is a guess, not a transcript.

**Breaking glass, gunfire and alarms are security events, not just
hints.** Most recognized sounds only reach the AI as something to weigh
against the frames. Those three go through the same structured pipeline
a tracked person does: real `security_events` rows, a scored risk, and a
place on the Security Events tab. Glass and gunfire are weighted so that
either one is enough on its own to pass the default risk-alert threshold
and flag the clip — an alarm is not, because a passing ambulance siren
matches it.

Two things about them are deliberate and matter more than the weights.
They fire **with nothing in frame**: requiring a tracked subject, as the
security layer previously did for everything, would have made audio
useless for the dark, the far side of the house, and any install that
leaves object detection off. And neither a poor picture nor a familiar
face can cancel them — evidence quality rates the imagery and the
known-person discount rates who was visible, but a sound carries from
places the camera cannot see, so a window going round the back is not
explained by a recognized face in the driveway and is not less real for
the clip being too dark to see. Glass and gunfire therefore also join
the small set of events that withholds the face-recognition bypass, on
the same test the existing entry passes: not something an ordinary
household produces on a normal day. Speech, footsteps, a dog, a vehicle,
a door and a power tool all stay hints for that reason — an event that
fires daily is noise wearing a security label. A clip carrying only those
leaves the risk score exactly where it was before this release: the
assessment is skipped entirely rather than run to conclude nothing, which
otherwise nudged a quiet night clip from a risk of 0 to about 7 — nothing
at the default alert threshold of 75, and not nothing to anyone who set it
lower.

**A camera with audio recording switched off in the Blink app is handled
properly.** Such a clip either carries no audio track or carries one with
nothing audible on it, and which depends on the camera. Both now
short-circuit before the model runs. The threshold for "nothing audible"
was measured rather than assumed: a muted microphone produces an
inaudible noise floor around −70 dBFS rather than digital silence, which
the original −80 dBFS gate went straight past, so every such clip was
paying for an inference to be told it had heard a room. It is also
applied to the ten-second window that would actually be classified rather
than to the whole track — a two-second sound in a sixty-second clip is
diluted several-fold by the silence around it, and gating on the average
would have discarded exactly the short quiet events worth hearing. The
log says so once, naming the Blink setting, so "I turned this on and
never see any sounds" has a findable answer.

**No audio is ever sent to an AI provider, and the token cost is
negligible.** Frames are uploaded and are what a clip costs — 350-425
tokens each, times the frames sampled. The classifier runs here, and only
its labels travel, as one line of text measured at 96 tokens: under 3% of
what a typical clip's frames already cost, and zero when nothing was
heard. It does not disturb prompt caching either, sitting with the other
per-clip evidence after the static prefix that gets cached.

Crucially, none of this delays a verdict. An audio hint is supporting
evidence, so the stage is not allowed to be the reason an analysis is late:
the model's first-use download (a few hundred megabytes) runs as a
background task rather than something a clip waits behind — clips analyzed
meanwhile are analyzed without an audio hint, and later ones pick it up —
and the whole stage has a hard 45-second budget covering the decode, the
wait for a free compute slot and the classification. Turning the option on
looks like "no sound chips for the first clip or two, then sound chips",
never like a stalled queue.

### The frame strategy that sees the most is now the default

Measured across simulated clips shaped like real Blink recordings — a
person walking past, a car passing early, someone arriving late, two
people twenty seconds apart — the new `adaptive` strategy puts about
**69% of an event's frames** in front of the AI. `smart`, the old
default, manages **39%**, and `uniform` **30%** while missing the event
*entirely* on 2 of 14 cases.

Those numbers were then re-measured on *rendered video* rather than
simulated motion scores — a subject crossing a real frame, extracted and
scored by the real code — and the gap held. On the shape that matters
most, a clip that begins as the subject appears (which is every Blink
clip, since the camera records **on** motion), adaptive put 3 of 3
subject frames in front of the AI where smart managed 2 and uniform 1;
on a fast crossing, adaptive got 2 of 2, smart 1, and uniform **none at
all**. Across 400 randomised trajectories scored the same way, adaptive
was better on 347, equal on 53, and worse on none.

So `adaptive` is the default from this release, and the Configuration
page marks it recommended. It is never worse than `smart`: when a clip
has no single concentrated event it picks exactly what `smart` would,
which is most of the point of it knowing when to give up. **Existing
installs keep whatever they already have** — Home Assistant only writes
the new default into a fresh install's options — so change it by hand on
the Configuration tab if you want it.

One thing worth knowing when choosing: `adaptive`, `smart` and `uniform`
all send the same number of frames in a single request, so **they cost
exactly the same**. There is no cheaper option to trade accuracy for —
`ai_max_frames` is the only lever on token cost. `sequential` is the
expensive one, at roughly 2.6x a single call, because it re-sends the
whole prompt with every frame.

`uniform` now says plainly what it costs. It ignores motion by design,
which means it can send the AI no frames of the event at all when that
event was brief; it stays for configurations that already use it, and
for anyone who genuinely wants sampling that pays no attention to what
is happening.

### Short clips now get the frames you asked for

Frame extraction asked ffmpeg for a pool of candidates and then picked
the best of them — but ffmpeg can only produce `duration ÷ interval`
frames, so on a short clip the pool arrived smaller than the budget and
there was nothing to pick between. At the defaults that starts at 20
seconds and gets worse all the way down: a **10-second clip produced
exactly 5 candidates for a 5-frame budget**, so every strategy sent all
five and behaved identically, and a 5-second clip sent 3 frames when
`ai_max_frames` said 5. Most Blink clips are 10-20 seconds long, which
made that the ordinary case rather than a corner of it — and it meant
`adaptive`, new above, did nothing at all on most of a typical library.

`ai_frame_interval` is now the *widest* spacing rather than a fixed one:
a clip too short to fill the pool at that spacing is sampled more often
until it does, down to a half-second floor, and never less often than
configured. Measured on rendered video across 400 randomised
motion-triggered clips of 4-20 seconds, the frames of the event actually
reaching the AI went up **47%** under `adaptive` and **17%** under
`uniform`, with `smart` unchanged. It costs nothing: how many frames are
*sent* is still `ai_max_frames`. The exception is `sequential`, which
sends one request per frame — on a very short clip it was previously
sending fewer requests than configured, and now sends the number you
asked for.

Everything that turns a frame number into a clip time — every security
event's offset, every track's dwell and speed, the evidence-quality
score — is told the real spacing, so a short clip's events are still
reported at the second they happened.

### A frame strategy that looks at the event, not the whole clip

Reviewing what the three frame strategies actually did turned up
something worth fixing. `smart` enforces a minimum gap between its picks
so they cover the whole timeline — good for reading a clip as a story,
and wrong when the thing worth seeing lasted three seconds. Measured on
a 60-second clip sampled every two seconds with a six-second event in
it, `smart` sends **exactly one frame of that event**, and stays at one
whether the budget is 5 frames or 10. The doubled budget a long clip
already receives buys no extra look at what actually happened.

**Frame Extraction Strategy** has a fourth option, `adaptive`. It takes
the peak-motion frame, the first and last for context, then works
outward from the peak through the event before spending anything
elsewhere — three to four frames of that same six-second event instead
of one. Leftover budget goes to whichever frames sit furthest from
everything already chosen, so a generous budget still ends up spread
rather than piled next to the peak.

It is careful about when *not* to do this. A clip has to concentrate 60%
of its motion into under a third of its length before there is an
"event" to aim at; wind in a tree, a slow pan, and two separate bursts
several seconds apart all fail that test, and on those it falls back to
`smart` and picks **identically**. So it is never the worse choice, only
a different one when there is something to aim at. `smart` remains the
default and nothing changes unless you pick the new option.

### The frame settings did not say what they did

Five user-facing claims about frame handling were wrong, including in
every language on the add-on's own Configuration page:

- **"uniform — extract exactly ai_max_frames at fixed time intervals"**
  is not what happens. Extraction pulls enough frames to cover a whole
  60-second clip — 30 at the defaults — and `uniform` then spaces
  `ai_max_frames` evenly across that pool.
- **"smart — extract 2x frames"** is misleading for the same reason: the
  2× only raises the pool above the 60-second coverage floor when
  `ai_max_frames` is above 15 at the default interval.
- **"With 5 frames and 2s interval, analysis covers approximately the
  first 8 seconds of the clip"** described behaviour from before that
  coverage floor existed. Coverage is the whole clip. Left standing, it
  tells you to raise `ai_max_frames` — and your bill — to fix a problem
  you do not have.
- **`ai_max_frames`** was described as frames *extracted*. It is the
  number *sent to the model*, which is the number that costs money.
- The docs said long clips get `ai_max_frames + 2` frames. The code
  multiplies by two: 10 at the defaults, not 7.

### A frame budget of 1 or 2 was quietly ignored

`ai_max_frames` accepts values as low as 1, and motion selection added
the entry, exit and peak frames before checking the budget — so asking
for one frame got you three, and on a paid provider that is triple the
image cost you configured, on every clip. Measured over 6,000 simulated
clips, the old code returned the wrong count 5,766 times at budgets of 1
and 2. The three are now taken in priority order while the budget lasts,
peak first: a single frame spent on the scene-entry frame of a security
clip is usually a photograph of an empty driveway. At budgets of three
or more the selection is unchanged, verified against 6,000 random clips
with zero differences.

### Live view starts several seconds sooner

A Blink live view only runs about 30 seconds, and too much of that was
being spent on a loading spinner. Two causes, both measured end to end
against a real MPEG-TS stream fed over a socket at realtime pace:

- ffmpeg inspects an unfamiliar stream before writing anything, and its
  default window is 5 seconds — a sixth of the whole session, gone before
  the first segment started. Capped, and the target segment length
  shortened so the first one can close sooner (the live window stays the
  same length). Time to a playable stream went from 9.1s to 5.3s, and to
  3.2s on a camera that sends keyframes more often.
- The tab then polled every 4 seconds to notice, so it could sit on
  "starting" for nearly 4 seconds after the stream was already playing.
  It now polls several times a second until the stream is up, then backs
  off.

Between them, the picture arrives several seconds earlier — which on a
30-second session is the difference between watching most of it and
watching the end of it.

### A camera called "Cam #2" quietly lost its name

Camera names and the dashboard's own titles were written into the generated
YAML unquoted, so YAML read them as YAML rather than as text. A camera
called `Cam #2` produced a card labelled just `Cam` — valid YAML, silently
the wrong name, nothing to notice. `Garage: Side` stopped the dashboard
loading at all, and a camera called `Off`, `Yes` or `123` came back as a
boolean or a number. The same omission ran through the recipe builders:
a service or entity field with a colon in it (`notify: mobile_app_x`, an
easy typo) or a Jinja template in it made the whole recipe unparseable
rather than something Home Assistant could reject with a useful message.
Everything a user types is now quoted on its way into YAML.

### "automation.blink_security_lights now exists" — it did not

After creating something, the tab reported an entity id built from the id
it had just sent. That is only right for a script. Home Assistant builds
an automation's and a scene's entity id from its *alias*, so 13 of the 16
automations named something that does not exist — "Blink – lights on for
suspicious activity" becomes `automation.blink_lights_on_for_suspicious_activity`,
not `automation.blink_security_lights`. Several aliases carry the
threshold you picked, so the entity id was not predictable from the recipe
at all. The tab now reports the name Home Assistant lists it under, which
is both true and the thing you actually go looking for.

### Creating something could aim at the wrong part of Home Assistant

The id of the thing being created is the last segment of the URL the
add-on posts to, and it was taken at face value. An id containing `../`
resolved to an entirely different Supervisor endpoint, which the add-on
would then call with its own Supervisor token — and the add-on's port 8099
has no Home Assistant login in front of it. Ids are now checked against
what Home Assistant actually allows before any request is built.

### Smaller fixes

- The Dashboards builder gave "Dashboard path" and "View path" the same
  id, so whenever both were on screen, clicking the *View path* label put
  the cursor in the *Dashboard path* box.
- Switching to another recipe while a Create was still in flight left the
  new recipe claiming it had just been created.

### Internal

- `analyzer.py`, at 5,214 lines the largest module in the add-on, is now an
  `analyzer/` package split along the seams it already had. `base.py` keeps
  `BaseAnalyzer` — everything that is the same whichever provider is
  configured: frame extraction and down-selection, prompt assembly, the
  vision and security layers, prompt-cache and token accounting, verdict
  parsing, the risk-threshold override and the face-recognition bypass. Each
  of `ollama_provider.py`, `moondream_provider.py`, `anthropic_provider.py`
  and `openai_provider.py` holds only what differs about talking to one API, and
  `factory.py` holds `create_analyzer()`. Nothing outside the package had to
  change: `__init__.py` re-exports the package's public surface, which is
  every name anything in this repo actually imports, and the provider
  modules depend on `base.py` and on nothing else in the package, so any
  one of them can now be read or changed without the other five in the way.
  A pure move: all 182 definitions are unchanged in their executable code,
  verified by comparing parsed syntax trees with docstrings stripped. Only
  docstrings differ, where they named a file that no longer exists.
- Two docstrings still pointed at `_time_of_day_segment`, which stopped
  existing under that name when `prompt_segments.py` was split out.
- `database.py`, at 3,545 lines the second-largest module, is now a
  `database/` package. `ClipDatabase` is still one class with the same
  public API — assembled from one mixin per job rather than sub-objects, so
  no caller and no test changed — but each job is now its own file: the
  clip library and its archive lifecycle, AI verdicts and token spend, the
  detections and security events behind them, face enrollments, the
  learning loops, the two background queues, per-camera state and the
  legacy SQLite import, over a `schema.py` holding the DDL and a `sql.py`
  holding the pure text and row helpers. A pure move, verified the same way
  as the analyzer: all 113 definitions unchanged in their executable code,
  and the DDL itself compared statement by statement — 32 statements,
  identical — so an existing database upgrades exactly as it did before.
- `media_server.py`, at 3,707 lines and 139 methods on a single class, is
  now a `media_server/` package with **one module per tab of the web UI** —
  library, status, live view, security feed, AI, AI usage, camera configs,
  vehicles, security events, sync module, feedback, faces, fine-tuning,
  storage and automations, plus the app shell — over a `support.py` holding
  the middleware and request plumbing and a `core.py` declaring the state
  every area reads. `MediaServer` is still one class with the same public
  API. Each area now registers its own routes, so adding an endpoint is one
  file rather than a handler in one place and a route line 3,000 lines away.
  Verified by comparing the built route table and the resolved handler for
  every endpoint against the previous version: 169 routes and 110 sample
  URLs, all identical. A new `tests/test_media_server_routes.py` keeps it
  that way — it fails if a route registrar is never called, if a handler
  ends up with no route, or if one endpoint starts shadowing another.
- `vision.py` is now a `vision/` package with one module per CV stage. The
  file was already written as "Stage 1: OpenCV preprocessing", "Stage 2:
  object detection", and so on down to "Orchestrator", so the seams were
  its own: `enhance`, `detection`, `depth`, `contact`, `pose`, `faces` and
  `pipeline`, over a `runtime` module holding what is genuinely
  process-wide and an `imaging` module holding the pure image arithmetic
  several stages share.
  One deliberate change beyond the move: a stage now reaches the shared
  runtime through its module (`runtime.torch_cpu_compatible()`) rather than
  importing the name. Importing the name would have copied the reference
  into six stage modules — which hides that there is only *one* native-
  import lock and *one* concurrency semaphore, and would have forced a test
  simulating "no torch" to patch a different target for every stage. All 74
  other definitions are unchanged in their executable code, verified by
  comparing parsed syntax trees with that qualification normalised away and
  docstrings stripped.
- Frame extraction assumed a 60-second clip rather than reading the
  length it was already given. That assumption is correct for every clip
  this add-on downloads — Blink does not record longer — so this changes
  nothing in normal use, and clips at or under 60 seconds are extracted
  from byte-identically. It only matters for a file that reached the
  library some other way, e.g. an unrelated MP4 dropped into the download
  directory and picked up by the library scanner, which would previously
  have been analysed on its first minute alone. Four lines; the caller
  already knew the duration.
- Two long parameter lists became objects. `create_analyzer` took
  twenty-four arguments; it now takes an `AnalyzerSettings` (how a clip
  is analyzed) and a `ProviderCredentials` (which API, and with what).
  Both matter beyond tidiness: the two analyzers built for tier-1 and
  tier-2 escalation must receive *identical* settings, and passing ten
  arguments at each of two call sites is one edit away from them quietly
  disagreeing about frame strategy or which cameras watch the car.
  `get_clips` similarly took fifteen; its twelve match conditions are now
  a `ClipFilters`, while sort/limit/offset stay loose because they answer
  a different question — "which clips" versus "how do I want them back".
- Five functions were carrying enough branching to be hard to follow:
  each provider's `fetch_models`, Moondream's per-frame result ranking,
  the Google Drive device-flow poll, face recognition's innermost match
  loop, and the vision pipeline's own `process_clip`. Each had one
  self-contained piece lifted out and named. The face one is
  safety-critical, so its arbitrary tie-break is preserved deliberately
  and says so.
- Every analyzer provider module is named `<provider>_provider.py`, and
  `tests/test_module_names.py` now enforces that no module is named after a
  package the codebase imports. Pyright resolves a bare `import <x>` to a
  same-named file in the *importing file's own directory* before it looks in
  site-packages, so a `moondream.py` containing `import moondream` resolves
  to itself — but only where the real package is missing, which is CI (the
  package is GPU-only and optional) and not a development machine that has
  it installed. That asymmetry is the whole hazard: it passes every local
  check and then fails somewhere else with an error that looks nothing like
  a naming problem.

## 6.0.5

### Live View: the last thing standing between it and playing

6.0.5 already fixed the player handing HLS to Chromium's own built-in
player instead of Video.js. That was real, and it was not the last one.
With Video.js's VHS engine finally in charge, VHS does what a native
player does not: it transmuxes every MPEG-TS segment in a Web Worker it
creates from a `blob:` URL. This add-on's own Content-Security-Policy set
`script-src` but no `worker-src`, so the browser fell back to `script-src`
— which does not allow `blob:` — and blocked that worker outright.

The result looked exactly like a broken stream and produced no error
anywhere: the player attached its source, fetched a single segment,
transmuxed nothing, buffered nothing, and sat on a black frame while the
playlist kept polling in the background. Nothing in the add-on's logs
could show it, because nothing in the add-on was failing. Library clips
were never affected — a plain MP4 plays natively and needs no worker,
which is why "clips work, live view doesn't" held for so long.

`worker-src 'self' blob:` is now part of the policy. Verified end to end
rather than by reading code: the real `LiveViewManager`, the real ffmpeg
arguments, the real HLS route and the real built frontend, fed by a
genuine MPEG-TS stream over a real socket, driven by a real browser.
Before the change, `buffered` was 0 and `currentTime` never moved; after
it, 16 seconds buffered and playback advancing 4.00s per 4s of wall clock,
with the picture visibly rendering.

### The dashboard embed card could never have loaded

The new Dashboards builder offers an iframe card as the no-setup way to
put the Security Feed on a dashboard. Every response carried
`X-Frame-Options: SAMEORIGIN`, and Home Assistant serves :8123 while this
add-on serves :8099 — a different origin — so the browser refused the
frame and the card rendered blank, with the reason visible only in the
console.

Kiosk pages requested over the direct port no longer send that header.
The exemption is deliberately narrow: it applies only to `?kiosk=1`, and
never to ingress requests, which carry `X-Ingress-Path` and keep
`SAMEORIGIN` — so the panel reachable through Home Assistant's own
authentication cannot be framed by anyone. What is left is a page that the
unauthenticated direct port already serves to anyone who can reach it.

### The Automations tab now builds automations, not just shows them

The tab used to be four fixed YAML snippets with someone else's thresholds
baked into them — an 8000 MB storage warning, a 10-second motion clip — and
a table of the two things the add-on published to Home Assistant. It is now
five builders, and everything they produce is generated from your own
settings and your own camera names.

**Automations** has twelve recipes, each with its own fields: suspicious
clip alerts (with confidence and risk floors, camera filter, and the
Companion-app keys that let one through silent mode), lights on when
something looks off, casting a camera view to a display, a spoken
announcement, new-clip and unusually-long-clip notifications, cloud and
local storage thresholds, a cloud-backup backlog watchdog, camera battery
low, "nothing has downloaded in *n* hours", and a daily summary. Pick one,
set it up, copy or download the YAML.

The two notification recipes can also attach the camera's own snapshot and
open somewhere useful when tapped. Both are emitted with each mobile
platform's keys side by side (iOS reads `url` and `push.sound.critical`,
Android reads `clickAction` and `ttl`/`priority`/`channel`, each ignoring
the other's), so one generated snippet works on whichever phone reads it.
The snapshot goes through Home Assistant's own camera proxy rather than the
add-on's port, because the phone reading the notification is usually not on
your network — but Home Assistant is already somewhere it can reach.

**Scripts & Helpers** covers the pieces automations call rather than
trigger: a `rest_command` + script that runs a download cycle from Home
Assistant, a cast-to-a-display script, a spoken storage report, a
security-alert lighting scene, template sensors that reduce both storage
percentages to ok/warning/critical, and a "pause Blink alerts"
`input_boolean` — which comes with an automation that un-pauses it after a
while, because a forgotten toggle silently disabling every alert is the
failure mode that helper has.

**Dashboards** builds a Lovelace view of camera tiles, storage gauges and a
status card, plus the `cast.show_lovelace_view` script that throws it onto
a Nest Hub or Chromecast. **Blueprints** offers three importable blueprints
for the automations people set up more than once — one per phone, one per
threshold. **Entities & Events** is the old reference table, expanded.

The **Notification Channels** test panel is unchanged and still on the
page.

### Camera tiles on a Home Assistant dashboard

Two routes, and the Dashboards builder writes both.

Home Assistant's Generic Camera integration can poll this add-on's own
snapshot endpoint, turning each Blink camera into a real `camera.*` entity
that any card — or a cast display — can show. That integration is UI-only
(it has had no YAML form since 2022), so the builder generates the fiddly
part instead: the exact, correctly-encoded snapshot URL per camera, the
entity id each one will end up with, and the Lovelace view referencing
them. Home Assistant fetches those images itself, which is what makes them
work on a display that cannot reach the add-on directly.

The other route needs no Home Assistant setup at all. Every tab of this web
UI now renders without its navigation when loaded with `?kiosk=1`, so
`?kiosk=1&tab=securityfeed` drops straight into an iframe card and shows
the Security Feed grid and nothing else. The viewing browser loads the
add-on directly there, so it has to reach that port — and an `http://`
add-on inside an `https://` dashboard is blocked as mixed content, which
the builder says on the spot rather than leaving you to find out.

### Three new things to automate on

None of the automations above could have been written before, because the
add-on published nothing to write them against. It now publishes:

- `sensor.blink_local_storage` — how full the clip library is, as a plain
  0-100 percentage in the state, measured against the storage quota when
  one is set and against the disk when it is not (the `basis` attribute
  says which).
- `sensor.blink_cloud_storage` — the same for the cloud backup account,
  with the upload queue's depth, failures and paused state as attributes.
  Deliberately named for the role rather than for Google Drive: OneDrive
  support is planned, and an automation written today should survive it.
  The `provider` attribute names whichever backend is in use.
- `blink_clip_analyzed` — fired for every finished AI analysis, suspicious
  or not, carrying the verdict, confidence, summary and the security
  layer's risk score and severity. The raw model response and the full
  prompt are left out on purpose: every event fired is stored in the
  recorder, and neither belongs there.
- `blink_camera_battery_low` — fired on a genuine ok-to-low transition,
  independent of whether this add-on's own battery notifications are
  switched on. Firing an event publishes a fact; what to do about it is
  the automation's business.

Both sensors are written at startup as well as once per poll cycle, so a
threshold automation is current within a poll interval of a restart rather
than after the first download. Either can report `unknown` — no cloud
account connected, or an account with unlimited storage — rather than a
misleading `0`, which a `numeric_state` trigger would read as "empty" and
could use to *clear* an alert.

### Live View: fixed for real this time, and here is the actual reason

Live View failed with "The media could not be loaded, either because the
server or network failed or because the format is not supported" while the
stream behind it was working perfectly — the giveaway being the real,
playable `liveview` clip the very same session left in the library. Earlier
releases treated that message as a symptom of the stream ending
(5.5.2 added the end-of-stream marker) or of sourcing the player too early
(5.4.2 waited for `ready()`). Both were genuine bugs, and neither was this
one.

The cause was one line of player configuration, and it is not in the
streaming code at all. Video.js was created with
`html5: { vhs: { overrideNative: false } }` — "if the browser says it can
play this itself, let it". When that was written, no non-Safari browser
claimed HLS. Chromium now ships its own built-in HLS player, so
`canPlayType('application/vnd.apple.mpegurl')` answers "maybe" there, and
the playlist was handed straight past Video.js's own VHS engine to that
native player.

What that player cannot do is *start* on a live playlist that has only
just come into existence and lists a single segment — which is precisely
the moment this add-on declares a session live and points the player at
it, every single time. It gives up with `MEDIA_ERR_SRC_NOT_SUPPORTED`, the
generic message above. Nothing in the add-on's own logs could show this,
because nothing in the add-on was failing: ffmpeg kept publishing
segments, the session stayed healthy and "live", and the camera streamed
(and recorded) throughout.

None of this was reasoned about from the code. It was reproduced end to
end first — the real `LiveViewManager`, the real ffmpeg arguments, the
real HLS route, a relay feeding genuine MPEG-TS over a local socket, and a
real browser — where the error reproduced character for character, with
`vhsActive: false` and `Range:` request headers proving the native player
had taken the source (VHS never sends those). Attaching a second player to
the same session a few seconds later, once the playlist had grown past one
segment, then succeeded; swapping the order of the two swapped which one
failed, which is what pins the failure to the live edge rather than to the
stream. VHS played the same one-segment playlist without complaint.

Video.js's own default policy is used from now on instead of a hard-coded
`false`: VHS everywhere, except Safari, whose native HLS support is
genuinely the better path there and the only one that works at all on
iOS.

### A single playback hiccup no longer kills the rest of the session

Video.js never retries a source it has errored on, and nothing re-sourced
the player while the session id stayed the same — so any one-off failure
(a segment rotated out from under a slow request, a playlist read in the
instant ffmpeg was rewriting it) left a dead player for the remainder of an
otherwise healthy session. A playback failure now reloads the same session
on the next status poll, up to three times, before the error is taken as
the stream's final answer.

This is doing real work, not just hedging. Safari and iOS keep the native
player after the fix above — deliberately, because VHS needs Media Source
Extensions, which iOS Safari does not have — so they can still meet the
same live-edge failure. Exercised directly against a native player
attaching at the live edge: it failed twice with the same
`MEDIA_ERR_SRC_NOT_SUPPORTED`, then the third attempt played through.
Before this change, the first of those was the end of it.

A related dead end is fixed alongside it: when
the player became ready a moment too late to use a source, the session was
still recorded as "already sourced", so every later poll mistook it for
playing and it was never loaded at all.

### Object detection was being handed frames no model was trained on

A house reported as a "truck", a second "person" standing beside the only
one there, a "cat" in a clip with no animal in it. These are not simply the
model being wrong: the detector was being fed the wrong pictures.

Frames are CLAHE contrast-boosted and non-local-means denoised before
analysis, which is the right thing to do for the *prompt* images — it lifts
a dark night frame into something a vision-language model can read. Those
same enhanced frames were also what YOLO scanned. YOLO was trained on
ordinary photographs, and aggressive local contrast normalisation is not
one: it invents structure exactly where there is least real signal, which
on a night driveway is most of the picture.

Measured, not assumed. Over the 128-image COCO128 set, pushed through this
add-on's own pipeline (ffmpeg's 640-wide rescale, then the enhancement
byte-for-byte) and scored against the published ground truth at IoU 0.5,
enhancement lost real detections on every model tried, and came out behind
on F1 every time — whichever way its false-positive count happened to move:

| model | F1, raw frames | F1, enhanced | real detections lost |
| --- | --- | --- | --- |
| `yolo26n` | 0.710 | 0.688 | 10 of 253 |
| `yolo26s` | 0.742 | 0.731 | 12 of 283 |
| `yolo26m` | 0.793 | 0.773 | 13 of 308 |
| `yolo11n` | 0.689 | 0.679 | 8 of 251 |

On a real night scene it is worse than those averages suggest, because
that is where local contrast normalisation has the least to work with.
Running the frame from the report above through both paths on `yolo26m`,
at the 640-wide size the pipeline actually uses:

| | raw frame | enhanced frame |
| --- | --- | --- |
| the car in the driveway | 0.85 | 0.74 |
| the person by the car | **0.45** | **0.11** — below the keep threshold |
| a car that is not there | — | 0.32 |

So the enhancement was inventing a vehicle and all but erasing the real
person in the same frame. On `yolo26n` the same comparison turns the one
correct detection into three, the two extras being a phantom `car` and a
phantom `truck` — the exact failure in the report.

Every model stage now scans the raw frames. This is not a new idea and not
a tuning tweak: it is the rule the pipeline already applied to face
recognition, for the same reason (enrolled faces are embedded from raw
reference photos, so matching enhanced frames against them compares two
different measurements). Object detection, tracking, depth, contact
segmentation, pose and the vehicle colour fingerprint were the stages still
on the other side of it. The prompt images are unaffected and are still
enhanced.

It is a change to the frames, not to any model, so it applies to every
selectable model — `yolo26n` through `yolo26x`, `yolo11n` through
`yolo11x` — and to the stages that have no model choice at all. It does
not make detection perfect: a nano model looking at a dark street will
still make mistakes, and a larger model is still the bigger lever there.
What it removes is a class of mistake the add-on was manufacturing.

Two neighbouring knobs were measured and deliberately left alone, so the
question does not have to be reopened from scratch next time.

*Inference size* stays at 640. Raising it looked promising on the reported
frame alone — on `yolo26m` the person went from 0.45 to 0.73 at 960, and
two real cars the detector had missed entirely appeared. Across the whole
COCO128 set it does not hold up: `yolo26m` does gain (F1 0.793 to 0.810)
but at 2.2x the inference time, while `yolo26n` — the default — gets
steadily *worse* (0.710, then 0.696 at 960, then 0.668 at 1280, its false
positives climbing from 39 to 73). 1280 collapses both. These models are
trained at 640, and pushing past that trades precision for a little reach,
more harmfully the smaller the model. There is no single value that is an
improvement for every selectable model, which is what this would have to be.

*The tracker's confidence floor* stays at 0.1 with the existing
after-the-fact filter. `model.track()` only defaults to 0.1 (it has been
overridable since some ultralytics version at or before 8.4.155, so the
comment calling it hard-set has been corrected), but raising it would deny
ByteTrack the weak boxes it re-attaches to tracks it already trusts. That
is not theoretical: replayed over a realistic twelve-frame static-camera
clip, the *enhanced* frames pushed the one real person down to 0.13-0.46,
and seven of that person's twelve sightings survived only because the
tracker had vouched for them. On raw frames the same person scores 0.32-0.62 on every
frame and not one box needs that rescue — the safety net is still there,
it simply stopped being load-bearing.

It is also cheaper. The denoiser is by far the most expensive thing the
vision pipeline does without a model behind it — about 200 ms per frame on
the development machine, and it was running over the whole temporal scan
set, up to 12 frames per clip, on top of the prompt frames. It now runs
only on the handful of frames the prompt actually uses.

One stage was worth checking rather than assuming, since it feeds the
impact rule that can withhold the face-recognition bypass: the before/after
comparison that notices a vehicle changing during a clip. Denoising might
plausibly have been steadying it. Measured on the same night frame with
synthetic sensor noise added, its noise floor is *lower* without the
enhancement at every noise level tested (0.010 vs 0.017 at the mildest,
0.054 vs 0.077 at the harshest, against about 0.36 for a genuinely
different region) — CLAHE was amplifying noise faster than the denoiser
removed it. That path gets quieter here, not louder.

**One-time effect on protected-vehicle identification.** A camera's
learned vehicle colour fingerprint is measured from these same frames, so
one learned before this release is no longer measured the same way as what
it is now compared against. That is not a rounding difference: on real
night footage the same car's raw and enhanced fingerprints score about
0.72-0.88 cosine against each other, while two genuinely *different* cars
score about 0.69 — close enough to blur the distinction the fingerprint
exists to make, and the slow blend that keeps a signature stable would
take dozens of clips to walk it back. Upgrading therefore clears the
stored fingerprint once, and only the fingerprint: the learned parking
position and sample count are measured the same way as before and are kept,
so identification keeps working on zone and position while the next
confident sighting relearns the colour in a single step. Nothing needs to
be reset by hand, and the Vehicles tab's own "Reset" button is unchanged.

### "missing=depth estimation,contact segmentation,pose estimation" on almost every clip

Not a broken install, and not those stages failing — but not right either.

Depth estimation, contact segmentation and pose estimation all answer one
question: *how close did this subject get to that vehicle*. They are pointed
at a subject/vehicle pair, so on a clip with a person and no car in frame,
or cars and nobody around, there is no pair and nothing for them to measure.
That is most clips. The pipeline reported it as `missing=`, in the same list
it uses for a stage that was switched off or whose dependency was absent.

Those are opposite things, and everything downstream was reading the
conflated list:

- **The AI prompt** was told "Evidence sources unavailable for this clip:
  depth estimation, contact segmentation, pose estimation" on clips where
  no such evidence was ever called for — priming the model to treat its own
  reading as thinner than it was.
- **The evidence-quality score** docked the clip for it. `stage_coverage`
  was `1 - unavailable / 4`, so three not-applicable stages scored it at
  0.25 instead of 1.0, taking about 0.075 off the overall quality of
  virtually every ordinary clip.
- **The risk score** is damped by evidence quality, so those same clips came
  out roughly 3% lower in risk than the evidence warranted — small, but
  systematic, and in the under-reporting direction.

The two are now tracked separately. `stage_coverage` is scored over the
stages that actually had something to contribute ("of those that could have
spoken, how many did"), and when none were applicable the factor is dropped
entirely and the remaining weights renormalize — the same treatment
`subject_size` already gets on a clip with no subject in it. The prompt's
"unavailable" line now only names stages that genuinely could not run, and
the log line gained a separate `n/a=` field so the distinction is visible
where it was first noticed.

Expect evidence-quality percentages to read slightly higher than before on
ordinary clips, and risk scores to rise a little with them. That is the
correction, not a new inflation: the old numbers were carrying a penalty
for questions that were never asked.

Worth knowing while reading that log line: `ai_pose_estimation_enabled`
defaults to **off**, so pose estimation will keep appearing — correctly,
under `missing=` this time — until it is switched on.

### Stopping a session now tells Blink it has stopped

blinkpy tells Blink's cloud that a live-view command is finished from a
cleanup step that only begins once the relay has been shut down. This
add-on cancelled that task the instant the sockets closed, killing the
request mid-flight — so Blink could be left believing the live view was
still running, with the camera streaming and recording for a session
nobody was watching, and the next attempt coming back throttled. This is
the likely source of the `blinkpy.auth: Connection error. Endpoint
.../command/<id>/done/ possibly down or throttled` errors seen in the log.
The relay now gets a short grace period to finish its own cleanup, and is
only cancelled if it overstays it — bounded, because switching cameras must
never wait on Blink's cloud.

### Dependency Updates

- Updated @primeuix/themes to 3.0.1
- Updated video.js to 8.24.1
- Updated vue to 3.5.43
- Updated @types/node to 26.6.2
- Updated eslint to 10.11.0
- Updated jsdom to 30.1.0
- Updated prettier to 3.9.8
- Updated eslint for e2e to 10.11.0
- Updated python-slugify to 9.1.0
- Updated anthropic to 1.7.0
- Updated openai to 3.16.2
- Updated ultralytics to 8.4.155

## 6.0.4

### Why prompt caching is still reporting 0% on OpenAI

6.0.3 moved the static part of the prompt ahead of the frames. That is a
requirement for prompt caching and was genuinely broken before, but it was
not sufficient, and the hit rate stayed at a flat 0%. Measured against a
real account rather than reasoned about, with this add-on's exact request
shape — eight frames, a strict output schema, reasoning effort "medium" —
the reason is now precise.

OpenAI does not let an application decide where a reusable prefix ends. On
every model reachable through Chat Completions it places the cache
boundaries itself, at fixed intervals counted from the start of its own
hidden system content, and a prefix is only cacheable if it is long enough
to reach the first one. On `gpt-5.4-nano`:

| Static prefix (incl. system message) | Tokens cached |
| --- | --- |
| 1,407 — what this add-on sends today | 0 |
| 1,832 | 0 |
| 1,882 | 1,792 |
| 4,132 | 1,792, then 3,840 |

So the first boundary sits between 1,832 and 1,882 tokens, the next 2,048
beyond it, and this add-on's prefix — the configured `ai_prompt` plus the
camera's own description, about 1,400 tokens with the system message —
lands roughly 450 tokens short of it. Nothing about the ordering was wrong;
the prefix is simply too short to reach a boundary, and every request paid
full price for a prompt that was 30% identical to the one before it.

It is not made longer here. The only two sizeable blocks that could be
moved up are the protected-vehicle rules and the output rules, and both are
rendered differently depending on whether the vehicle is in frame, so
hoisting them would split the cache in two — while breaking the deliberate
"which car is yours, then what counts as too close to it" ordering and
moving the output rules, whose examples are the strongest prior a small
model has, away from the end of the prompt. A caching saving worth a few
cents a month does not justify re-tuning a prompt that decides whether a
break-in gets reported. A longer configured `ai_prompt` crosses the
threshold on its own, and the logging below now says when it has.

`prompt_cache_key` is sent on every request from now on: it is OpenAI's
documented lever for cache *routing* on these models, since an entry lives
on one machine and is only read by a request that reaches it. It is derived
from the reusable prefix itself, so cameras sharing a prompt share a key, a
re-worded prompt moves to a new one, and nothing about the install is
encoded in it. It is not what was keeping the hit rate at zero, and it is
not claimed to be.

### GPT-5.6 and GPT-6 cannot cache through this API at all

Worth recording, because the documentation reads as though they can, and
the fields for it exist and are validated on Chat Completions — an invalid
breakpoint mode is rejected with HTTP 400.

On `gpt-5.6-luna` and `gpt-6-astra`, an explicit cache breakpoint marking
the end of the static prefix produced zero tokens read and zero written,
in every layout tried: the breakpoint inside the user message, merged into
the system message, in a message of its own, under implicit mode and under
explicit-only mode, at static prefixes up to 8,132 tokens. The same padding
that makes `gpt-5.4-nano` cache 1,792 tokens makes these models cache
nothing, because they have no interval boundaries to reach either. Their
prompt caching is a Responses API feature, and this analyzer speaks Chat
Completions.

The fields are therefore deliberately not sent. They would be inert, and
`{"mode": "explicit"}` suppresses the implicit breakpoint, so sending it
would be a way to turn caching off the moment the rest of it started
working.

Anthropic is unaffected by all of this — it takes an explicit
`cache_control` breakpoint that does work, already in the right place as of
6.0.3. Its per-model minimum applies instead, and is published: 4,096
tokens on `claude-haiku-4-5` (the default) and `claude-opus-4-6`, 2,048 on
`claude-opus-4-7`, 1,024 on Sonnet-class models and `claude-opus-4-8`, and
512 on `claude-opus-5`.

### Saying so when caching does nothing

Both providers decline to cache the same silent way — zero tokens read,
zero written, no error — so the only way to find out used to be a billing
dashboard. Three consecutive requests with no cache activity now log it
once, naming the provider, the model and the size of the prefix. Every
analysis also reports `cache=<read>r/<written>w` on its existing one-line
summary, so a run can be checked from the add-on's own log.

### An OpenAI 404 dumped a stack trace and looked permanent

A clip failed with `openai.NotFoundError: Error code: 404` and a
twenty-line traceback through the OpenAI SDK, then analysed correctly a
minute later on the automatic retry.

A 404 from Chat Completions is two unrelated failures sharing one status
code. With an error body naming the model it is a permanent
misconfiguration — the model does not exist, or the key has no access to
it — and retrying three times only delays saying which setting is wrong.
With no body at all, as here, it did not come from the API but from in
front of it, and the next attempt usually succeeds. These are now told
apart: the first names the model and the setting to check and is not
retried, the second gets a single line and keeps its retries. Neither
prints a stack trace any more, and nor does any other API status error —
every frame of it was inside the provider's SDK, and it buried the status
code and message that actually said what happened.

### Running out of API credit failed clips permanently

An empty account balance is not a rate limit, and both providers were being
treated as though it were.

- OpenAI reports it as an HTTP 429 with code `insufficient_quota`, which
  was logged as "rate limit hit — analysis will resume on the next cycle".
  It does not resume on the next cycle, or any cycle, until credit is
  added.
- Anthropic reports it as an HTTP 400, which counted as a malformed request
  and marked the clip permanently `failed` — a status nothing ever
  reselects. Topping the account back up would have left a silent gap in
  the library.

Both now say what actually happened and where to fix it. More importantly,
a clip is no longer charged a retry for an outage that had nothing to do
with it: when the provider itself is unavailable, the clip is requeued
keeping its place and its remaining attempts, so an outage lasting longer
than a few cycles no longer marks every queued clip failed.

### GPT-6

`gpt-6-astra` was invisible: not priced, and filtered out of the model
picker entirely, because every prefix this add-on matches on says `gpt-5`
and nothing in `gpt-6-astra` contains it. Typing the id in by hand would
also have sent it the legacy `max_tokens` parameter that the reasoning
models reject. It is now priced ($10.00 / $50.00 per million), offered, and
sent the same parameters as the rest of its generation.

## 6.0.3

### Weekly and monthly AI spend

The AI Usage tab could answer "what did today cost" and "what has this cost
since I last cleared the stats", but nothing in between — and the question
people actually ask about a metered API is what it costs per week and per
month.

The daily table is now a **Usage History** section with a Day / Week / Month
control. Week buckets by ISO week, Month by calendar month, both in local
time and both respecting Clear Stats exactly as the daily view does. Each
view ends in a **Total** row, since the point of looking is the total rather
than a column to add up by eye. Costs are still priced per model before
being summed, so a week spanning a cheap tier-1 model and an expensive
escalation model is priced correctly rather than at one blended rate, and a
period with no priced model shows N/A instead of an invented $0.00.

It loads nothing extra until you ask for it. The usage payload is polled
every ten seconds, and a year-wide aggregate has no business running on
every one of those ticks for someone who never opens the view — so the
rollups live behind their own endpoint, fetched the first time you switch
away from Day and then refreshed on the poll only while they are actually on
screen. Opening the tab costs exactly what it did before. Both granularities
arrive in one response, so switching between Week and Month is instant.

### Prompt caching never actually cached anything

Both cloud providers that support prompt caching bill a repeated prompt
prefix at a large discount, and this add-on sends a very repetitive
prompt: the analysis rules and the camera's own description are identical
for every clip on a camera, and account for roughly 30% of each request.
Neither provider was reusing a single token of it.

- **Anthropic wrote a cache entry per clip and never read one back.** The
  cache is a *prefix* match — the entry is keyed on everything rendered
  before the marked block, not on the block itself. The frames were
  emitted first, so each entry was keyed on that clip's own image bytes
  and could never match the next clip. The static text now goes ahead of
  the frames, which is what makes the cached bytes repeat from clip to
  clip. Until now this was worse than not caching: cache writes bill at
  1.25×, so every request on a model whose minimum the prompt cleared
  paid a premium for an entry nothing ever read.
- **OpenAI was never given a prefix it could match.** Its caching is
  automatic — there is no marker to place; it reuses a prompt prefix over
  1024 tokens that it has seen recently. With the frames first, nothing
  beyond the short system message ever repeated, so the hit rate sat at a
  flat 0% across millions of input tokens. The same reordering applies.

The model reads exactly the same prompt text either way — only its
position relative to the frames changed, so rules and camera context come
first, then the frames, then that clip's own evidence.

Three caveats worth stating plainly.

Cache entries expire: about five minutes on Anthropic, about thirty on
current OpenAI models. The saving therefore depends on a camera being
analysed again within that window — the norm while clips are arriving,
nothing while the property is quiet. Reads refresh the timer, so a busy
period keeps itself warm.

Anthropic sets a minimum cacheable prefix per model that this prompt does
not clear on all of them: `claude-haiku-4-5`, the default, requires 4096
tokens against a prefix of roughly 1600, as does `claude-opus-4-6`, and
`claude-opus-4-7` requires 2048. On those, caching stays inert and
nothing is lost; the saving arrives on a Sonnet-class model, `opus-4-8`
or `opus-5`, whose minimums the prefix clears. OpenAI's 1024 is cleared
comfortably on models that support caching at all (older `gpt-4` and
`gpt-4-turbo` do not, and are simply unaffected).

Cache writes are not free on either provider any more: Anthropic bills
them at 1.25×, and so do OpenAI's GPT-5.6-and-later models, where cached
reads in turn drop to 0.1×. Older OpenAI models add no write charge and
discount reads at a model-dependent rate. In every case a prefix reused
even once pays for the write, which is the normal case here.

### Cached tokens went missing from the AI Usage tab

Anthropic reports tokens served from, or written to, the cache in their
own fields, and counts only the remainder in `input_tokens` — which is
what the usage table was recording. On a cached request that omits the
majority of the prompt, so enabling caching would have quietly made the
numbers look far better than the work actually done. The three are now
summed into the true prompt total. OpenAI already includes cached tokens
in its own count and needed no adjustment.

### Dependency Updates

- Updated python-dateutil to 2.9.0.post0
- Updated anthropic to 1.6.0
- Updated openai to 3.14.1
- Updated ultralytics to 8.4.154
- Updated @vitejs/plugin-vue to 6.0.9
- Updated vitest and @vitest/coverage-v8 to 5.0.1
- Updated @vue/test-utils to 2.5.1
- Updated prettier to 3.9.7

## 6.0.2

### The AI described a person who was never there

A clip of four parked cars and nobody in it came back as *"A person is
walking along the street in the distance and does not approach or touch
any vehicle."* Two things in the prompt caused that, and both are fixed.

- **The detector's clearest finding never reached the model.** Object
  detection sweeps every sampled frame, so "not one person in any of
  them" is the strongest single fact this add-on produces about a clip —
  and the prompt only ever listed the classes that *were* found, which
  says nothing about the one that wasn't. The OBJECT DETECTION section
  now states it outright. It stays evidence rather than a rule: a person
  who is distant, small, or partly hidden is exactly what a compact
  detector misses, so the model is told to describe one it can plainly
  see and disregard the line — and the line never touches the suspicious
  verdict, since a vehicle can damage another vehicle with nobody
  present. A detector that was switched off or unavailable still says
  nothing at all, which is not the same as finding nothing.
- **Every example in the output rules described a person.** In a prompt
  of some nine thousand characters, the examples are the strongest prior
  a small model has, and all of them pointed the same way. Each set now
  pairs a person with a subject-free alternative, and the rules say
  outright that the examples govern length and tone, not content — plus
  that a clip where nothing happened is a normal result to report as
  such, not a failure to find something.

### One dog counted as two

Object detection reported more of a thing than was ever there — a single
subject crossing the frame could come back as two or three, and classes
appeared that the clip did not contain.

The cause is a threshold that was never meant to be ours. Ultralytics'
`track()` forces a confidence floor of 0.1, deliberately: ByteTrack's
second matching stage wants weak boxes so it can re-attach them to tracks
it already trusts. It never *starts* a track from one — that needs 0.25.
On top of that, ultralytics skips filtering its results altogether on any
frame where the tracker produced no active track, handing back the raw
0.1-threshold predictions with no track ids at all. On frames sampled
seconds apart that is most frames, because ByteTrack activates a new track
only on its first frame and cannot re-match a subject that has moved.

So every weak guess was being stored as a real detection. Measured on a
synthetic clip of one person crossing a backdrop that yields no detections
on its own: spurious people at 0.13–0.22 and a phantom car at 0.12, and a
count of two for one person. Detections now have to clear the same 0.25
the tracker uses to open a track, unless the tracker itself gave the box
an id — a box it matched to an established track is the recall that low
threshold exists to buy, and is kept whatever its score.

Genuine subjects are nowhere near the line: in the same measurements a
real person scored 0.64–0.88 all the way down to 14% of the frame height,
and below that was not detected at all, at any threshold. The same
measurements now return one person for one person, two for two, and three
for three.

This also mattered beyond the count. Those phantom classes went into the
analysis prompt's list of what was detected, and a single junk "person"
box was enough to suppress the new "no person was detected" grounding
described above.

### Detection boxes were drawn in the wrong place

The clip modal's **Boxes** overlay drew every box stretched downward, well
below the thing it belonged to, while the labels sat correctly on the cars
they named. An `<svg>` is a replaced element, so pinning it with `inset: 0`
alone did not stretch it the way it does an ordinary `<div>`: with no width
or height of its own it took the 1:1 ratio of its `viewBox` and rendered as
a square as tall as the player is wide, so every box was displaced by the
video's aspect ratio. The overlay is now given an explicit size. The e2e
test covering this checked the SVG's coordinate attributes, which were
right all along — it now also checks where the boxes actually land.

### Other bug fixes

- **The SAM2 contact-segmentation model no longer warns on every start.**
  The published `facebook/sam2.1-hiera-tiny` checkpoint still describes its
  rotary position embedding with `memory_attention_rope_theta`, a key
  transformers 5.x accepts only through a deprecation shim — hence the
  `memory_attention_rope_theta is deprecated and will be removed in v5.0`
  line in the log next to "Loading SAM2 segmentation model". Once that shim
  goes away the value would be dropped silently rather than loudly, so the
  add-on now translates it into the `rope_parameters` form transformers
  reads today before handing the config over. Verified against the real
  checkpoint: identical config, identical weights and bit-identical
  segmentation output, minus the warning.
- **A failing frame extraction now logs what actually went wrong.** Both
  places that pull JPEG frames out of a clip with ffmpeg — clip analysis
  and the AI tab's frame preview — logged the first 200 characters of
  ffmpeg's error output, which is exactly ffmpeg's own version and build
  banner and nothing else. So `ffmpeg exited 234 for <clip>` was followed
  by the compiler it was built with, and never by the reason. The banner is
  now suppressed and the *end* of the error output is kept, where ffmpeg
  states the cause (for exit 234: a clip whose video track holds no
  decodable frames — already handled, just never explained).

### Dependencies

- The Docker image's `transformers` floor was still `5.16.1` while the
  Python package metadata asked for `5.17.0`, so the shipped image and a
  local install could disagree about the minimum. Both now say `5.17.0`.

## 6.0.1

### Security Events tab (renamed, and redesigned)

The **Security** tab is now called **Security Events**, which is what it
actually lists. It has also been rebuilt visually. It previously used
PrimeVue's `Timeline` with its "opposite" slot, which spent roughly half
the tab's width on a column containing nothing but a repeated date, and
every "muted" piece of text on the page referenced a `--text-muted`
custom property this design system has never defined — so timestamps,
risk scores, the intro and the AI's own summary all rendered at
full-strength body colour, flattening the page into one undifferentiated
block of white text.

- Rows are now day-grouped ("Today" / "Yesterday" / "Monday, Sep 15")
  along a real timeline rail, each event a card carrying a severity-
  coloured edge and rail dot, a larger thumbnail (with the event's own
  timestamp on it, and a play affordance on hover), the camera and time
  as the row's heading, and a risk pill tinted in the row's own band.
- The AI model's summary is set apart as a quotation rather than running
  into the code-computed line above it, since the two are different
  claims about the same clip.
- The severity summary is now a card: a proportion bar over four
  severity tiles with real numbers. Its meter was a PrimeVue
  `MeterGroup` passed a `labels-visible` prop that does not exist, so
  the legend it was meant to suppress rendered anyway, duplicating the
  counts beside it; it is now a hand-rolled bar with no such surprise.
- The evidence panel opens as an inset panel inside its own row, with
  risk and evidence-quality as labelled bars, and each event's timestamp
  as a real button rather than an underlined number.
- The filters moved into a toolbar that also says how much of the
  timeline is on screen, and the empty state explains itself instead of
  being a bare grey strip — including telling apart "nothing has been
  analyzed yet" from "nothing matches the filters you picked", which it
  previously reported as the former either way, with a one-click way out
  of the latter.

### The clip modal's AI Analysis panel

The panel's security-assessment block referenced a set of CSS classes
(`.ai-security`, `.ai-security-list`, and the rest) that were never given
any styles at all, so the deterministic layer's findings rendered as a
default browser bullet list — long detail lines wrapping back under the
marker — directly underneath text set at the same size and weight as
everything else in the panel.

- The verdict, its confidence (now a meter as well as a number) and the
  model's own sentence are banded together as one tinted statement rather
  than three loose lines.
- The panel is divided into labelled sections — **What was detected**,
  **Security evidence**, **Verdict feedback**, **Face recognition** — so
  the feedback and face-report buttons at the bottom no longer read as
  stray controls with no subject.
- Security events are proper rows with a timestamp chip, and risk and
  evidence quality are labelled bars, matching the Security Events tab's
  evidence panel.
- The panel used to collapse with a hardcoded 500px cap its content had
  long since outgrown: with a security assessment, the raw response or the
  feedback form open, everything past that height was cut off with no
  scrollbar and no way to reach it. It now expands to whatever its content
  actually needs.

### Google Drive backup

A full Google Drive was a bad day for this add-on. It kept trying, one
clip per cycle for as long as the Drive stayed full, writing each one off
as a permanent failure — which is how the Storage tab ended up under
hundreds of rows all reading "Google Drive storage quota exceeded", in a
single unbounded list with no pagination, no way to dismiss them, and no
way to stop uploading short of disconnecting the account.

- **Uploads now pause themselves when Drive is full**, and say so — on the
  Storage tab and as a notification. There is nothing to retry against a
  full Drive: it clears when someone makes room, not on a timer. Press
  **Resume Uploads** once there is space.
- **A Pause Uploads / Resume Uploads button**, so stopping backups no
  longer means Disconnect — which throws away the OAuth tokens and the
  chosen backup folder to achieve it. The choice persists across restarts,
  since a restart is exactly when someone who paused because Drive was
  full would least expect uploads to start again on their own.
- **A clip that could not upload because the Drive was full or rate-limited
  stays queued** rather than being recorded as failed. It was never the
  clip's fault, and it will upload fine once there is room. This is what
  stops the failure list growing in the first place.
- A rate limit — which does clear on its own — gets a timed hold-off
  instead of a pause, and the tab says when it will try again.
- **The failed-uploads list is paginated**, shows the true total rather
  than however many fit, and summarizes the distinct reasons so one
  problem reads as one problem.
- **Failures can be dismissed**, individually or all at once, instead of
  Retry being the only way to make one go away. Clearing only removes the
  queue row: the clips themselves are untouched, and are still eligible
  for backup later.
- **Deleting an archive now clears up after itself in Drive.** It already
  trashed each clip's backup, but left the whole `<date>/<camera>` folder
  scaffolding those clips lived in standing there — which, browsing Drive
  afterwards, looks a great deal like nothing was deleted at all. Folders
  the deleted clips came from are now trashed too, but only the ones Drive
  itself confirms are empty, so anything you put in one of them keeps it.
  The toast also says how many backups went, since whether they did is the
  one part of this you cannot see from the Storage tab.
- **A Drive refusal to delete a backup is no longer silent.** It returned
  a bare failure, which looked exactly like having nothing to delete; the
  log now carries Drive's own status and reason. A file that is already
  gone counts as deleted rather than as a failure, so the count stops
  under-reporting on a re-run.

  For the record, this was never a permissions problem: the `drive.file`
  scope this add-on uses covers deleting the files it uploaded.

### Bug fixes

- **Object-detection chips counted every box, not every object.** The
  detector runs over every sampled frame, so a driveway with three cars
  parked in it across eleven frames reported "33 cars". The count is now
  how many distinct ones appeared in the clip, by the tracker's own
  identities — the same ones the security layer groups its events by, so a
  clip whose events read "2 separate people were tracked" can no longer sit
  above a chip saying 1. Each chip also names what it counted ("3 cars",
  not "33"), with the raw box total kept in its tooltip. The count is
  therefore only as good as the tracking, which is only as good as the
  number of frames analyzed; where no track ids were recorded at all it
  falls back to the most seen in any single frame.
- A deprecated `word-break: break-word` in the clip modal's raw-response
  box is now the standard `overflow-wrap: break-word`.
- **The Status tab's activity chart could not be used without a mouse.**
  Each day's bar filters the Library to that day, but was a plain `<div>`
  with a click handler — no focus, no Enter or Space, nothing announced.
  Each is now a real button, named for what it does ("Show the 3 clip(s)
  from Mon, Jan 5") rather than the bare "3 clips" of its tooltip, with a
  visible focus ring.
- **Model-cache HTTP traffic no longer floods the add-on log.** Bringing
  up the optional vision pipeline emitted around thirty `httpx` lines in a
  row, each a 307 or 302 redirect to a CDN followed by a 200. Nothing was
  wrong — that is the Hub revalidating each cached config file, and the
  model weights themselves were already on disk — but it read like a wall
  of errors and buried the add-on's own startup lines. Those requests are
  now filtered out; `httpx` otherwise keeps its level, since its one line
  per AI-provider request is worth having.
- The clip modal no longer opens as a black void. Its video area is held
  at the shape it will settle into and filled with the clip's own
  thumbnail plus a spinner, and the title and metadata grid render as
  placeholders, so nothing below them moves when the details arrive —
  measured at a 246px jump before this change and none after.
- The clip modal no longer carried the previous clip's star state and
  tags into the next one while it loaded. Beyond showing the wrong
  values, the star toggled *from* them — clicking it during that window
  could write the previous clip's state onto the clip on screen.
- The About dialog advertised the version it was built at, hardcoded, and
  had been left behind at 6.0.0 — it now moves with the release like the
  other six places the version lives.
- The Security Events tab had no page gutter, so its heading sat against
  the top of the viewport and the timeline rail against the sidebar. It
  now uses the same 1.75rem every other tab does.
- A security event for a subject caught in a single frame said "was
  visible for at least 0s, seen once"; it now says "was visible only
  briefly". A subject crossing leftwards is described as "moving left
  across the frame", matching the rightwards phrasing.

## 6.0.0

The v6.0.0 upgrade series so far: a Python floor bump, a full dependency
refresh, a vision-pipeline model upgrade with a genuinely new capability
(persisted, queryable object detections), two rounds of AI-analysis-
pipeline work — a full correctness review, the object-detection
clip-modal feature, sharper vehicle/zone-proximity intelligence,
automatic retry of transiently-failed analyses, reliability/cost
improvements to the Anthropic and OpenAI request paths, and a
frame-selection pipeline review — a collapsible nav sidebar, viewing
Sync Module local-storage clips from the Sync Module tab, a mobile-focused
Library scrolling fix, and a broader PrimeVue-5 UI/UX consistency pass
across the AI, Status, AI Usage, and Models tabs. More parts land here
before this version ships.

### Security Intelligence

A new deterministic security layer (`blink_downloader/security/`) sits
between the computer-vision stages and the AI providers. It turns the
object detector's per-frame boxes into tracked subjects, structured
security events and a 0-100 risk score, and hands the AI that evidence to
**verify** rather than asking it to work the geometry out from a handful of
stills. It costs no extra model inference on top of
`ai_enhanced_detection_enabled` — it is post-processing of detections that
were already being computed — and produces nothing when that is off.

- **The add-on can now tell which car is yours.** Picking whichever vehicle
  is nearest the drawn zone was never enough: two cars parked side by side
  are both near it, and the nearest-edge test happily picked the
  neighbour's when it was marginally closer to the boundary. That is the
  reported failure where a neighbour getting into their own car was flagged
  as activity at the protected one. Identification now weighs how much of
  the zone a vehicle actually *occupies*, a learned per-camera parking
  position, and a learned colour fingerprint — and, critically, is allowed
  to answer "none of these is the protected vehicle", so a car parked in a
  vacated space is no longer silently promoted. When the protected vehicle
  is judged absent, proximity and contact rules stand down entirely.
- **Freeform zones are now honoured as drawn.** A zone traced with the
  Vehicles tab's lasso was measured by its axis-aligned bounding box
  everywhere it mattered, so a driveway traced as a perspective trapezoid
  effectively reached out over the street beside it: a neighbour's car
  parked there could score a *perfect* zone match and be picked as the
  protected vehicle, and a person standing in a corner deliberately traced
  around still counted as being at the car. Zone occupancy, zone
  membership and the detection pipeline's own vehicle disambiguation now
  all measure against the traced outline itself. Rectangle zones — the
  default, and the overwhelmingly common case — score exactly as before.
- **A passer-by crossing in front of the car is no longer reported as
  touching it.** Pixel-level segmentation and depth estimation answer
  different questions, and this is the case where they disagree: someone
  walking between the camera and the car has a silhouette that genuinely
  abuts the car's, so the segmenter reports a touch, while depth places the
  two metres apart. Segmentation's positive verdict used to win outright —
  turning the single most common thing a driveway camera sees into a
  "possible contact" event. A clear negative from depth now overrules it,
  matching the precedence every other rule in the layer already gave depth,
  and what the module documented all along. The contact observation still
  reaches the AI provider either way, so nothing is hidden from the model —
  what is withheld is the security layer asserting a contact its own
  evidence contradicts.
- **A zone traced too small to be a real selection can no longer be
  "saved" into nothing.** The Vehicles tab enabled Save as soon as a
  freeform trace had three points, but the save itself rejects anything
  under a minimum span — so a stray scribble enabled the button and then
  silently did nothing, leaving someone believing their vehicle was
  protected by a zone that was never stored. Save is now offered only for
  a draft that can actually be saved; Clear still appears for any draft at
  all, so stray marks can be wiped.
- **"Walked past the car" is now distinguishable from "stood right at it".**
  Three changes, all addressing the same 2D-projection blindness: proximity
  is measured foot-point to the vehicle's ground line with vertical
  separation weighted for perspective (so foreground traffic stops reading
  as inches from the vehicle); contact requires the box overlap to be
  substantial relative to the subject's own size, not merely present; and
  the depth-estimation stage's verdict now dominates *including its negative
  verdict* — a subject it places at a clearly different distance from the
  camera has their proximity and zone-entry events suppressed outright.
- **Fifteen structured event types** — zone entry, approach, proximity,
  loitering, retreat, reaching at the vehicle, possible contact, possible
  impact, retreat after contact, object removed/added, animal interaction,
  multiple subjects, camera obstruction — each recorded with its own
  confidence, its timing within the clip, and the raw numbers behind it.
- **A Security tab**: the whole property's events on one timeline, most
  recent first, collapsed to one row per clip (a single visit legitimately
  produces half a dozen events), with camera/severity/period filters and
  the full per-clip evidence on demand. Every row carries the clip's own
  thumbnail, and opening a clip jumps straight to the second its event was
  measured at — as does clicking any timestamp in the evidence panel, so
  reviewing "possible contact at 0:06" is not a manual scrub. Each row also
  shows **what the AI model concluded about the same clip**, and flags the
  rows where code and model reached opposite conclusions: a clip the
  geometry rated highly and the model waved through is the one worth
  looking at yourself.
- The protected-vehicle distance rules are now suppressed entirely when
  identification concludes the car is not in frame — previously the prompt
  could say "it is not here" and "apply these distance rules to it" in the
  same breath.
- **A deterministic risk score** (0-100, four severity bands) whose every
  contribution is listed back to you, so a verdict is auditable rather than
  a number nobody can inspect.
- **Evidence quality scored separately from confidence.** A model can be
  95% sure it saw someone try a car door while the underlying imagery is
  three dark frames of a barely-tracked figure. Weak evidence damps the
  risk score, so confident-sounding events built on almost nothing cannot
  manufacture a critical alert.
- **`ai_risk_alert_threshold`** (default 75): a clip can now be flagged
  suspicious on strong deterministic evidence even when the AI model judged
  it unremarkable. One-directional by design — it can raise a verdict the
  model missed, never lower one it made — matching the asymmetry the
  tier-2 escalation path already enforces. Set to 0 to disable.
- **A safety guard on the face-recognition bypass.** A recognized household
  member no longer auto-clears a clip where the vehicle may have been
  struck: recognition explains who was there, not away a dent. Deliberately
  narrow — ordinary contact with one's own car still bypasses, since that
  is what a resident opening their door produces several times a day.
- **`ai_security_events_enabled`** (default on): the switch for everything
  in this section. It costs no extra model inference on top of
  `ai_enhanced_detection_enabled` — it is post-processing of detections
  already being computed — so there is little reason to turn it off, but a
  clip analyzed with it off falls back to the plain prompt hints and writes
  no security events.
- **`ai_cv_concurrency`** (default 1): a cap on how many heavy
  computer-vision stages may run at once across every clip being analyzed.
  Without it, a startup backlog could have YOLO, Depth Anything, SAM2 and
  facenet all resident and computing simultaneously — several gigabytes of
  working set and a wedged CPU on a Raspberry Pi 5.
- **`ai_temporal_scan_frames`** (default 12): object detection now runs
  over its own evenly-spaced sample of the clip rather than over the frames
  chosen for the AI prompt. Those are picked by motion and deliberately
  unevenly spaced, which makes every duration, speed and trajectory derived
  from them wrong.
- **`ai_pose_estimation_enabled`** (off by default): body-keypoint
  estimation for whoever is nearest the protected vehicle, on the one frame
  the depth and contact stages already examine. Standing two feet from a
  car with your arms down and standing there with an arm through the window
  are the same bounding box; this is the only stage that can tell them
  apart. Produces three narrow facts — an arm extended toward the vehicle,
  an arm raised above shoulder height, a crouched posture — rather than an
  action label, because naming an action from one sparse frame is a claim
  the evidence cannot support.
- **Detection overlays in the clip viewer.** A Boxes toggle draws the
  detector's own boxes over the video, timed to where in the clip each was
  seen. The video itself is never modified, and the per-box data is only
  fetched when the overlay is switched on.
- Alerts now carry the risk score and severity alongside the model's own
  confidence, and say outright when the flag came from detection evidence
  rather than from the model — an alert reporting only half of why it fired
  is an alert you cannot act on.
- One structured log line per analysis, covering frames, detections,
  tracks, which vehicle was identified, which evidence sources were
  unavailable, and the resulting score — without ever logging a recognized
  person's name.

Deliberately **not** included, and why: a Hugging Face vehicle-damage
classifier and a temporal action-recognition model were both evaluated and
left out. Neither has an open checkpoint with evidence of working on
security-camera footage at this resolution, both are large downloads, and
both would need real labelled clips to validate rather than a model card's
claims. The practical substitutes are here instead: pose-derived posture
evidence in place of action recognition, and a model-free before/after
comparison of the vehicle's own image region — contrast-normalized so a
passing cloud or a floodlight is not mistaken for a new dent — in place of
damage classification.

### Added

- The clip modal's AI panel now shows a compact chip summary of detected
  objects (e.g. "🧍 2 🚗 1") when the optional computer-vision pipeline
  (`ai_enhanced_detection_enabled`) found something — one emoji per label,
  invisible when nothing was detected or the pipeline is off, no
  bounding-box overlay. Backed by a new `detected_objects` database table
  (replace-not-accumulate semantics on re-analyze, unlike the
  append-only `analysis_results` history) and a `GET /api/ai/results/{id}`
  field.
- `ai_depth_estimation_model`: the depth-estimation stage's checkpoint
  (Small/Base/Large) is now configurable the same way as the object-
  detection model, instead of hardcoded to Small. Base/Large are more
  accurate but licensed CC-BY-NC-4.0 (non-commercial use only) by their
  publisher, unlike Small's Apache-2.0 — documented in the option itself
  and in all six translation files.
- A clip that fails AI analysis for a transient reason (timeout,
  connection drop, rate limit) is now automatically retried (up to 3
  attempts) instead of being marked permanently failed — a genuine
  misconfiguration (bad API key, unsupported model) still surfaces
  immediately without retrying, since that never resolves on its own.
- The nav sidebar can now be collapsed to icon-only (a new toggle button
  above the theme/help/notification row) — every tab keeps its existing
  icon, and the connection status badge becomes a single green/red/gray
  dot instead of a text tag. The preference persists across reloads and
  defaults to expanded.
- The Sync Module tab now shows a collapsible "Local Storage Clips" panel
  per module with local storage enabled, listing that module's clips
  pulled from local (USB) storage — click one to open it in the same
  clip modal the Library tab uses, without switching tabs. The Library
  tab's own source filter also gained a "Local Storage" option, matching
  a filter the backend already supported but the UI didn't expose.
- The AI tab's Queue Status "Failed" count is now clickable, opening a
  modal that lists why each currently-failed clip didn't analyze — camera,
  when it failed, the error message, and how many times it was retried
  first. The error text was already being recorded (`analysis_queue`'s
  `error_message` column) but had no way to be viewed until now.

### Changed

- **The web UI's first load transfers about a quarter of what it did.** The
  built JavaScript and CSS are now gzipped at build time and served
  precompressed — 2.0 MB down to 511 KB on the wire. Barely noticeable over
  the LAN; a real difference over Nabu Casa, a VPN, or mobile data. Nothing
  about the page changes, and an image built without the compressed files
  still serves the originals.
- **The web UI is reachable without a mouse.** A clip card's body is a real
  button now, so it is in the tab order, opens on Enter or Space and
  announces itself, instead of being a `<div>` that only answered a
  pointer; a tag's remove control is likewise a real button rather than a
  `<span>` with a click handler; and the sidebar's connection indicator is
  an `<output>`, so a screen reader announces a change of connection state
  instead of silently repainting a dot. (Escape already dismissed every
  overlay, via the app-wide shortcut handler; each overlay's own backdrop
  now handles it too rather than relying on that one place.)
- The vehicle-protection depth/contact hints now name the actual detected
  subject ("dog", "cat", "person", ...) instead of always saying "person"
  — sharpens cases like a pet making contact with a protected vehicle.
  The depth-estimation hint also now tells the AI model whether a subject
  appears on the vehicle's near/same side or its far, partly-occluded
  side, and the object-detection distance hint now gives an approximate
  feet estimate (calibrated off the detected vehicle's own pixel width)
  aligned to the same 1 ft / 3 ft thresholds the written protection rules
  already use, instead of two independently-chosen scales.
- `AnthropicAnalyzer` now uses Anthropic's schema-constrained structured
  output (`output_config`) on Claude 4.5+ generation models — the same
  reliability guarantee `OpenAIAnalyzer` already had — and Anthropic
  prompt caching for the static, per-camera portion of the analysis
  prompt, cutting repeat-analysis input-token cost on that portion for
  cameras analyzed often. Both fall back safely (no structured output; a
  single uncached prompt block) for an older/unrecognized model or a
  prompt shape that doesn't match the expected static prefix.

- Default object-detection model switched to YOLO26 (`yolo26n.pt`) — the
  current Ultralytics generation: end-to-end inference (no separate NMS
  step), lighter and more accurate than YOLO11 at every size. Verified
  against ultralytics' own model configs and GitHub-assets allowlist
  (same 80-class COCO output, same `.track()`/`Results` API as YOLO11).
  `yolo11n/s/m/l/x.pt` remain selectable for existing configurations.
- Python floor raised from 3.12 to 3.13 (CI matrix, pyright target, and
  the local `act` script all moved to match) — the add-on's own Docker
  image was already running Python 3.13 at container runtime via its
  Debian trixie base, so this brings the declared floor in line with
  actual runtime behavior rather than changing it.

### AI Analysis Pipeline

- Full line-by-line review of `analyzer.py` (all six providers, the
  Moondream detect/caption/query pipelines, escalation logic, frame
  selection, and response parsing) found no new correctness bugs — the
  escalation-truncation, duplicate-row, and high-recall-asymmetry fixes
  from earlier reviews are all still correctly in place.
- Frame selection for a protected-vehicle camera now biases toward
  frames with motion concentrated inside the configured car zone rather
  than ranking purely by whole-frame motion — a busy background (street
  traffic, for example) can no longer starve the down-selected frame set
  of the frame(s) actually showing activity at the vehicle. Cameras with
  no car zone configured are unaffected.
  Also detects lateral pacing (someone moving back and forth across the
  frame) as its own trajectory hint instead of reporting no clear
  direction, which is what a first/last-centroid-only comparison
  produced whenever the back-and-forth happened to end near where it
  started.
- The frame-selection/motion-analysis work that runs per clip
  (down-selecting frames, the motion-trajectory hint, zone-motion
  scoring) now runs in a thread executor like every other CPU-bound
  stage in the vision pipeline, instead of blocking the event loop
  inline — matters most for clips with many frames on a loaded system.
  The trajectory-hint and zone-motion stages also no longer each
  independently redo the same grayscale-thumbnail decode of the same
  frame set.
- Refreshed the Anthropic and OpenAI model/pricing tables against both
  providers' current pricing pages: added `claude-opus-5`,
  `claude-fable-5-1`, `claude-mythos-5-1`, and OpenAI's new GPT-5.6
  generation (`gpt-5.6-sol`/`gpt-5.6-terra`/`gpt-5.6-luna`, released
  2026-07-09). Corrected a stale code comment that predicted a Claude
  Sonnet 5 price increase Anthropic has since cancelled — the stored
  price was already correct, only the comment was misleading. Default
  models (`claude-haiku-4-5`, `gpt-4o-mini`) deliberately left unchanged —
  still the most cost-effective vision-capable choice for each provider.

### Internal

- The add-on's upgrade path from the previous release is now tested rather
  than assumed: `tests/test_upgrade_from_previous_release.py` checks a
  checked-in snapshot of 5.5.2's own options schema against this release's
  (no option removed, no enum narrowed so that a stored value stops
  validating, every new option defaulted), loads that release's exact
  `options.json`, and builds a database from its shipped SQL before running
  this release's `init()` over it and reading the old rows back. The Home
  Assistant Supervisor CI job additionally writes a setting through the real
  ingress UI, restarts the add-on so Supervisor recreates its container, and
  reads the setting back — the same transition an update puts an existing
  install through — then checks the add-on's log for tracebacks.
- `analyzer.py`'s frame arithmetic — grayscale thumbnails, inter-frame diff
  magnitudes and centroids, the scene-baseline thumbnail, the
  motion-trajectory phrase and the car-zone motion share — moved into a new
  `frame_motion.py`, for the same reason `model_catalog.py` and
  `moondream_finetune.py` were split out earlier in this release: it is
  image math that happens to be used during analysis rather than part of
  deciding what a clip means. A pure move, no behaviour change; it also
  removes a second, byte-identical copy of the point-in-polygon test that
  the security layer already had.

### Dependency Updates

- Updated python-slugify to 9.0.0, ultralytics to 8.4.146, transformers to
  5.17.0, torch/torchvision to 2.14/0.29 (Dockerfile CPU-wheel install),
  and the pinned ruff version to 0.16.6.
- Updated `actions/checkout`, `actions/setup-python`, and
  `actions/setup-node` to v7; `@types/node` to 26.5.1.
- Updated primevue to 5.0.1

### Bug Fixes

- **An upgrade can no longer be stranded by a database it cannot open.**
  The bundled PostgreSQL cluster under `/data` is owned by whatever uid the
  `postgres` user was given when the *previous* version's image was built,
  and that uid is allocated at build time from whatever happened to be
  free. PostgreSQL refuses outright to start on a data directory it does
  not own, and the add-on waits for PostgreSQL forever — so the failure
  would have looked like an add-on that starts and then hangs, with no web
  UI to diagnose it through. Startup now checks and repairs that ownership
  before PostgreSQL is launched.
- **A malformed request is answered, not crashed on.** A URL carrying a
  null byte — in a clip id, a camera name, a search term — reached
  PostgreSQL, which cannot store one, and came back as a bare 500 from
  roughly a dozen endpoints; an `offset` larger than a database bigint did
  the same on every paginated list; and a request body that was valid JSON
  but not an object (a list, a string, a number) crashed eleven handlers on
  their first field access. All three now answer 400, or page to an empty
  result, as they always should have.
- **`min_clip_duration` no longer silently downloads nothing at all.** The
  clip list reports a duration of 0 for every clip on some accounts and
  clip types — which is why a downloaded clip's real length is probed from
  the file afterwards. The pre-download filter trusted the same unreliable
  field, so setting this option above zero on one of those accounts dropped
  every clip, with no error and nothing ever reaching the library. A clip
  whose length Blink does not report is now kept (and logged once), since a
  clip missed is gone for good once Blink expires it.
- **The add-on no longer stalls its own web UI while it does filesystem
  work.** Retention, the storage-quota check and the disk-usage figures
  each walk and stat every file under the download folder, and all of them
  ran inline on the same event loop that serves the web UI, HA ingress and
  Live View — five or more full walks per poll cycle, plus one *per clip*
  being downloaded. On a 5,000-clip library that measured at roughly 700 ms
  of dead UI per cycle before a single clip was fetched. They now run in a
  worker thread, and the empty-directory sweep — the most expensive part,
  which walked and sorted the entire tree — only runs when retention
  actually deleted something, instead of on every cycle regardless. The
  same treatment is applied to compressing clips into a monthly archive,
  extracting one back out for a Drive upload, the startup archive-integrity
  check, and the missing-thumbnail scan.
- **Exporting clips as a ZIP no longer builds the whole archive in memory.**
  Twenty-five clips were compressed into a buffer and then copied again into
  the response, holding two full copies at once on a machine where the
  add-on may have only a few hundred megabytes — and deflating them blocked
  the event loop throughout. It is now built in a worker thread and streamed
  from disk.
- A raised arm no longer escalates an unconfirmed contact to a possible
  impact. With the depth and segmentation stages unavailable, the only
  evidence under it is a 2D overlap that anyone walking in front of a parked
  car produces — and the raised-arm threshold is cleared by an everyday
  gesture such as a phone held to an ear. That combination reached the one
  CRITICAL event type the detector can emit, which forces an alert past the
  AI model's verdict and withholds the face-recognition bypass: walking to
  your own car on the phone could alert you about yourself. It now needs the
  same depth- or segmentation-confirmed contact underneath it that the other
  two routes to that event already required, restoring the guarantee the
  low-powered-device documentation makes.
- Collapsing the sidebar no longer strands you in it. Its five icon buttons
  are wider together than the collapsed sidebar, and the row centred that
  overflow — pushing the button that expands it again off the *left* edge,
  where scrolling cannot reach. Since the collapsed state is remembered per
  browser, one click left the sidebar collapsed for good, short of clearing
  site data. The row now wraps.
- Re-analyzing a clip whose video file has since gone (moved, archived, or
  still being written) no longer erases what the previous, successful
  analysis found. Frame extraction failing still records a result saying
  so, but that run examined nothing — it now leaves the earlier run's
  object detections and security events alone instead of replacing them
  with nothing, which had been dropping the clip out of the Security tab's
  timeline entirely.
- The Security tab no longer replaces the timeline you are reading with a
  loading spinner when something else refreshes it — including the clip
  modal the timeline itself opens, which signals a refresh on delete,
  analyze and feedback. Expanded evidence panels and scroll position
  survive it now.
- Pressing the next/previous shortcut in the clip modal no longer jumps to
  the top of the Library when the open clip isn't in the Library's current
  filtered list — opening a clip from the AI tab's suspicious feed (and now
  from the Security tab) always produced that case.
- A camera rename now carries its security events and its learned
  protected-vehicle signature across with everything else, and marking a
  camera as replaced clears the learned signature alongside the other
  baselines — a replacement unit's field of view makes "where the vehicle
  normally sits" stale in exactly the same way.
- Clearing AI usage stats no longer occasionally leaves the old numbers on
  screen: the AI Usage tab refreshes itself every ten seconds, and a refresh
  already in flight when you cleared could land afterwards and paint the
  pre-clear totals straight back over the cleared ones.
- Someone who is already standing at the protected vehicle in a clip's first
  frame is now reported as being in the protection zone. A clip starts when
  motion is detected, so on a camera pointed at a parking space that is the
  ordinary case rather than the exotic one — and requiring an observed
  step across the boundary meant those clips produced no zone event at all.
  The wording distinguishes the two, so the event still says only what was
  actually seen.
- Lingering at the vehicle is no longer counted twice. It satisfies both the
  "stayed at the protected vehicle" and the "stayed in one place" rules, and
  the risk score added both at full weight, inflating one loiterer into two.
- A clip where the protected vehicle has evidently been driven away no longer
  describes someone as lingering "at" it — it now names the space the vehicle
  normally occupies, matching what the rest of the analysis concluded.
- **A person walking past a parked car no longer reads as touching it on a
  device without the depth and segmentation stages.** A camera cannot see
  depth, so anyone crossing in front of or behind a car overlaps it in the
  image every single frame — and with those stages unavailable that
  projection is the only evidence there is. The contact is still reported,
  still says plainly that nothing confirmed it, and still reaches the AI
  model; what it no longer does is claim the weight of a confirmed one.
  Neither can it produce a possible-impact alert any more: that event forces
  a notification past the model's own verdict and withholds the
  face-recognition bypass, so it now requires a contact that depth or
  segmentation actually backed. With those stages enabled, every one of
  these claims is believed exactly as before — that is precisely what they
  buy you.
- An animal against the protected vehicle now scores above a person merely
  standing near it. A dog with its paws on the bonnet is what the owner
  wants told about; it previously counted for less than proximity did.
- Live View no longer leaks a session against the camera when the local
  relay fails to start. Blink's side of the connection had already been
  opened by then, and leaving it open holds a live view running on the
  camera itself — which on battery-powered hardware costs more than an
  untidy socket — and could stop the next attempt from starting at all.
- Pressing Stop in Live View while a status check happened to be in flight
  could bring the stream back a few seconds later, reconnecting to a session
  the server had already torn down.
- Tearing down a Live View session now always finishes: a failure while
  closing the relay previously stranded the session's background tasks and
  its temporary segment directory.
- Discord alerts now carry the same risk assessment the mobile, email and
  Home Assistant alerts already did — including the note that says a clip
  was flagged on detection evidence rather than by the AI model, which is
  the whole reason some alerts fire at all.
- Paging or changing the period in the AI tab's suspicious feed no longer
  briefly shows rows belonging to the page or period you just left.
- Editing a camera description, or the protected-vehicle description, while
  a background refresh happens to be in flight no longer discards what you
  typed when that refresh lands. Neither tab blanks itself for a background
  refresh any more either.
- Scanning the clip folder for untracked files on start-up no longer holds
  up the event loop for the whole walk, which on a large library made the
  web UI briefly unresponsive at exactly the wrong moment.
- A typo in `filename_format` no longer breaks every download. It raised for
  each clip in turn and failed them all, permanently, with nothing but a log
  line — it now falls back to the default and says so once, naming the valid
  tokens. A path separator or `..` in that setting also no longer places
  clips outside the download folder, where retention, the quota check and
  the library scan would all miss them.
- Starring a clip, or adding and removing tags, now says so when the request
  fails instead of silently doing nothing. A tag that could not be saved is
  taken back off the clip rather than left showing as though it had been.
- Starring a multi-clip selection where one clip fails now reports what did
  and did not work, and still refreshes the grid; previously a single
  failure silently abandoned the whole batch.
- The web UI no longer fails to start at all in a browser that blocks site
  data (Safari's "Block All Cookies", and some embedded webviews). Reading
  the saved theme and sidebar state threw before the page had rendered
  anything.
- The Vehicles tab's zone picker explains itself when the chosen clip has no
  stored thumbnail, instead of presenting a collapsed canvas with nothing to
  draw on. Clip strips there and in Biometrics show a placeholder rather than
  a broken image.
- A slow Home Assistant Supervisor no longer aborts a whole polling cycle.
  Notifications and webhooks caught connection errors but not timeouts, so
  a Supervisor that took more than fifteen seconds to answer raised out of
  the notification call and skipped the rest of that cycle's work.
- The Status tab no longer replaces itself with loading placeholders when a
  background refresh fires from another tab, and a slow refresh can no
  longer repaint older figures over newer ones.
- The Moondream fine-tuning "Train" endpoint now bounds how much pending
  feedback one press consumes. It was the only unclamped limit on the
  server, and the one that costs a frame extraction and a paid API call per
  row — a malformed or very large value could error outright or run away.
- Completed the PrimeVue 5 migration by using the PrimeUI license format
  expected by PrimeVue 5.0.1, binding numeric `ProgressSpinner` props
  correctly, and documenting the `VITE_PRIMEVUE_LICENSE_KEY` development
  environment variable.
- Published-image installs now pull the licensed multi-architecture image
  instead of attempting a Supervisor-local frontend build that cannot receive
  the BuildKit license secret. CI's Supervisor integration test uses the same
  licensed-image path.
- **A clip's Delete prompt now deletes the clip it named.** Arrow-key
  prev/next kept working *through* an open dialog, so pressing Down while
  "Delete this clip permanently?" was up swapped the modal to the next clip
  and answering Yes deleted that one instead. Removing a tag had the same
  shape — it would save the previous clip's tag list onto whichever clip had
  taken its place. Keyboard playback and navigation shortcuts are now inert
  while a dialog is on top of the modal, and both actions are pinned to the
  clip the prompt named.
- The Vehicles tab's learned-vehicle card no longer shows one camera's
  learned parking position under another camera's name. Clicking through
  cameras faster than the backend answered let an earlier response land
  last, and nothing in it says which camera it describes. Clearing a learned
  position is likewise pinned to the camera the confirmation named.

### Web UI

- Fixed a reported mobile issue where the Library tab could only show one
  clip thumbnail at a time, making it hard to scroll through: on phone-width
  screens, the search/filter row now lives in a collapsible panel (collapsed
  by default, remembered per-browser) instead of always being expanded, the
  stats row above it is more compact, and the clip grid shows 2 columns
  instead of 1. A new scroll-to-top control also appears once you've
  scrolled down the grid. Desktop keeps its filters and stats exactly as
  they were — the space-saving changes are mobile-only, chosen automatically
  by screen width, not a setting.
- A broader pass adopting more of PrimeVue 5's component set for
  consistency across the whole app, now that the add-on has been on
  PrimeVue 5 for a full version:
  - The AI tab's per-camera settings list is now a collapsible `Accordion`
    (each camera collapsed by default, with an at-a-glance "Configured"
    badge) instead of an ever-growing flat list — the bigger the camera
    count, the more this helps, especially on mobile.
  - Four different hand-rolled "card" container styles across the AI,
    Status, AI Usage, and Models tabs are now all the same PrimeVue `Card`,
    and the Status/AI Usage tabs' hand-rolled loading spinners over their
    card grids are now shaped `Skeleton` placeholders.
  - Every hand-rolled `<button>` styled to look like a button, plus the
    remaining native `<select>`/`<input>` form fields outside the Library
    tab, are now real PrimeVue `Button`/`Select`/`InputText` components —
    consistent focus/hover/disabled states everywhere, and one shared place
    (the theme) to restyle them from in the future instead of dozens.
  - Three near-identical "nothing here yet" messages (Library, AI tab, AI
    Usage tab) are now one shared empty-state component.
  - The clip grid's source/tag pills and the clip modal's AI
    suspicious/clear badges now use PrimeVue `Tag`, and the clip modal's
    detected-object summary uses `Chip` — both previously unused anywhere
    in the app.
  - Added the page header the Status tab was missing — every other tab
    opens with one, Status was the one exception.
  - Fixed a real, unrelated bug found while doing this conversion: the 2FA
    verification overlay's code field lost its autofocus-on-open behavior
    the moment its `<input>` became a PrimeVue `InputText` (a component ref
    isn't the DOM element) — now fixed and covered by a real
    focus-assertion test, not just a rendering check.
  - Fixed a visual regression from the mobile filters panel itself: its
    "Select"/Refresh buttons and its own collapse toggle sat at slightly
    different heights in the header row, since PrimeVue's Panel header
    isn't a flex container by default and lets unequal-height buttons
    align by text baseline instead of by center. Now forced to
    `align-items: center`, both for this panel and any future one that
    adds custom header buttons the same way.
  - Updated the Playwright e2e suite for every markup change in this pass
    (old `.status-card`/`.card` class selectors, native `<select>`
    interactions, and the AI tab's camera list now living behind a
    collapsed accordion panel) — full suite (166 tests) passing again,
    including Library's video.js-backed clip modal.

## 5.5.2

### Dependency Updates

- Updated eslint-plugin-vue to 10.11.0
- Updated typescript-eslint to 8.70.0
- Updated vite to 8.3.0
- Updated aiosmtplib to 5.1.3
- Updated openai to 3.11.0
- Updated numpy to 2.5.3

### Bug Fixes

- Fixed Live View reliably failing with a browser-level "the media could not
  be loaded, either because the server or network failed or because the
  format is not supported" error, even when the underlying stream itself
  was actually working (confirmed by a real, playable clip — source
  `liveview` — still landing in the library from the same session). Root
  cause: ffmpeg is run with the `omit_endlist` HLS flag so Video.js treats
  a *healthy* session as genuinely live, but that also means the manifest
  it writes never gains a terminal `#EXT-X-ENDLIST` tag on its own —
  including when the relay ends for an entirely mundane reason, since
  Blink's own live-view sessions run for a limited duration regardless of
  anything this add-on controls, and blinkpy's relay just stops delivering
  bytes once Blink's side closes the connection. A browser still watching
  had no way to tell "buffering, more is coming" from "this is over": it
  kept re-requesting a next segment that would never arrive until Video.js
  gave up with that generic error, even though the recording itself had
  completed successfully. `live_view.py`'s `_watch_ffmpeg` now appends the
  end-of-stream marker to the manifest itself once ffmpeg has fully exited
  (whether from a genuine crash or the upstream simply ending), so any
  player still buffering finishes cleanly instead.
- Silenced a confusing blinkpy log line (`blinkpy.blinkpy: network = {...}`,
  logged once per connect/reconnect) that dumps the raw response of Blink's
  own cloud "camera/usage" API at INFO level. Despite the name, these
  per-camera numbers are cumulative footage-seconds counted toward Blink's
  cloud plan, not a clip-count or activity signal — and the endpoint
  silently omits Mini/Doorbell-type cameras entirely. blinkpy itself only
  ever reads `name`/`id` back out of the response; this add-on reads none
  of it. Left at INFO, it made a genuinely busy camera look nearly idle
  (and an idle one look busy) with no way to act on it. Now capped at
  WARNING, matching the existing `blinkpy.helpers.util` suppression right
  above it.

## 5.5.1

### Dependency Updates

- Updated to primeicons 8.0.1

### Bug Fixes

- Fixed a camera that has never had a clip downloaded by this add-on yet
  (freshly added to the account, or one whose very first clip just hasn't
  downloaded yet — a per-camera tracker cursor only looks forward once a
  camera is first seen, so real pre-existing footage already on Blink's
  side does not retroactively populate local clip history) being
  completely invisible on the AI tab's Camera Configurations section, the
  Vehicles tab, and the AI Analysis Configuration modal — with no way to
  turn on automatic analysis, mark it as a protected-vehicle camera, or
  configure anything else for it until its first clip happened to
  download. `/api/ai/camera-configs` built its camera list from only two
  sources (recent clip history, and a previously-saved config entry) — a
  real, currently-live camera with neither had no way to appear, even
  though the sibling `/api/cameras` endpoint (the Library nav sidebar)
  already unions in exactly this case, and this function's own comments
  incorrectly assumed it did the same. Reported as a regression right
  after releasing 5.5.0; confirmed via the account's actual Blink topology
  log that the affected camera was fully real and active — not new, just
  never yet downloaded from.

## 5.5.0

### Added

- Added a new Sync Module tab, between Automations and Status, built
  around blinkpy's real sync-module/camera arm capabilities: a large
  "Arm/Disarm Entire System" hero button (with a confirmation prompt
  before disarming, since that stops every camera from recording on
  motion), one card per sync module with its own arm switch and info
  (firmware version, serial, online/local-storage status), and a card per
  camera with its own arm switch and battery status. The headline status
  (System Armed / Partially Armed / Disarmed, each with its own PrimeIcon
  and color-coded card border) tracks both sync-module and per-camera
  armed state — arming requires every sync module *and* every one of
  their cameras to be armed, so disarming even a single camera drops the
  system to "Partially Armed" until it's re-armed. Every arm/disarm
  action shows immediate loading feedback (a spinner and disabled
  control) and guards against a double-click firing the request twice.
  Fully covered by pytest, Vitest, and Playwright e2e tests, and added to
  the addon-container smoke test.
- Added configuration description for battery_alerts_enabled.
- Added support for French language for configuration.
- Added support for Spanish language for configuration.
- Added support for the Russian language for configuration.
- Added support for the Chinese language for configuration.
- Added the ability to delete an entire archive from the Storage tab, not
  just one clip at a time within it: each archive panel's header now has
  a "Delete archive" button (next to the collapse toggle) that removes
  every clip stored in that ZIP, their Google Drive backups, and the ZIP
  file itself, after confirming through the same shared confirmation
  dialog used elsewhere in the app. A Drive-backup failure for one clip
  doesn't block the rest of the deletion (logged and skipped, matching
  the existing per-clip delete's resilience style).

### Bug Fixes

- Fixed the Vehicles tab (and the AI tab's Camera Configurations) still
  showing a renamed camera's old name (e.g. "Inside" after renaming it to
  "Inside House") when that old name already had clip history from before
  the rename. The 5.4.8 fix for this same bug class only cross-checked the
  *configured-but-never-clipped* entries against the account's live camera
  list; a stale name that already had clips took a separate, unfiltered
  code path and was never checked at all. `/api/ai/camera-configs` now
  applies the same live-camera-list check to every entry regardless of
  clip history.
- Fixed the AI Usage tab crashing (uncaught render error, page stuck
  blank) if the `/api/ai/usage` response was ever missing its `by_model`
  or `daily` arrays. One computed value on the page already defensively
  handled a missing `by_model`, but the per-model and daily-usage tables'
  own empty-state checks (`usage.by_model.length` / `usage.daily.length`)
  did not, so an incomplete response crashed there instead of rendering
  the intended "no data yet" messages. Found while adding coverage for
  this defensive path; both fields are always present in a well-formed
  response, so this could not have affected a healthy install, but the
  page now degrades gracefully instead of crashing if it ever isn't.
- Fixed the Sync Module tab's headline subtitle ("N of N cameras armed")
  staying at its pre-disarm count after disarming a sync module — via the
  hero button, or its own card's switch — without touching any individual
  camera's motion-detection toggle, showing a self-contradictory "3 of 3
  cameras armed" directly beneath a "Disarmed" or "Partially Armed"
  headline. A disarmed sync module stops every one of its cameras from
  recording regardless of their own armed flag (already true of the
  "Disarmed" status logic itself), so the count now only credits a camera
  toward "armed" while its parent sync module is armed too.
- Fixed the Security Feed tab's curated camera selection (the Customize
  panel's "Cameras" picker) permanently keeping a renamed-away camera in
  its saved selection whenever this add-on doesn't directly observe the
  rename — the same root cause as the Vehicles tab fix above — silently
  narrowing the grid below what was actually selected, with nothing to
  self-heal it. `/api/security-feed/settings` now applies the same
  live-camera-list cross-check `/api/ai/camera-configs` and
  `/api/battery/status` already use.
- Fixed the Home Assistant event watcher (the instant-download-on-motion
  feature) reconnecting in a zero-delay loop whenever the HA Supervisor's
  WebSocket closes gracefully rather than the connection just dropping —
  routine on an HA Core restart (config reload, add-on update, automation
  edit), not a rare edge case. Only an actual exception engaged the
  30-second reconnect backoff; a clean server-initiated close returned
  normally and skipped it entirely, hammering the Supervisor with repeated
  full reconnect+auth handshakes until a real failure finally interrupted
  the loop.
- Fixed the Sync Module tab's headline status showing "Disarmed" for a
  sync module whose true arm state is actually unknown, not confirmed
  off. blinkpy's own `arm` property returns `null` (not `false`) right
  after a reconnect or a transient state-parse failure, but the status
  logic treated any falsy value the same way — misleadingly implying the
  home was unprotected. That module now falls into the existing
  "Partially Armed" status (with its warning-triangle icon) instead,
  which correctly signals "needs a look" rather than a false all-clear.
  Found during the 5.5.0 pre-release review; the fully-armed logic
  already handled this correctly, only the fully-disarmed check needed
  the fix.
- Fixed the computer-vision pipeline's YOLO object tracker (the TRACKING
  hint's "same person lingers across most sampled frames" signal) silently
  continuing tracking state from whichever clip — a different camera,
  hours or days earlier — happened to be analyzed most recently on the
  shared, long-lived detector model, instead of starting fresh for each
  new clip. Ultralytics only rebuilds its ByteTrack state when a call
  explicitly passes `persist=False`; every frame was passed `persist=True`
  regardless of clip boundaries, so track IDs (and therefore the
  lingering/passing-through hint) could be corrupted by an unrelated
  clip's leftover state. Now resets on the first frame of every clip.
- Fixed the vehicle-protection depth/contact/object-detection hints
  picking whichever detected vehicle a person or animal happened to be
  standing closest to, on a camera that can see more than one vehicle
  (a driveway that also faces the street, a second household car, a
  neighbor's parked car, ...) — potentially reporting distance/contact
  analysis about the wrong vehicle entirely instead of the actual
  protected one. When a car zone is drawn on the Vehicles tab, these
  hints now prefer whichever detected vehicle is nearest that zone; a
  camera with no zone drawn is unaffected (falls back to the previous
  behavior, correct when only one vehicle is ever in frame).
- Fixed two-tier AI escalation letting a tier-2 "clear" verdict silently
  overturn a tier-1 "suspicious" catch on an asset-protection camera
  (one with a protected vehicle configured). The documented policy for
  these cameras is that either tier flagging something suspicious should
  win — already true when tier 1 said clear and tier 2 caught something
  it missed, but not the other way around: a tier-1 catch was being
  treated exactly like a normal camera's tier-2-is-authoritative rule,
  so a disagreeing tier 2 could erase it. This is exactly the kind of
  missed contact/proximity event against a protected vehicle this
  high-recall mode exists to prevent. Now symmetric: a tier-1 suspicious
  verdict on these cameras survives a disagreeing tier 2, just as a
  tier-2 suspicious verdict already survived a disagreeing tier 1.
- Fixed the Google Drive folder browser (used by both the Storage tab's
  "Change Folder" and the Library's "Upload to Drive" dialog) showing a
  stale folder listing if a slower, superseded request resolved after a
  faster one — e.g. clicking into a folder, then clicking a breadcrumb
  entry to jump back before the first request finished, could leave the
  view showing the deeper folder's contents even though the breadcrumb
  said otherwise. Found during a full frontend audit; now guarded with
  the same request-sequencing pattern already used everywhere else in the
  app that loads a list asynchronously.

### Code Quality

- Addressed a SonarCloud pre-release pass on this release's PR: a Sync
  Module read endpoint marked `async` for aiohttp's routing contract but
  with nothing to actually await (documented rather than silenced
  incorrectly), a test with no assertion, and four tests using a generic
  `.length`-based equality check instead of Vitest's dedicated
  `toHaveLength()` matcher. No user-facing behavior changes.

## 5.4.9

### Bug Fixes

- Fixed the Status tab's battery strip permanently showing a renamed
  camera's old default name (e.g. "Outdoor 4 - JTU8") as an extra tile
  alongside its real cameras, the same bug class fixed for the AI/Vehicles
  camera lists in 5.4.8. Rename migration only fires for a rename this
  add-on directly observes — a camera renamed the moment it was installed
  (before the add-on's first poll under the default name) has no prior
  state to migrate away from, so its last battery reading lingered under
  the old name forever. `/api/battery/status` now cross-checks each
  reading against the account's current camera list and drops it once the
  name no longer exists there — the same treatment already applied to
  removed cameras (no longer reported by Blink at all) and, via the
  existing camera-replaced handler, to a physical unit swapped under an
  unchanged name.
- Fixed the opposite gap on the same endpoint family: a real, current
  camera that hasn't had a clip downloaded yet (just installed, or renamed
  before this add-on's identity-tracking ever saw it under any name) was
  completely absent from the Library nav sidebar, its camera filter, the
  Storage tab's archived-clips filter, the Biometrics enrollment picker,
  and the Status tab's own Cameras card — all five read from `/api/cameras`,
  which was purely clip-history-based with no fallback. It now also
  includes every camera the account currently reports, with zero stats
  until its first clip downloads, matching the AI/Vehicles tabs' existing
  behavior. A camera with real historical clips under an old, no-longer-live
  name (e.g. after an unobserved rename) is unaffected and stays visible —
  that history is still real, reachable footage.
- Extracted the duplicated `LOWER(camera) = LOWER(?)`/`timestamp >= ?`/
  `timestamp <= ?` WHERE-clause fragments shared by `get_clips`,
  `get_archive_groups`, and `get_archive_clips` into module-level
  constants (SonarCloud maintainability).

## 5.4.8

### Bug Fixes

- Fixed the AI tab's Camera Configurations, the AI Analysis Configuration
  modal, and the Vehicles tab permanently showing a renamed camera's old
  default name (e.g. "Outdoor 4 - JTU8") alongside its real cameras. Rename
  migration can only ever fire for a rename this add-on directly observes
  going forward — a camera renamed before upgrading to this version, or
  before the add-on had ever seen it under the old name, has nothing to
  migrate that entry away from, so it lingered forever with no way to reach
  or remove it from the UI. The camera-configs list now cross-checks each
  saved-but-not-recently-clipped entry against the account's current camera
  list and drops it once the name no longer exists there.
- Fixed Blink camera renames leaving stale names in the library navigation,
  battery status, AI and biometrics camera lists, Storage filters, and other
  camera pickers. Renames — including one that only changes letter casing —
  are now matched by the camera's stable Blink ID, migrate persisted
  camera-keyed state and settings, preserve archived clips, and refresh the
  affected UI surfaces without requiring an add-on restart. Replacing a
  physical camera while keeping its display name resets its battery history
  and AI behavior baselines (activity-hour, clip-duration, and scene
  baselines) so the replacement cannot inherit the previous camera's state.
  Camera-name aliases are persisted so camera filters and AI fallback
  settings continue working after an add-on restart, and Live View no
  longer briefly clears its camera picker while actively streaming through
  a rename.

## 5.4.7

### Added

- Added AI Analysis Configuration in the AI tab. Automatic AI analysis can
  now be enabled or disabled per camera to reduce token usage, while manual
  Analyze Now remains available for every clip.

### Performance

- Kept the Docker build's release metadata arguments out of the dependency
  installation layers. Code-only releases can now reuse the large Debian,
  Python, and computer-vision layers instead of forcing Home Assistant to
  download them again during every update.

### Dependency Updates

- Updated e2e playwright to 1.63.0
- Updated vue-tsc to 3.3.11
- Updated typescript-eslint to 8.69.0
- Updated globals to 17.12.0
- Updated eslint to 10.10.0
- Updated vitest and @vitest/coverage-v8 to 5.0.0
- Updated @types/node to 26.4.1
- Updated @playwright/test to 1.63.0
- Updated openai to 3.8.0
- Updated anthropic to 1.4.0
- Updated ultralytics to 8.4.140
- Updated opencv-python-headless to 5.0.0.93
- Updated transformers to 5.16.1
- Updated facenet-pytorch to 2.6.0
- Updated trivy to 0.74.0
- Kept the shared Pillow/Torch runtime versions intact when installing
  Moondream, whose published Pillow constraint is older than the versions
  required by the add-on.
- Added version number to the about modal.
- Added tests for authentication and mocked authentication for them.
- Added copilot-instructions for copilot coding agent.
- Added script for running act (github actions locally).
- Updated ci.yaml to work with act.

## 5.4.6

### Bug Fixes

- Fixed Live View HLS playback intermittently failing after the first frame.
  ffmpeg now publishes complete playlists and segments atomically, explicitly
  handles Blink's MPEG-TS relay, and keeps a small segment grace window for
  delayed browser requests. The player loads each session source once, ignores
  stale callbacks during camera switches, and surfaces the browser's playback
  error details when decoding fails.
- Sync-module and camera topology is now reconciled periodically while the
  add-on is running. Replacing a sync module or adding cameras no longer leaves
  stale device objects in Live View, Security Feed, battery monitoring, or
  Sync Module local-storage downloads; newly onboarded Blink Outdoor 4 cameras
  and Sync Module XR+ networks are discovered without requiring a restart.
  Cameras and modules that blinkpy reports as offline remain available for
  monitoring and are not mistaken for removed hardware.
- Added the missing Home Assistant configuration description for the optional
  `hf_token` field.
- Added pagination for clips inside expanded Storage archives. Pages contain
  50 clips by default, reuse the existing camera/from/to filters, preserve
  camera grouping for multi-camera archives, and use a fixed-height,
  light/dark-theme-aware layout to prevent the Storage page from jumping.
- Fixed Archived Clips date filtering so a left-only date selects that full
  calendar day, while two dates select the full inclusive range across all
  matching monthly archives.

## 5.4.5

### Added

- Added an optional **Hugging Face Token (HF_TOKEN)** field to the Home
  Assistant configuration. When supplied, it is used for authenticated
  computer-vision model downloads and higher Hugging Face Hub rate limits.
  Invalid, expired, or unauthorized tokens now produce a clear error and
  disable only the affected optional model stage.

### Bug Fixes

- Fixed SAM2 contact segmentation loading the video checkpoint with the
  image-only `Sam2Model` class. The `facebook/sam2.1-hiera-tiny` checkpoint
  now uses Transformers' `Sam2VideoModel` and `Sam2VideoProcessor` inference
  session API, eliminating the architecture mismatch warning and preserving
  bounding-box contact analysis. Mask post-processing now targets the original
  frame dimensions rather than relying on inference-session dimensions.

## 5.4.4

### Dependency Updates

- Updated openai to 3.6.0
- Updated anthropic to 1.2.0
- Updated vue to 3.5.42
- Updated @vue/test-utils to 2.5.0
- Updated vite to 8.2.2
- Updated @vitest/coverage-v8 to 4.1.11
- Updated vitest to 4.1.11

### Bug Fixes

- Fixed bug with live view

## 5.4.3

### Dependency Updates

- Updated openai to 2.54.0
- Updated anthropic to 0.122.0
- Updated numpy to 2.5.2
- Updated pinia to 4.0.3
- Updated video.js to 8.24.0
- Updated globals to 17.11.0

## 5.4.2

### Bug fixes

- **Saving Google Drive settings could silently fail.** `GDriveClient.set_settings()`
  caught the write error itself and only logged it, so
  `PUT /api/storage/gdrive/settings` always responded `{"saved": true}` even
  when persisting to disk failed — the same bug class already fixed for
  other settings endpoints in 5.3.3, just missed here. The failure now
  propagates and the endpoint returns a real error instead.

### Housekeeping

- Substantially extended the `frontend/e2e/` Playwright suite: new coverage
  for Biometrics, Live View, and the Vehicles zone picker's real
  rectangle/freeform drawing (none previously reachable at all), plus much
  deeper coverage of the Library tab (bulk star/delete/analyze/ZIP export,
  sort/date filters, the notified/recognized filters, Refresh), the clip
  modal's AI panel (re-analyze, full response, feedback, face-match
  reporting, the L loop shortcut), AI Usage's populated stats and Clear
  Stats, the AI tab's Fetch Models, Google Drive's settings-save round trip,
  the Status tab's post-analysis stats, and a new dedicated file for
  AppSidebar (theme toggle, keyboard-shortcuts overlay, About dialog, Sync).
  45 tests → 76; statement coverage 52%→68%, branch coverage 41%→57%.


### Bug fixes

- **Clips could land in the wrong day's Google Drive backup folder.** A
  clip's on-disk filename and date folder were dated using raw UTC, while
  the Drive backup folder structure already converted to local time — so a
  clip from, say, 9:30pm local could file under "today" on disk but
  "tomorrow" in its Drive folder. Both now agree.
- **Most clips never made it to a ZIP archive (or Google Drive) at all.**
  Retention and archiving are two independent, uncoordinated age cutoffs
  that both apply to the same clips — retention ran first every poll cycle
  and unconditionally deleted a clip's file *and* its database row once it
  crossed `retention_days`, with no regard for whether archiving had gotten
  to it yet. Combined with this add-on's own shipped defaults
  (`retention_days=30` < `archive_after_days=60`), archiving effectively
  never ran on anything. Fixed by running the archiver before retention
  each cycle, and lowering the default `archive_after_days` to 21 so a
  fresh install isn't misconfigured out of the box. A startup log warning
  now flags this misconfiguration if you've customized either value such
  that it recurs.
- **Live View could show "The media could not be loaded…" even though
  playback started fine a moment later.** Video.js's HLS tech isn't
  necessarily mounted the instant the player is created — sourcing it
  before `player.ready()` fires could produce a spurious, immediately-
  superseded error on the first camera you selected after opening the tab.
- **Navigating away from Live View and back could leave the previous
  camera stuck showing as selected**, with its session still technically
  alive server-side. The stop request fired on navigating away is
  fire-and-forget (Vue can't block navigation on it) and could lose a race
  against a fast return trip's own status check; that check now waits for
  a still-in-flight stop from the previous visit before trusting what it
  sees.
- **Clips recorded from a Live View session are no longer auto-queued for
  AI analysis.** You're already watching live when one of these is
  recorded, so an automatic analysis just spent tokens summarizing
  something already seen firsthand — "Analyze Now" on the clip modal still
  works for these on request.

### Housekeeping

- The Security Feed tab now explains, right on the page, that tiles only
  update when Blink itself records new motion on that camera — it's not a
  continuous live feed, and "Refresh every" only controls how often the
  page re-checks for a newer cached snapshot, not how often a new one is
  taken. Came up as a "the image looks stuck" report that turned out to be
  expected behavior once the mechanism was clear.
- Gave the Status tab's battery query a properly-ordered index, so
  `get_latest_battery_state()` (run on every Status tab load) can be
  satisfied with a plain index scan.
- Extended the `frontend/e2e/` Playwright suite: the previously-out-of-
  scope Security Feed tab is now covered (unlocked the same way the AI tab
  already was — a real dependency pointed at something that fails fast,
  not a mock), plus deeper coverage of the clip modal (theater mode,
  auto-play/loop, prev/next navigation, the video-unavailable fallback,
  and a real Analyze Now round trip) and the AI tab's Test Analysis button.
  34 tests → 45; statement coverage 48%→52%.

## 5.4.0

### Added

- **Per-camera battery monitoring and low-battery alerts.** The Status tab
  now shows a battery strip at the very top of the page — Normal/Low,
  color-coded, plus voltage when a camera reports it (never a fabricated
  percentage, since Blink itself only ever reports a coarse ok/low state).
  Click a camera to see its history: every state change with a timestamp,
  and how long it stayed low between each low/recovery pair. A new
  `battery_alerts_enabled` option (off by default) sends an alert the
  moment a camera's battery goes low, through the same mobile push/email/
  Discord/HA-persistent channels already configured for AI alerts — no
  separate setup needed.
- **More control over archiving on the Storage tab.** A "Run Archiving
  Now" button sweeps everything currently eligible for archiving
  immediately, instead of waiting for the next poll cycle. A failed Google
  Drive upload now shows up in a **Failed Uploads** list with its error
  message and a **Retry** button (plus **Retry All Failed**) — see the Bug
  fixes entry below for why this matters.

### Bug fixes

- **A Google Drive upload that failed once could never be retried again**
  — not automatically, and not even by clicking "Back Up Existing Clips
  Now" again, which would silently no-op on it while still reporting
  success. Fixed at the source: re-queuing a previously-failed clip now
  correctly resets it to pending instead of being silently ignored, and
  "Back Up Existing Clips Now" reports how many clips it actually queued.
  (Separately: a month's archive filling in gradually over several weeks
  rather than all at once is expected behavior for age-based retention,
  not a bug — see DOCS.md's ZIP Archiving section for why, and use the new
  "Run Archiving Now" button above if you want the current backlog swept
  immediately.)

### Housekeeping

- Extended the `frontend/e2e/` Playwright suite with real backend+DB
  coverage for the new battery strip/history modal and "Run Archiving Now".

## 5.3.3

### Bug fixes

- **Several web UI settings could silently fail to save while still
  showing a "saved" confirmation** — protected-vehicle description and
  per-camera settings (Vehicles tab), per-camera AI descriptions/prompts
  and vehicle-zone edits (AI/Vehicles tabs), Security Feed's Customize
  panel, and activating a Moondream fine-tuned checkpoint. Each of these
  writes a small settings file to the add-on's persistent storage; if that
  write ever failed (e.g. a full or read-only disk), the failure was only
  logged, never reported back — the change looked saved but was actually
  discarded, only to unexpectedly reappear at its old value after a
  restart. These now correctly report a failure so you know to retry,
  while still applying the change immediately for the running session
  where that was already happening safely.

### Housekeeping

- Added a Playwright interaction-test suite (`frontend/e2e/`) covering
  Library, Vehicles, Status, AI, AI Usage, Automations, Models, and
  Storage against a real (seeded) backend — distinct from the existing
  `e2e/` smoke tests, which only check that the packaged container boots.
  New `frontend-e2e` CI job. This is what surfaced the settings-save bug
  above. Includes its own code coverage report (uploaded to Codecov under
  a dedicated `e2e` flag, kept out of the combined backend/frontend score).
- Pinned `js-beautify` (a transitive `@vue/test-utils` dev dependency) to
  `^2.0.3` via an `overrides` entry — the version `@vue/test-utils`
  otherwise pulls in depends on a `glob` release flagged deprecated by its
  maintainer.

## 5.3.2

### Bug fixes

- **Live View: the first attempt to watch a camera could fail with "The
  media could not be loaded…"**, recovering only after refreshing the
  page and reopening the tab. The backend was reporting a session "live"
  the instant ffmpeg created the HLS playlist file, before it had written
  a single segment into it — the player was sourced against that empty
  manifest and failed with no retry. Now waits for an actual segment
  before reporting live, and the player self-heals on the next status
  poll if it ever hits a similar transient race.
- **Live View: the player could appear to show two things at once** — an
  empty video box (or, when switching cameras, the *previous* camera's
  still-playing stream) sitting next to the "Starting live view…"
  spinner. The video now stays hidden for the whole duration a camera is
  starting, not just before a session technically exists.
- **Live View: navigating away without pressing Stop could leave a
  session running well past when you actually left**, occasionally
  producing a saved clip much longer than the real viewing time. An
  in-flight start request that outlived the component (a tab switch, a
  fast second camera pick, or Stop itself) could still spin up its own
  status-poll/heartbeat timers afterward, with nothing left to ever stop
  them. Starting, switching, and stopping a session are now all tracked
  so only the most recent request can ever take effect, and an abandoned
  one cleans up the session it just created instead of leaking it.

### Housekeeping

- Continued the SonarCloud cleanup from 5.3.1: closed out the remaining
  security finding, all reliability findings, and the bulk of the
  maintainability backlog (redundant exception handling, duplicated
  string literals, test structure, an accessibility gap, and more), with
  `# NOSONAR` reserved for the findings that are false positives or not
  applicable to this add-on. A handful of cognitive-complexity and
  too-many-parameters findings were reviewed and deliberately left as-is
  where the complexity is intrinsic to what the code is doing (startup
  sequencing, provider-specific error handling, OAuth polling) rather
  than something a refactor could safely remove.
- CI's SonarCloud scan now installs frontend dependencies first, fixing
  an analysis warning about an unresolvable `tsconfig.json` reference.
- Added a SonarCloud quality-gate badge to the repo README.

## 5.3.1

### Bug fixes

- **Live View: sessions could crash within seconds with "ffmpeg exited
  unexpectedly (code 0)"**, even against a perfectly healthy camera. The
  underlying cause was in blinkpy's frame-reading loop, which could
  misread an ordinary mid-stream buffering gap as a fatal end of the
  stream — worked around locally without touching Blink's protocol
  handling itself. Also fixed the player visibly changing size the moment
  a camera is selected.
- **Archiving: a month's archive could keep showing far fewer clips than
  it should, growing only slowly**, even after the ZIP-corruption fix in
  5.3.0 — rows archived before that fix could point at a ZIP that still
  existed on disk but no longer actually contained that specific clip.
  The startup cleanup pass now verifies each clip's exact entry is really
  present in its archive, not just that some file exists at that path.
- **Security Feed: images never actually refreshed**, regardless of the
  configured refresh interval — nothing in the add-on was ever telling
  Blink to check for updated camera images after the initial connection.
  Camera state (including Security Feed snapshots) now refreshes every
  poll cycle, and faster right after motion is detected.
- **Security Feed: the Save button in Customize** now sits at the right
  edge of the panel instead of bunched up against the last field.
- **Library tab: added a manual refresh button** next to Select, for
  reloading the list without the browser's own page refresh.
- **Biometrics: reporting a wrong face match** ("Wrong match") is now
  available on every clip, not only ones an approved-household-member
  bypass had just fired on.

### Security

- Addressed a SonarCloud static-analysis pass: hardened log messages
  against malformed configuration values, and reviewed/confirmed the
  bundled database and one file-path helper as already safe against the
  two other flagged issue classes.

## 5.3.0

### Added

- **A new Security Feed tab** showing a customizable grid of near-live
  snapshot tiles, one per camera, that refresh on their own on a timer you
  control. Pick which cameras appear, how many tiles per row (1-3 — past
  that a tile shrinks too small to make out what it's actually showing),
  and how often tiles refresh (5-300 seconds) from a collapsible Customize
  panel; the grid expands to use however much width is available. Tiles
  show whatever image the add-on's own poll cycle already has cached, so
  this adds no extra load on Blink's API beyond what the add-on already
  does.

### Bug fixes

- **Live View: clicking a camera could spin forever with no error shown**,
  most often on a fast failure (e.g. Blink's cloud rejecting the live-view
  session almost immediately). The session's error was being torn down
  before the frontend's status poll ever had a chance to see it — fixed by
  giving an errored session one full sweep interval of grace before it
  disappears.
- **Archiving: a month's archive could silently end up with far fewer
  clips than it should** if its ZIP was ever left corrupted (e.g. by an
  ungraceful container stop) — Python's zipfile module doesn't reliably
  raise an error on a corrupted-but-existing archive, so every later
  archiving run was silently overwriting it and permanently losing
  whatever was already inside. Corrupted archives are now detected and
  quarantined before every write instead.
- **Google Drive: archived clips were uploading under a meaningless random
  filename** (e.g. `tmpXXXXXX.mp4`) instead of the clip's real name.
- **Library tab: fixed scrolling on the Home Assistant companion app** —
  the stats/filters area could take up more than half a phone-sized
  screen and block scrolling to the clips below it entirely on stricter
  mobile WebViews. Trimmed the header/filters area and fixed the
  underlying scroll-container sizing bug so clips are reachable again.

## 5.2.0

### Added

- **A new Live View tab** for watching a live stream from any Blink camera
  directly in the web UI, one camera at a time. Uses blinkpy's live-view
  session API — Blink's own proprietary streaming protocol, not RTSP —
  bridged through ffmpeg (already bundled in the image) into a short
  rolling HLS stream served through the existing web UI: no new ports, no
  second Blink login, and it reuses the add-on's single already-
  authenticated Blink session. Picking a different camera stops whichever
  one was active first (only one camera streams at a time across the whole
  install); a second browser tab watching the same camera joins the
  existing stream instead of starting a new one. A session stops
  automatically after a period of inactivity, always after a 30-minute
  safety cap, and immediately when you navigate away from the tab — a
  **Stop** button is also available to end it manually at any time.
- **Storage tab: archived clips are now grouped by ZIP** instead of listed
  one row per clip, with real numbered pagination over that much smaller
  archive list, a camera filter, and since/until date-range filters.
  Expanding an archive lazily loads its clips, grouped by camera to match
  how the ZIP itself (and Google Drive backups, see below) are organized.
- **Google Drive backups now mirror a date/camera folder structure**
  (`<date>/<camera>/<file>`) instead of dropping every clip flat into one
  folder, so a backed-up library is actually navigable from Drive itself.
- **An in-app walkthrough for connecting Google Drive** — click the ⓘ next
  to "Google Drive Setup" on the Storage tab for the full Google Cloud
  Console setup steps without leaving the page or digging through the docs.

### Bug fixes

- **Google Drive uploads failing with "Archive ... is missing"** — a clip
  whose source file was already gone by archive time could be marked
  archived against a ZIP that was never actually created, so every later
  upload attempt failed looking for a file that never existed. Fixed going
  forward, plus a one-time startup cleanup that removes clip rows already
  left in this bad state by the old code.
- **Library tab: used storage now shows in GB (2 decimals) past 1GB**
  instead of an unbroken multi-thousand MB number.
- **Biometrics tab: fixed Save/Cancel text clipping** when renaming an
  enrolled person on a narrower card.
- **Recognized-but-not-bypass-approved people are now named in AI
  summaries again** — personalizing a clip's summary text ("Brian walked
  up the driveway" instead of "A person...") had accidentally become tied
  to the same strict, approved-only condition as the suspicious-flag
  bypass, so turning off a household member's "Approved for bypass" toggle
  silently stopped them from being named at all. The two are decoupled
  now: naming is cosmetic and works for anyone recognized, approved or
  not; the suspicious-flag bypass itself is unchanged and still
  approved-only.

## 5.1.1

- **Fixed scopes for Google Drive** - Google Drive was using a scope that was
  not applicable for TVs and Limited Devices (`drive.readonly`) so it was
  removed and the one remaining is applicable (`drive.file`)
- **Updated frontend dependencies** - Updated the following frontend
  dependencies:
  Update brace-expansion and nanoid to fix vulnerabilities
  Update vue-tsc to 3.3.9
  Update vite to 8.2.1
  Update typescript-eslint to 8.66.0
  Update jsdom to 30.0.1
  Update globals to 17.9.0
  Update eslint to 10.8.1
  Update @types/node to 26.2.0
  Update vue to 3.5.41
- **Fixed vitest.config.ts issue** - Fixed an issue with future config
  changes to vitest to remain future-proof.
- **Updated backend dependencies** - Updated the following backend
  dependencies:
  Update aiohttp to 3.14.3
  Update anthropic to 0.121.0
  Update openai to 2.53.0

## 5.1.0

### Added

- **A new Storage tab**, with two parts: an **Archived Clips** list (view and
  delete clips already compressed into monthly ZIP files by `archive_enabled`
  — previously invisible to the web UI entirely once archived), and a
  **Google Drive Backup** card that connects a Google account and uploads
  clips there as an extra copy. Connecting uses Google's OAuth device flow
  (a short code entered at `google.com/device`) since this add-on runs
  behind Home Assistant ingress with no fixed redirect URL for a standard
  sign-in button. A folder browser (navigate, create, or pick an existing
  Drive folder) is deliberately folders-only — it never lists or touches
  files of any other kind. Backup policy is configurable between "archived
  clips only" (default) and "all clips"; a **Back Up Existing Clips Now**
  button covers the pre-existing library once connected. Deleting a clip
  also moves its Drive copy to trash (recoverable there for ~30 days, not a
  permanent delete). Client ID/secret, backup policy, connection, and folder
  choice are all managed directly from the Storage tab — the only step
  outside the app is a one-time OAuth client registration in Google Cloud
  Console (documented in DOCS.md), since Google requires every application
  to have one and a shared one isn't practical for an independently
  distributed add-on.
- **A matching "Upload to Drive" bulk action on the Library tab**, alongside
  the existing Star/Delete/ZIP/Analyze actions — select any clips and send
  them to a chosen Drive folder without waiting for the automatic backup
  policy.

### Bug fixes

- **Per-architecture image tags on ghcr (`:vX.Y.Z-amd64`/`-aarch64`) now
  show a description too.** 5.0.8 fixed the multi-arch `:vX.Y.Z`/`:latest`
  pages via manifest-index annotations, but the per-arch tag pages still
  said "No description provided": `docker/build-push-action`'s default
  provenance attestation wraps even a single-arch push in an OCI index,
  hiding the Dockerfile's description label. Nothing consumes those
  attestations, so the release workflow now disables provenance and the
  label shows through.

## 5.0.8

### Container security & packaging

- **Removed the unused `tempio` binary from the image.** The Home Assistant
  base image ships `/usr/bin/tempio` (HA's config-templating helper), which
  this add-on never uses. Its statically-linked Go runtime carried every
  fixable HIGH/CRITICAL finding a Trivy scan reported against the container
  (27 per architecture, including one CRITICAL in the Go standard library) —
  deleting the binary removes that attack surface outright rather than
  waiting on upstream base-image rebuilds.
- **The GitHub Container Registry package page now shows a description.**
  The Dockerfile always set `org.opencontainers.image.description`, but
  ghcr reads a *multi-arch* image's description from the manifest index's
  annotations, not from the per-arch image labels — so the package page
  showed "No description provided". The release workflow now stamps the
  description (and `image.source`) onto the `:X.Y.Z` and `:latest`
  manifest indexes via `docker buildx imagetools create --annotation`,
  and the Dockerfile label was updated to matching wording.
- **CI now scans the built container image with Trivy** (pinned to
  v0.72.0, the current release, rather than the older version bundled
  with the GitHub action) on both architectures (each on its native
  runner, right after the image build).
  The gate is deliberately scoped to vulnerabilities a rebuild can actually
  fix: HIGH/CRITICAL severity with a fix available (`ignore-unfixed`) —
  Debian stable's long tail of not-yet-patched CVEs is reported by every
  scanner against every Debian-based image and is not actionable from this
  repository. As of this release both images scan clean under that gate;
  the Python dependency tree scans clean at every severity.


## 5.0.7

### Bug fixes

- **The AI tab's Suspicious Activity Feed pagination bar stayed
  permanently light-themed** (a white bar with a pale lavender "current
  page" circle) regardless of the active dark/light theme. Same root cause
  as the Card/Select/Dialog/etc. fixes already in `theme.ts`: PrimeVue's
  Aura preset defines Paginator's `root`/`navButton` colors as a single
  un-split token object, so they never re-evaluate under `.dark` — fixed
  by giving Paginator the same explicit `colorScheme.light`/`dark`
  override already used for those other components. Tracking this down
  also surfaced a related, previously-invisible bug: the Status page's
  disk-usage value text never turned red past 90% usage the way its
  progress bar already did, because that computed state returns `'danger'`
  while `base.css` only had a color rule for `.val.err` — both now share
  the same rule.

### Dependencies

- **Upgraded `blinkpy` to `>=0.25.9`.** A dependency-only release — no
  functional code changes from 0.25.8, just a relaxed `aiofiles`
  requirement (`>=25.1.0` down to `>=23.1.0`). This add-on already
  requires `aiofiles>=25.1.0` itself, so the change has no practical
  effect here; bumped to stay current.
- **Updated other Python dependencies:** `aiohttp` to 3.14.2, `anthropic`
  to 0.117.1, `openai` to 2.46.0, `PyYAML` (test extra) to 6.0.3.
- **Updated frontend dependencies.** Runtime: `pinia` to 4.0.2,
  `@primeuix/themes` to 3.0.0, `primeicons` to 8.0.0, `@fontsource/inter`
  to 5.3.0. Build/lint/test tooling only, no runtime impact (never
  shipped in the built frontend or Docker image): `typescript` to 6.0.3,
  `vue-tsc` to 3.3.7, `vite` to 8.1.5, `@vitejs/plugin-vue` to 6.0.8,
  `eslint` to 10.7.0, `eslint-plugin-vue` to 10.10.0, `typescript-eslint`
  to 8.65.0, `prettier` to 3.9.6, `@types/node` to 26.1.1, and `playwright`
  (`e2e/`) to 1.61.1.
- **`primevue` was briefly updated to `5.0.0`, then reverted back to
  `4.5.5`.** PrimeVue 5.0.0 moved off MIT to a source-available license
  requiring a registered key even for the free community tier — an
  unconfigured key makes `@primevue/core`'s own setup code inject a
  fixed-position "Invalid PrimeUI License" banner into the live app on
  every page load (rendered in a closed shadow root specifically to
  resist being hidden via CSS). Incompatible with distributing this add-on
  to arbitrary Home Assistant installs, so staying on the last MIT-licensed
  `4.5.5` release for now. (`@primeuix/themes` 3.0.0 above is unaffected —
  confirmed compatible with `primevue@4.5.5`.)
- **Updated `vue` to 3.5.40** (a single patch release on Vue core itself).
  `typescript` (6.0.3 → 7.0.2 available) and `primevue` (see above) are
  intentionally staying put.
- **Raised the vision extra's `opencv-python-headless` cap from `<5` to
  `<6`**, allowing the current 5.0.0 release line. Verified by hand in
  isolated venvs (not just "installs without error") that both cv2 call
  sites this add-on actually uses — `FramePreprocessor.enhance`'s
  imdecode/cvtColor/CLAHE/fastNlMeansDenoisingColored/imencode chain, and
  `ContactDetector`'s `cv2.dilate` — produce identical shapes/dtypes and
  identical behaviorally-significant output versus the previous 4.10.0
  floor; no known CVEs in either line. `ultralytics` (cap already `<9`,
  covers the current 8.4.104) and `transformers` (cap already `<6`, covers
  the current 5.14.1, and already hand-verified against this add-on's
  depth-estimation model — see the Dockerfile comment above it) needed no
  changes; their existing ranges already track the latest releases.
- **Bumped the frontend-builder Docker stage from `node:22-bookworm-slim`
  to `node:24-bookworm-slim`.** Node itself never ships in the final
  image (only the static Vite build output does), and `ci.yaml`'s
  lint/test/smoke-test jobs already run everything else — eslint,
  vue-tsc, vitest, the e2e Playwright suite — under Node 24; only the
  actual `npm run build` step (this Docker stage) had never run under it.
  Verified by hand with `docker build --target frontend-builder`: builds
  cleanly, same asset output shape/sizes as Node 22.

## 5.0.6

### Bug fixes

- **Enrolling a face from a photo/frame with no clear face logged a
  spurious network error to the browser console** (`POST .../api/ai/faces
  400 (Bad Request)`), even though the UI already reported the failure via
  a toast. "No face detected" and "multiple faces detected" are expected,
  recoverable outcomes of a normal enrollment attempt, not malformed
  requests — the enroll endpoint now answers those with HTTP 200 and an
  `error` field instead of a 400, which browsers don't log as a network
  error.

### Dependencies

- **Upgraded `blinkpy` to `>=0.25.8`** and removed the runtime monkey
  patches added in 5.0.5 (`blinkpy_compat.py`). blinkpy 0.25.8 now natively
  does everything those patches did: `Auth.__init__` validates
  `hardware_id` as a UUID and regenerates it otherwise, `request_login()`
  sends `auth.hardware_id` (not the never-populated `device_id` field) and
  normalizes a `None` 2FA code to `""`, and `oauth_refresh_token()` logs a
  failed refresh instead of failing silently — see
  [blinkpy#1268](https://github.com/fronzbot/blinkpy/pull/1268) and
  [blinkpy#1269](https://github.com/fronzbot/blinkpy/pull/1269), both now
  merged and released.

## 5.0.5

### Bug fixes

- **The add-on stopped being able to reach Blink roughly 90 minutes into a
  run**, surfacing as an inability to log in even though credentials were
  correct. Root cause was upstream: blinkpy's mid-session token refresh
  (triggered automatically once the short-lived access token is close to
  expiring) sent a `hardware_id` header built from a login field that's
  never populated (`device_id`) instead of the add-on's actual per-install
  hardware ID, so it always sent the literal string `"Blinkpy"`. Blink's
  OAuth endpoint now rejects any non-UUID `hardware_id` with HTTP 406, so
  every refresh after the first one failed the same way until the add-on
  was restarted. Patched at runtime (the same way an existing 2FA-detection
  bug already is, in `blinkpy_compat.py`) ahead of the upstream fix
  landing — see [blinkpy#1268](https://github.com/fronzbot/blinkpy/pull/1268)
  and [blinkpy#1269](https://github.com/fronzbot/blinkpy/pull/1269). Also
  fixes a related crash when a stale, explicitly-`None` 2FA code survives
  into a refresh call, hardens hardware ID validation against non-UUID
  cached values, and adds logging for previously-silent token refresh
  failures.
- **The poll loop never recovered from a broken Blink session on its own.**
  Once a mid-session token refresh failed (the bug above, or any other
  auth-fatal blinkpy error), every future poll kept hitting the exact same
  failure forever — the add-on only reconnects once, at startup, so nothing
  short of a manual restart could recover. In one observed case this ran for
  11.5 hours straight before it was noticed. `download_new_clips()` and
  `download_local_storage_clips()` now let session-fatal errors
  (`TokenRefreshFailed`, `LoginError`, `UnauthorizedError`) propagate
  instead of silently swallowing them, and the poll loop reconnects
  (reusing the same bounded/interruptible retry logic already used at
  startup) when it sees one, rather than logging and repeating the same
  broken refresh next cycle.

## 5.0.4

### Bug fixes

- **Marking a clip's AI verdict Correct/Incorrect scrolled the Library tab
  back to the top**, even when the clip was far down a scrolled list.
  Feedback submission bumps a shared refresh signal so the AI tab's
  Adaptive Learning/Suspicious Activity views stay current — but the
  Library page's own reaction to that same signal unconditionally cleared
  its clip grid to empty before refetching, collapsing the page's
  scrollable height (and with it, the scroll position) an instant before
  repopulating it. That signal fires for reasons that never change which
  clips exist or how they're ordered, so this reload is now silent: it
  fetches in the background and swaps the list in place once ready,
  without ever clearing what's already on screen — the same reasoning
  already applied to the existing 60-second auto-refresh, just extended to
  this trigger too.
- **Hovering the clip player modal's previous/next buttons made them jump
  before settling into their slightly-larger hover state**, instead of
  just growing in place. Their `:hover` style carried a `translateY(-50%)`
  copied from the *wrapper* that actually needs it (an absolutely
  positioned element centering itself); the buttons themselves are plain
  flex children with no such offset to begin with, so hovering yanked each
  one up by half its own height on top of the intended scale. Removed the
  errant translate — hovering now only scales the button slightly, with no
  jump.

### Added

- **An About button in the sidebar** (info icon, between the connection
  badge and the Refresh/Sync buttons) opens a small dialog with the
  add-on's author, a link to this repository, and credit/link to
  [blinkpy](https://github.com/fronzbot/blinkpy), the library this add-on's
  (and Home Assistant's own Blink integration's) camera access is built on.

## 5.0.3

### Bug fixes

- **Fetching escalation (tier-2) models on the AI tab showed each model as
  raw JSON instead of its name.** The escalation picker's `models` field was
  typed as `string[]`, but the backend always returns objects
  (`{name, id, display_name, description}`) — so Vue's default text
  interpolation JSON-stringified the whole object into the dropdown. The
  escalation picker now renders exactly like the primary picker: just the
  model's plain id.
- **The OpenAI model list (both tiers) had no real organization.**
  Alphabetical sorting put the oldest, most expensive model (`gpt-4-turbo`)
  first purely because `-` sorts before `.`, dated snapshots
  (`gpt-4o-mini-2024-07-18`) were listed right alongside their bare alias,
  and a few non-vision variants (`gpt-4o-mini-transcribe`,
  `gpt-4o-mini-search-preview`) slipped through the vision filter. Every
  provider's model list (OpenAI, Anthropic, Ollama, Ollama Cloud, Moondream
  Cloud, Moondream Local) now returns exactly the bare id a user needs to
  paste into the Configuration tab — no pricing, no dates, no JSON — and
  OpenAI's list sorts newest-to-oldest instead of alphabetically.
- **The primary model picker's dropdown started out beside the "Fetch
  Models" button, then jumped underneath it the moment real models were
  fetched**, since the button and dropdown shared one wrapping row and the
  dropdown's width grew with its longest option. The dropdown and its Copy
  button now always sit on their own row below the fetch button, for both
  the primary and escalation pickers.
- **The primary and escalation model pickers had inconsistent layouts** —
  the escalation picker's provider/model summary and its controls were
  nested inside a shaded box the primary picker didn't have. Both now share
  the same structure (Provider/Model lines, then the fetch button, then the
  select+Copy row) and the same "best" convention: for OpenAI, `gpt-5.4-nano`
  is marked best for the primary model and `gpt-5.4-mini` for the
  escalation model, rather than whichever entry happens to sort first.

### Added

- **The Suspicious Activity Feed now paginates** instead of rendering every
  match at once. A Today/Yesterday/This week/This month filter (PrimeVue
  `Select`) narrows the results, and a PrimeVue `Paginator` (20 per page by
  default, with 10/20/50/100 options) replaces the old fixed 20-item cap.

## 5.0.2

### Bug fixes

- **The suspicious-feedback checkbox always proposed "should have been
  flagged suspicious," even for a clip that was already flagged
  suspicious.** Marking a suspicious clip's verdict incorrect and checking
  the corrected-verdict box submitted `corrected_suspicious: true` — i.e.
  "yes, still suspicious," which isn't a correction at all. The checkbox's
  label and the value it submits now flip with the clip's current verdict:
  "Should not have been flagged suspicious" when it currently is, "Should
  have been flagged suspicious instead" when it currently isn't.
- **"Today"/daily stats used the UTC calendar day instead of the
  household's actual timezone.** `get_stats()`, `get_camera_stats()`,
  `get_analysis_stats()`, `get_activity_data()`, and `get_daily_usage_stats()`
  all bucketed by comparing UTC-stored clip timestamps against a UTC
  calendar date — since the bundled PostgreSQL session is deliberately
  pinned to UTC, evenings in any timezone behind UTC (and mornings in any
  timezone ahead of it) got attributed to the wrong day. Most visibly, the
  Status tab's Activity chart and Clip Library "Today" count could roll
  over to "tomorrow" hours before local midnight. Both now resolve "today"
  against the system's actual configured timezone (the same one HA
  Supervisor gives the container), matching how clip timestamps already
  display correctly elsewhere in the UI.
- **Clicking "Send test notification" for the mobile app (or any of the
  other three test-notification buttons) surfaced a generic, unhelpful
  "check the add-on logs" error instead of the actual reason.** The
  `/api/notifications/test-*` endpoints returned HTTP 400 on a failed
  send, but the frontend's fetch wrapper throws on any non-2xx response
  before it ever reads the response body — so the specific message the
  backend went to the trouble of returning (e.g. "Mobile app target is not
  configured") never reached the toast. These are UI-only "try it and
  report the outcome" actions, not request-validation boundaries, so they
  now always return 200 and let the existing `success`/`message` body
  fields carry the result.
- **The Status tab's Blink Connection card truncated the Last download
  date/time with an ellipsis** even though there was room to wrap it onto
  a second line. Fixed for that row specifically, without changing the
  truncation behavior of other, shorter status values.
- **AI Usage tab stat tiles were in a confusing order** (Total Tokens
  ahead of the Prompt/Completion tokens that sum to it) **and left two
  tiles' worth of empty space** in the row Estimated Cost was stranded
  alone in. Reordered to a more sensible top row (Clips Analyzed / Total
  Tokens / Estimated Cost) and filled the previously-empty slots with two
  new derived stats — Avg. Cost / Clip and Models Used — computed from
  data the usage payload already includes, no new tracking added.
- **Several places still referenced raw config option keys** (e.g. a
  Biometrics tab banner reading "...set via `ai_face_recognition_enabled`
  in the add-on's Configuration tab...") **instead of the human-readable
  names those options actually show as in that tab.** Swept the Biometrics,
  Models, AI, and AI Usage tabs and replaced every such reference with its
  proper name from the add-on's own translations (e.g.
  `ai_face_recognition_enabled` → "Enable Local Face Recognition").

### Added

- **A clip's AI-verdict feedback (Correct/Incorrect) can now be cleared**,
  not just changed to the other verdict — a "Clear" button next to
  "Change" fully retracts it via the DELETE feedback endpoint that already
  existed but had no UI hooked up to it.
- **"Report a missed face match" now asks who was missed** when more than
  one person is enrolled (auto-attaching the name when there's exactly
  one), and "Wrong match" now records who the bad bypass actually matched.
  Stored alongside the existing report and shown on the Biometrics
  activity card — still a pure audit trail for a person to review and act
  on (e.g. re-enrolling someone with clearer photos), deliberately **not**
  fed into automatic face-match threshold adjustments, for the same safety
  reasons the suspicious-flag bypass itself is all-or-nothing (see
  `CLAUDE.md`/`database.py`'s `face_recognition_feedback` schema comment).
- **Tag entry now offers a typeahead dropdown of every tag already in
  use** instead of requiring the exact spelling to be retyped on every
  clip — click the "Add tag" box to see the full list, keep typing to
  filter it, and either pick a suggestion or finish typing a new tag. The
  list is the same one the Library filter dropdown already keeps fresh,
  so it stays current as tags are added or removed anywhere in the app.
- **The Models tab now links to a pricing page for each paid/cloud
  provider** (OpenAI, Anthropic, Moondream Cloud, Ollama Cloud) **and a
  documentation page for each free local one** (Ollama, Moondream Local),
  alongside each provider's existing reference link.

## 5.0.1

### Bug fixes

- **Pre-5.0.0 data (AI usage stats, starred/tagged/archived status on old
  clips, each clip's `source`, analysis history) never actually carried
  over the SQLite→PostgreSQL switch**, despite 5.0.0's own changelog entry
  claiming "no user-facing config or data-migration step" — that was only
  true of the *code* (nothing needed reconfiguring), not the *data*: an
  upgrading install started from a genuinely empty PostgreSQL database.
  Clips reappeared anyway purely as a side effect of an unrelated safety
  net (`library_scanner.py` reconstructing bare-bones rows — synthetic id,
  `source=''`, no starred/tags — from clip files still on disk), which
  masked the fact that everything that only ever lived in the database —
  most visibly, AI Usage tab stats, and every reconstructed clip's blank
  `source` — was gone. Nothing ever deletes the old SQLite file, so a new
  startup step (`sqlite_migration.py`) now imports
  `clips`/`analysis_results`/the usage reset marker from it, if present.
  Deliberately a *merge*, not a plain "only if the database is empty"
  import: anyone who already upgraded to 5.0.0 already has a non-empty,
  reconstructed `clips` table by the time this ships, so gating on
  emptiness would make the fix a permanent no-op for exactly the installs
  it exists for. Each old row is matched to an existing reconstructed one
  by file path and backfilled in place (camera, source, real timestamp,
  starred, tags, real download time, archived status) — preserving its
  current id, and with it any real analysis already run against it since
  upgrading — rather than assuming there's nothing there yet; a clip with
  no reconstructed match is inserted fresh under its original id. The
  whole operation runs in a single transaction, so a failure partway
  through is safe to simply retry on the next restart, and the old file is
  renamed on success so it never runs again once done. Deliberately
  doesn't import `face_enrollments`/`analysis_feedback`/per-camera
  baselines — biometrics is new in 5.0.0, so a pre-5.0.0 file never has
  enrollments to lose, and learned baselines are cheap to re-establish
  rather than risky to carry across a schema that changed meaningfully
  more between versions than clips/analysis_results did.
- **Biometrics enrollment frame picker sampled too sparsely to reliably catch
  someone facing the camera.** `GET /api/clips/{id}/frames` (used by the
  "enroll from a clip" flow) defaulted to a fixed 8 frames spread evenly
  across the whole clip regardless of length — a brief, low-motion moment of
  looking straight at the camera could easily land between samples. Now
  defaults to roughly one frame per second of the clip's actual duration
  (clamped to a max of 60 frames), with the enrollment picker paginating the
  results client-side (12 per page, selections preserved across pages)
  instead of rendering everything at once.
- **Vehicles tab: a `car_zone` saved before the persisted-snapshot picker
  redesign silently failed to render**, forcing a manual "Clear zone" +
  redraw on every camera that already had a zone configured pre-upgrade.
  Root cause: the picker's preview `<img>` requests
  `GET /api/vehicle/zone-snapshot/{camera}`, which 404s unless
  `/data/vehicle_zone_snapshots/<camera>.jpg` exists — but that file is
  only ever written by the zone-save endpoint, so any zone set before that
  endpoint existed has no snapshot. A 404'd `<img>` never fires `@load`, so
  the picker's container is never measured, and its saved-zone overlay
  silently never draws (both `previewRectStyle`/`previewPolygonAttr` bail
  out with no width/height) — leaving an apparently-blank picker with only
  "Clear zone" as a way forward. `_handle_vehicle_zone_snapshot_get` now
  falls back to that camera's newest clip thumbnail (matching what the
  picker always showed before the snapshot redesign) and persists it as
  the real snapshot, so this self-heals on first view with no data loss
  and no user action needed.
- **`openai_escalation_model` restored to `config.yaml`'s schema (marked
  deprecated)**, fixing a regression from 5.0.0: removing it from the
  schema entirely meant any install that had it set from before 4.0.0 now
  permanently logs `WARNING ... Option 'openai_escalation_model' does not
  exist in the schema` from the Supervisor on every options validation
  pass, since the value was still present in that install's saved options
  with no matching schema entry to validate it against. No behavior
  change — it was, and still is, read and auto-migrated to
  `ai_escalation_enabled`/`ai_escalation_provider`/`ai_escalation_model` on
  startup (see `config.py`'s `_resolve_ai_escalation()`); this only stops
  the spurious warning. See `DOCS.md`'s AI Provider Settings section.

## 5.0.0

Major release, bumped from 4.1.0 given the scope of what landed together: a
complete visual redesign of the web UI, an optional off-by-default
computer-vision enhancement pipeline layered on top of the existing
AI-provider prompt pipeline, the Moondream Cloud fine-tuning panel wired
end-to-end to human feedback, and dedicated Vehicles/Biometrics tabs with a
face-recognition suspicious-flag bypass. None of the AI/CV work changes
default behavior — every new stage and feature is disabled or empty out of
the box and the add-on analyzes clips exactly as it did in 4.0.2 until
explicitly turned on.

> ⏱️ **Updating from 4.0.2 or earlier takes noticeably longer than a normal
> add-on update — expect roughly 10-15 minutes, not the usual under-a-minute
> restart.** This release also carries 4.1.0's base-image switch (see
> "Breaking change — Docker base image" below): 4.0.2 and earlier ran on
> Alpine, this release runs on Debian, and those two share no image layers
> at all, so the Supervisor has to pull a genuinely new image from scratch
> rather than an incremental diff — compounded by the new bundled
> PostgreSQL server and (unconditionally installed, even if left disabled)
> computer-vision pipeline dependencies pushing the image itself to around
> 4.2 GB (see the root README's System Requirements table). This is a
> one-time cost of crossing that boundary, not a sign anything is stuck —
> give it time before assuming the update has hung.

### Added — Vehicles tab

- New **Vehicles** nav tab, the dedicated home for protected-vehicle
  monitoring settings (previously split between the add-on's Configuration
  tab and a car-zone editor buried in the AI tab's Camera Configurations
  section). Lets you set the **Protected Vehicle Description** directly from
  the web UI for the first time (previously only settable via the HA
  Supervisor's Configuration tab), and mark which camera(s) can see the
  vehicle.
- **Visual car-zone picker**: replaces the old four-number percentage-entry
  fields with a real click-drag rectangle selector drawn over an actual
  camera frame — draw, move, and resize (via corner handles) a zone marking
  exactly where your vehicle sits. Browse the last several recent clips from
  that camera to pick a frame that actually shows the vehicle clearly. This
  is what lets you accurately mark *your* car when several vehicles are
  parked close together (shared/apartment parking). A "Clear zone" action
  removes it entirely. Stored in the exact same `car_zone` shape the backend
  already validated, so no data migration was needed.
- Zone picker: a **"Clear" button** resets a bad in-progress rectangle or
  freeform trace back to nothing (without discarding the whole edit or
  falling back to a previously-saved zone), so a mis-drawn shape can be
  wiped and immediately redrawn on the same frame.
- `CameraConfigsSection` (AI tab) now only owns camera description/custom
  prompt — the car-camera checkbox and zone editor moved to the Vehicles tab.

### Added — Biometrics tab and face-recognition suspicious-flag bypass

- New **Biometrics** nav tab (replacing the AI tab's Face Recognition
  Enrollment section) for enrolling household members' faces. An approved,
  recognized person can now automatically clear a clip's suspicious flag —
  **only when every other face in the same clip also belongs to an approved
  enrollment**; a single stranger, or a recognized-but-not-approved person,
  standing next to an approved family member still gets flagged normally.
  This directly targets false positives on cameras that watch the same few
  people every day (e.g. a front door), without weakening detection of
  anyone actually unrecognized.
- **Multi-frame enrollment from a clip** (recommended enrollment method): pick
  a camera and a recent clip, extract several frames from it, and select as
  many as you like that show the face clearly — across whatever angles/
  lighting a real motion-triggered clip actually produced, rather than a
  single posed photo. Each selected frame is stored as its own enrollment
  under the same name, so recognition has multiple reference angles to match
  against. The simple single-photo upload flow is still available as an
  alternative.
- **Per-person approval**: enrolling ≠ automatically trusting forever — each
  enrolled person has an `approved` flag (defaults on) controlling whether
  they count toward the bypass; flip it off to keep recognizing/labeling
  someone (e.g. a regular visitor) without granting them bypass trust. New
  bulk by-name endpoints (`PATCH`/`DELETE /api/ai/faces/by-name/{name}`) let
  the UI manage every photo enrolled for one person as a single unit
  (approve/rename/remove all at once) instead of one row at a time.
- **Notification personalization**: when the bypass fires, the human-facing
  summary is rewritten locally to name the recognized person (e.g. "Brian
  walked up the driveway" instead of "A person walked up the driveway") —
  computed entirely after the AI's response has already returned, using only
  locally-known names. Never applied when a stranger/unapproved person is
  also present.
- **Privacy guarantee, enforced not just documented**: the prompt text sent
  to any AI provider (including cloud providers) now only ever contains a
  name-free count/fact ("N locally-enrolled household member(s) matched") —
  never a name, photo, or embedding, regardless of provider. Names are only
  ever used afterward, locally, for the notification personalization above.
  The Biometrics tab states this guarantee explicitly, and it's covered by a
  dedicated prompt-leakage test.
- New DB migration (the first since the SQLite→PostgreSQL switch): adds
  `face_enrollments.approved` via `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`,
  applied automatically on startup for existing installs.

### Fixed

- **Protected Vehicle Description didn't survive a restart**: setting it
  purely from the Vehicles tab (`vehicle_settings.json`) took effect
  immediately in the running process via `update_car_description()`, but
  startup only ever read `ai_car_description` from `options.json` — an
  add-on restart or update would silently revert to whatever (usually
  empty) value was last set in the Supervisor's Configuration tab. Startup
  now reads `vehicle_settings.json` first, matching the same "web UI file
  is authoritative once written, falls back to the config.yaml option only
  until then" precedent `camera_configs.json` already followed.
- **Zone-motion prompt leakage**: `_maybe_compute_zone_motion` was the one
  car-zone code path that didn't check whether protected-vehicle rules
  actually apply (i.e. whether a Protected Vehicle Description is set) before
  computing and injecting a `ZONE MOTION: ... near the protected vehicle's
  usual spot` prompt segment — every other car-zone-aware code path already
  gated on this correctly. A camera marked as seeing the vehicle with a zone
  configured, but no description set yet, could get this misleading text
  injected into its prompt. Now gated identically to every other car-zone
  path.
- **Escalation model picker**: the AI tab's "fetch models" dropdown only ever
  applied to the tier-1 model. Added the same fetch/select/copy affordance
  for the tier-2 escalation model (`GET /api/ai/models/escalation`).
- **Deprecated `openai_escalation_model` removed** from `config.yaml`'s
  add-on options schema (still fully migrated on startup for existing
  installs via `ai_escalation_provider`/`ai_escalation_model` — no
  behavior change for anyone with it already set).
- **Clip duration** now shown as text in the Library list's clip-meta row
  (camera/date/size line), not just as a small overlay badge on the
  thumbnail.
- Fixed a duplicate-fetch bug in the new clip-frame-selection UI: selecting
  a camera fetched its recent clips twice due to two watchers both firing on
  the initial selection.
- **Tier-2 escalation lost camera identity on protected-vehicle cameras**:
  `_maybe_escalate` invokes the tier-2 analyzer directly rather than through
  its own `_analyze_clip_locked()`, so the escalation analyzer's
  `_current_camera` was never set — Moondream Cloud/Local's car-protection
  distance rules and zone lookup silently evaluated for the wrong (empty)
  camera on every escalated call whenever `ai_car_cameras` was a non-empty,
  restricted subset. Masked when `ai_car_cameras` is empty (the default),
  which is why this went unnoticed. `_maybe_escalate` now propagates the
  camera explicitly before invoking tier 2.
- **JSON boolean coercion false positive**: a `"suspicious": "false"` JSON
  *string* response (plausible from smaller/looser vision models) was
  coerced with `bool(...)`, and `bool("false")` is `True` in Python —
  flipping a model's clearly-intended "not suspicious" verdict into a
  spurious suspicious flag. Only the literal string `"true"`
  (case-insensitive) now counts as suspicious.
- **Camera-configs save could silently wipe every camera's settings**: the
  `PUT /api/ai/camera-configs` handler had no `isinstance(body, list)`
  check, so a syntactically-valid-but-wrong-shaped body (e.g. `{}`) iterated
  to zero entries with no error and overwrote `camera_configs.json` with an
  empty array. Now validated and rejected with 400.
- **Per-camera stats didn't merge case-insensitively**: `get_camera_stats`'s
  `GROUP BY LOWER(camera), camera` defeated its own case-folding by
  including the raw column, unlike every other camera-matching query in the
  file — a renamed/retyped camera with different casing produced two
  separate stat rows instead of one merged row.
- **A failed alert dispatch could mark a successful analysis as "failed"
  and silently drop the alert**: the analysis queue wrapped
  `analyze_clip()`+`add_analysis_result()`+`update_queue_status("completed")`
  *and* the alert dispatch in one try/except, so a transient failure in the
  dispatch step (e.g. the adaptive-threshold DB lookup) overwrote an
  already-successful, already-persisted analysis's status with `"failed"` —
  triggering a wasted re-analysis and losing the alert for a genuinely
  suspicious clip. Dispatch failures are now caught and logged separately
  without touching the analysis's own status.
- **Archiver could crash a whole month's batch (and duplicate clips into the
  zip on retry) on a single DB error**: `mark_archived` failures weren't
  caught (only zip/OS errors were), so one clip's DB error aborted every
  remaining clip in the run. Each step is now isolated so one clip's failure
  doesn't affect the rest of the batch.
- **Contact-analysis proximity numbers overstated by ~2.3x**: the CONTACT
  ANALYSIS prompt hint's pixel-gap estimate used the segmentation mask's
  full dilation-kernel size instead of its radius. Only affected the
  descriptive number shown to the AI provider, not the touching/not-touching
  verdict itself.
- **CLAHE-enhanced frames unintentionally fed face recognition**: with both
  `enhanced_detection_enabled` and `face_recognition_enabled` on, face
  embeddings were computed from contrast-enhanced/denoised frames while
  enrolled reference embeddings come from raw photos — an embedding-space
  mismatch that could cause an approved household member to go
  unrecognized. Face recognition now always runs against the original raw
  frames.
- **Mismatched-length face embeddings were silently truncated and
  compared**: `cosine_similarity` used `zip()`, which truncates to the
  shorter vector instead of rejecting a dimensionality mismatch (e.g. after
  an embedding-model change or a corrupted DB row) — now returns `0.0`
  ("can't compare, no match") instead.
- **A killed process mid-download could permanently corrupt a clip file**:
  clips were streamed directly to their final destination path; a container
  restart or OOM-kill mid-write left a truncated file that the
  already-downloaded check treated as complete forever. Downloads now
  stream to a temp file and atomically rename over the destination only
  after a full, successful write, matching the pattern already used for the
  auth-token file.
- Several smaller robustness fixes found in the same review: `/data/stats.json`
  and the digest's last-sent state file are now written atomically (temp
  file + rename) like the auth-token/tracker files already were;
  `retry_delay` now has an upper bound like every sibling numeric option;
  `PUT /api/clips/{id}/star` now rejects malformed JSON with 400 instead of
  silently defaulting to `starred: true`, matching its `/tags` sibling;
  Blink API clip-list pagination now has a defensive page cap; a swallowed
  per-frame exception in the CV preprocessing stage is now logged at debug
  level; and two stats queries were parameterized instead of interpolating
  date strings directly into SQL (no injection risk since the values were
  already server-computed, just an inconsistent pattern).
- **Library "Yesterday" filter actually meant "yesterday onward"**: the
  date-range filter only set a lower bound, so selecting "Yesterday"
  returned everything from yesterday-midnight onward, including today.
  Now bounds both ends of the day.
- **Moondream install-progress polling leaked past tab switches**: the AI
  tab is destroyed on tab switch, but its install-status polling
  `setTimeout` loop had no unmount cleanup and kept re-fetching in the
  background forever if a user switched away mid-install.
- **Stale network responses could overwrite newer ones in the Library
  grid**: switching camera, editing the search box, and the periodic
  refresh could all fire overlapping clip-list requests with no ordering
  guarantee — whichever happened to resolve last won, even if it was no
  longer the active filter selection. Responses are now discarded unless
  they're still the most recently fired request. The same fix was applied
  to the Vehicles zone-picker and the Biometrics enrollment picker's
  clip/frame loading, which had the same gap.
- **AI tab's Adaptive Learning stats and Suspicious Activity Feed never
  refreshed** after submitting feedback from a clip opened via the feed
  (reachable from the AI tab without switching tabs) — both child
  components already exposed a `reload()` for exactly this, but nothing
  ever called it.
- **Global `?`/Esc shortcuts fired while typing**: the keydown handler only
  excluded `<input>`, not `<textarea>`/`<select>`/content-editable elements
  — typing a literal `?` in, e.g., the Vehicles tab's description field
  toggled the help overlay mid-keystroke.
- **`IconName` had silently collapsed to plain `string`**: an explicit
  `Record<string, IconDef>` annotation on the icon lookup table defeated
  `keyof typeof ICONS`'s literal-union inference, so a typo'd icon name
  would have compiled cleanly and crashed at render instead of being caught
  by the type checker. Restored via `satisfies` instead of a type
  annotation.
- Minor clip-modal fixes: Escape now blurs a focused tag/note input instead
  of doing nothing; a denied fullscreen request now shows a toast instead of
  an unhandled promise rejection; and a dead prop watcher (unreachable since
  the modal already fully remounts the AI panel on clip change) was removed.

A subsequent final line-by-line pass over every backend and frontend file
turned up a further batch, mostly the same bug classes recurring in code
paths the first review didn't examine:

- **Local-storage clip downloads had the same non-atomic-write bug already
  fixed for cloud-clip downloads**: `_download_local_storage_item()` passed
  the destination path straight to blinkpy's `download_video()`, which opens
  it in truncate mode and writes the whole response in one call — a process
  kill mid-download left a truncated file that the already-downloaded check
  then treated as complete forever. Now downloads to a temp path and
  atomically renames over the destination, matching every other download
  path.
- **A clip's AI panel could get permanently stuck on "Failed to load
  analysis"**: a failed (re-)analyze attempt set an error flag that nothing
  ever cleared, and the panel's own reload guard prevented it from ever
  fetching again — hiding a still-valid previous result behind a dead end
  with no retry button until the whole panel remounted. A failed attempt now
  just toasts the error and leaves whatever was already showing in place.
- **The clip modal had the same stale-response-race bug already fixed in the
  Library grid and the Vehicles/Biometrics pickers, in a third spot**: rapid
  prev/next navigation could let an abandoned clip's slow response land
  after a newer one and overwrite the player and metadata back to the wrong
  clip. Same request-sequencing fix applied.
- **The Moondream local-install flow had two ways to get stuck**: a failed
  install request left the panel showing "Installing…" forever with no
  button (nothing ever rolled the optimistic state back), and a single
  dropped status-poll request (plausible over the several minutes an install
  can take) silently killed the whole progress tracker even though the
  install was likely still proceeding fine in the background. Both now
  recover: a failed start reverts to the retry button, and polling keeps
  going regardless of one attempt's outcome.
- **`fast_poll_duration` had no upper bound**, unlike its sibling options and
  its own `config.yaml` schema (which already declared one) — a typo'd huge
  value left the add-on polling Blink at the aggressive fast-poll rate
  indefinitely after a single motion event.
- A photo selected for Biometrics enrollment left its preview's blob URL
  un-revoked if the tab was switched away from before enrolling or clicking
  Clear (the tab is destroyed on switch); a dropped anomaly-score lookup and
  two state-file loaders (clip tracker, digest) failing on an unreadable
  (not just corrupt) file were logged/handled the same way their siblings
  already were, instead of staying silent or crashing the add-on at startup.

### Added — Automations tab

- New **Notification Channels** panel: one-off test actions for Discord and
  mobile-app push notifications (mirroring the existing "Send Test Email"),
  so all three channels can be verified from the web UI before enabling them
  for real alerts.

### Housekeeping

- Removed the ~2,900-line dead `_HTML` string in `media_server.py` — a
  leftover of the pre-Vue embedded single-file UI, fully superseded by the
  Vue frontend and confirmed unreferenced anywhere.

### Redesigned — web UI visual overhaul

- Replaced the web UI's entire visual design system (`media_server.py`'s
  embedded `<style>` block): a refined "modern SaaS dashboard" look
  (near-black dark theme with an indigo accent, a matching crisp light
  theme) replaces the earlier GitHub-dark-clone palette, with a tiered
  radius/shadow/spacing scale applied consistently across every card,
  button, input, badge, modal, and table instead of the previous ad-hoc
  per-rule values. Added refined hover/focus states (including
  `:focus-visible` rings for keyboard accessibility), subtle custom
  scrollbars, and softer motion (spring-like easing on hovers, card lifts,
  modal transitions).
- Replaced emoji icons in the app's primary chrome — the sidebar brand
  mark, all five nav tabs, the theme/notifications toggle buttons, and the
  clip grid's empty-state/no-thumbnail placeholders — with a small
  hand-authored inline SVG icon set (`.icon`, stroke-based, sized off
  `currentColor` so it themes automatically with dark/light and hover
  states). This was the most dated-feeling part of the previous UI:
  full-color platform emoji rendered inconsistently across operating
  systems and looked out of place against the new monochrome design
  language. Contextual/decorative emoji deeper in dynamically-generated
  content (feedback thumbs-up/down, toast confirmations, table icons) were
  intentionally left as-is — low risk, low visual impact, and in several
  cases (👍/👎 feedback) already the clearest possible affordance.
- No functionality changed: every `id` attribute and JS-referenced class
  name the script depends on (`$('...')` lookups, `classList` toggles) was
  preserved exactly, since the SPA has no data-binding framework and is
  tightly coupled to those hooks. Verified with the existing Playwright e2e
  smoke check (`e2e/smoke.mjs`) plus manual screenshots across both themes
  and every tab (library, status, AI usage, automations, AI) — video
  playback, downloads, starring/tagging/deleting clips, bulk selection,
  the AI analysis panel and its feedback controls, camera configuration,
  and face-recognition enrollment all still work unchanged.
- Considered and rejected loading a webfont (Inter) for the "premium SaaS"
  feel — it would have required loosening the media server's
  Content-Security-Policy (`style-src`/`font-src` currently only allow
  same-origin, inline, and `cdn.jsdelivr.net` for Video.js) to also permit
  Google Fonts, and would add an external network dependency for text
  rendering that fails ungracefully on a Home Assistant instance without
  outbound internet. Stuck with a refined system-font stack
  (`-apple-system`/`Segoe UI`/`Roboto`/etc.) instead, which already renders
  well on every real target platform and requires no CSP change.

### Breaking change — SQLite replaced with a bundled PostgreSQL 17 server

- The clip library (`database.py`) now runs against a real PostgreSQL 17
  server, bundled and supervised inside this same add-on container (see the
  `postgresql-17` package install in `Dockerfile`, the one-shot data
  directory bootstrap in `rootfs/etc/cont-init.d/01-postgres-init.sh`, and
  the supervised server process in `rootfs/etc/services.d/postgresql`),
  replacing the previous single-file `aiosqlite` database. The Postgres data
  directory lives under `/data/postgresql/17/main` so it survives add-on
  updates/restarts the same way the old SQLite file did; the `blink-downloader`
  service now waits on `pg_isready` before starting so the first query of a
  fresh container start never races the server finishing recovery. Connects
  over a local Unix domain socket with no password — trust auth is scoped to
  that socket only, never exposed outside the container, matching the same
  trust boundary the previous SQLite file relied on (filesystem permissions
  alone), not a weaker one. No user-facing config or data-migration step:
  this is entirely an internal storage-engine swap behind the same
  `enable_library_db` option, and gains real concurrent access, native
  boolean/float/identity types, and richer query support (window functions,
  `RETURNING`, etc.) over what SQLite offered.

### New feature — local standalone testing without Home Assistant OS

- Added `local-test/run.sh` and `local-test/options.json.example`: running
  the built image directly with `docker run` previously failed immediately
  with `FileNotFoundError: Options file not found: /data/options.json`,
  since the HA Supervisor (not present outside of real HA OS) is what
  normally writes that file and bind-mounts `/data`/`/share` before
  starting the container. The new script builds the image and runs it with
  local `data`/`share` directories mounted the same way, prompting on first
  run to fill in real Blink credentials. Documented in `CONTRIBUTING.md`.
  Ingress and Supervisor/Core-API-dependent features (HA notifications,
  `watch_ha_events`) aren't available this way, but everything else
  (polling, downloads, the web UI, AI analysis) works identically — this is
  a fast inner-dev-loop check, not a substitute for a real HA OS VM before
  opening a PR.

### New feature — Moondream fine-tuning, wired to feedback end-to-end

- The AI tab's Fine-Tuning panel could already create a fine-tune, list
  checkpoints, and activate one for live inference — but the underlying
  rollout/training API (`MoondreamFineTuneManager.generate_rollouts()` /
  `.train_step()` / `.save_checkpoint()`) was fully implemented and tested
  yet unreachable from any HTTP route or UI control, and `DOCS.md` claimed
  the panel let you "create a fine-tune from your own labeled examples,"
  which wasn't actually true. Added a **Train from Feedback** button: for
  each 👍/👎 clip-analysis correction not yet used for training, it
  re-extracts a representative frame from that clip, pairs it with the
  camera's analysis prompt and the corrected (or, for confirming 👍
  feedback, original) suspicious/not-suspicious verdict, and runs one
  supervised fine-tuning step per example. A new **Save Checkpoint** button
  persists the trained result so it shows up under Checkpoints to activate.
  Feedback rows are marked consumed once trained so repeated runs only pick
  up what's new. `ClipDatabase` gained `get_untrained_feedback()` /
  `mark_feedback_trained()` and an `analysis_feedback.trained_at` column to
  track this.

### Bug fix — face recognition could fail an entire clip's analysis

- Every other computer-vision stage (frame preprocessing, object detection,
  depth estimation, contact segmentation) degrades to "no hint" on internal
  failure, per `vision.py`'s documented graceful-degradation contract — but
  `FaceRecognizer.recognize()` had no guard around its database lookup or
  embedding parsing. A DB error or corrupted embedding row there would have
  propagated uncaught out of `VisionPipeline.process_clip()` and failed the
  *entire clip's* analysis (marked `failed` in the queue) instead of just
  skipping the RECOGNIZED RESIDENT hint like every other stage would. Now
  wrapped in the same try/except-and-log pattern as its siblings.

### New feature — computer-vision enhancement pipeline

- Added `vision.py`: five independently-toggleable stages, each lazily
  importing its own heavy dependency and reporting itself unavailable
  rather than raising if that dependency isn't installed:
  - **Frame preprocessing** (`ai_cv_preprocessing_enabled`) — CLAHE contrast
    enhancement + light denoising (OpenCV) applied to frames before they're
    sent to the AI model.
  - **Object detection + tracking** (`ai_object_detection_enabled`,
    `ai_object_detection_model`) — YOLO (Ultralytics) + ByteTrack, feeding a
    code-computed OBJECT DETECTION hint (detected classes, and pixel-based
    person-to-vehicle distance) into the prompt, more precise than
    motion-diff heuristics alone.
  - **Depth estimation** (`ai_depth_estimation_enabled`) — Depth Anything V2
    (via transformers), distinguishing "overlapping in the 2D frame" from
    "actually at the same distance from the camera" for a detected
    person/vehicle pair. Requires object detection.
  - **Contact segmentation** (`ai_segmentation_enabled`) — SAM2 (via
    transformers), refining a bounding-box overlap into an actual
    touching-or-not judgment using each object's real segmented outline.
    The heaviest stage; requires object detection.
  - **Local-only face recognition** (`ai_face_recognition_enabled`) —
    facenet-pytorch (MTCNN + InceptionResnetV1). Household members are
    enrolled from a single reference photo via the AI tab's new **Face
    Recognition Enrollment** panel; photos and embeddings are stored only
    in this add-on's own database and never uploaded to any cloud AI
    provider, regardless of `ai_provider`. A match adds a RECOGNIZED
    RESIDENT hint to the prompt.
  - Every hint is appended to the same prompt the SCENE BASELINE/ZONE
    MOTION hints already use — the configured AI provider still makes
    every suspicious/not-suspicious call; these stages only improve the
    evidence it reasons over.
- All five options are off by default and require substantial additional
  CPU/RAM plus first-use model downloads (100MB-800MB+ each, cached under
  `/data`) when enabled — see the new "Computer-Vision Enhancement
  Pipeline" section in DOCS.md for hardware guidance. Not recommended on a
  Raspberry Pi or similarly constrained device.

### Breaking change — Docker base image

- Switched the add-on's base image from
  `ghcr.io/home-assistant/{arch}-base-python:3.12-alpine3.20` (Alpine/musl)
  to `ghcr.io/home-assistant/{arch}-base-debian:trixie` (Debian/glibc).
  PyTorch — a dependency of the object-detection, depth-estimation,
  contact-segmentation, and face-recognition stages above — has no
  official wheels for musl/Alpine on any architecture (the same class of
  problem already documented for moondream's TVM build on aarch64
  musllinux), so there was no way to support this pipeline on the previous
  base image. Trixie ships Python 3.13 by default, satisfying this
  project's `requires-python = ">=3.12"`. This grows the baseline image
  size for every install by tens of MB even with the entire CV pipeline
  left disabled, since it's a different base OS, not an optional layer.

### Bug fixes — camera isolation and animal-vehicle contact

- **Fix: vehicle-proximity/depth/contact hints were not actually isolated
  per camera.** `VisionPipeline.process_clip()` only checked whether a
  protected-vehicle description existed *anywhere* in config, not whether
  *this specific camera* is one of the cameras designated to view it (the
  same distinction `ai_car_cameras`/`_car_protection_applies` already
  enforces for the base prompt). A camera outside `ai_car_cameras` that
  happened to detect an unrelated car and an unrelated person — a front
  door camera catching a passing vehicle, say — could have generated an
  OBJECT DETECTION/DEPTH/CONTACT hint about vehicle proximity that had
  nothing to do with the protected vehicle. `process_clip()` now takes an
  explicit `car_protection_applies` flag (computed the same way as the
  prompt's own car rules) and skips all vehicle-distance/depth/contact
  analysis entirely when it's False — the detected-classes listing itself
  still appears (that's generically useful), just never the vehicle
  distance language.
- **Fix: depth/contact analysis only ever considered a detected *person*
  near the vehicle, never an animal.** The base prompt has always flagged
  an animal jumping on, pawing at, or otherwise contacting the protected
  vehicle (e.g. a dog scratching a parked car) — but the more rigorous
  depth-estimation and pixel-level contact-segmentation stages silently
  excluded animals from consideration, so they never got that same level
  of scrutiny. `_best_person_vehicle_pair` (now `_best_subject_vehicle_pair`)
  considers dogs/cats/birds/horses as candidate subjects too, and the
  OBJECT DETECTION hint's distance wording now names the actual subject
  ("the detected dog's bounding box...") instead of assuming "person".

### New feature — object-tracking dwell/lingering signal

- Object detection's ByteTrack integration was tracking people across
  sampled frames but nothing used the resulting track IDs — the actual
  value tracking adds. Added a **TRACKING** prompt hint: when the same
  tracked person appears in most of the sampled frames, that's surfaced as
  a lingering/casing signal; when they appear in only one or two, that's
  surfaced as briefly passing through. Ambiguous cases emit no hint rather
  than a low-confidence guess. Requires `ai_object_detection_enabled`; no
  new dependency.

### Bug fixes — computer-vision pipeline install (found via an actual
Docker build + container run, not just review)

- **Fix: the entire CV pipeline silently failed to install.**
  `facenet-pytorch`'s pinned `Pillow<10.3.0` has no Python 3.13 wheel, so
  pip fell back to building Pillow 10.2.0 from source, which fails outright
  under current setuptools (`KeyError: '__version__'`) — and since all four
  packages were installed in one `pip install` call, this took down
  `ultralytics`, `opencv-python-headless`, and `transformers` with it even
  though none of them were actually the problem. Fixed by installing
  `facenet-pytorch` in its own step with `--no-deps` — its runtime code
  (MTCNN + InceptionResnetV1) only needs torch/torchvision/numpy/Pillow,
  all already installed by that point, and was confirmed by hand to work
  correctly against this project's actual Pillow>=12.3.0.
- **Fix: `torchvision` resolved an ABI-incompatible build.** Only `torch`
  was being installed from PyTorch's CPU-only wheel index; `torchvision`
  (pulled in by `ultralytics`) resolved from default PyPI instead, which
  targets mainline (CUDA) torch — despite satisfying the same version
  range on paper, this raised `RuntimeError: operator torchvision::nms
  does not exist` the moment `facenet_pytorch` (or anything else importing
  torchvision) was imported. Fixed by installing `torchvision` from the
  same CPU wheel index as `torch`, before `ultralytics` runs.
- **Fix: moondream's install silently downgraded this project's own
  Pillow requirement.** `moondream` pins `pillow<11.0.0`; pip's default
  resolver applied that pin on top of the `Pillow>=12.3.0` already
  installed from `requirements.txt`, only warning "incompatible" rather
  than failing. This project's own package install already runs last in
  the Dockerfile and re-upgrades Pillow back to >=12.3.0, so the shipped
  image was correct, but the ordering dependency is now documented inline
  so a future edit doesn't move the app-install step earlier and
  reintroduce the downgrade.
- All three were caught by actually building the Debian-based image end to
  end and running the container (health check, `/api/ai/faces`, Playwright
  e2e smoke check) rather than by code review alone — the non-fatal
  `|| echo "INFO: ..."` fallback around the CV pipeline install would
  otherwise have shipped a permanently-unavailable feature silently.

### Bug fixes — other

- **Fix: the web UI's "unsupported architecture" moondream notice was
  stale.** `_moondream_arch_supported()` hardcoded `x86_64`-only, dating
  from when Alpine/musllinux (not GPU availability) was the real
  constraint. Now that the base image is Debian, moondream's dependencies
  install on both amd64 and aarch64 (only local Photon *inference* still
  needs an NVIDIA/Apple Silicon GPU, checked separately at model-load
  time) — left unfixed, aarch64 users would have seen an inaccurate
  "not supported on this architecture" message even though the package
  now installs and could work on a GPU-equipped aarch64 host (e.g. Jetson).
- **Fix: a real face-enrollment photo would be rejected with an opaque
  413.** aiohttp's default 1 MB request-body limit is routinely exceeded
  by a single base64-encoded phone photo. Raised to 10 MB for this app's
  `web.Application`.
- Moondream is now attempted on both architectures (previously amd64-only)
  and installs after the computer-vision block so it reuses the CPU-only
  torch already installed there instead of pulling in a second,
  CUDA-enabled torch as a transitive dependency.

### Internal

- Added the `face_enrollments` table (`database.py`) and
  `add_face_enrollment`/`list_face_enrollments`/`delete_face_enrollment`.
- Added `/api/ai/faces` (GET/POST) and `/api/ai/faces/{id}` (DELETE) to
  `media_server.py`, plus the AI tab's enrollment panel.
- Added the `vision` optional dependency group to `pyproject.toml`
  (`ultralytics`, `opencv-python-headless`, `transformers`,
  `facenet-pytorch`) for local development/testing; the Docker image
  installs these directly (see Dockerfile) since HA add-on users can't run
  `pip install` themselves.
- CI's smoke-test job now also checks `/api/ai/faces` responds correctly
  inside the real built container.
- Bumped `numpy` (2.4.6 → 2.5.1) and `openai` (2.44.0 → 2.45.0) to the latest
  versions compatible with this codebase's own minimum-version floors (both
  already used unbounded `>=` constraints — nothing else needed bumping,
  everything else was already current); bumped the frontend's
  `typescript-eslint` dev dependency similarly. Verified via a full
  lint/typecheck/test run against the upgraded versions before committing.
- Removed several backend helpers left over from earlier refactors, once
  confirmed (via static analysis and a full cross-reference of every call
  site) to have no remaining callers anywhere in the app: `analyzer.py`'s
  `is_moondream_installed()` (superseded by `media_server.py`'s own
  `_is_moondream_installed()`, which also handles the persistent
  moondream-packages path), `database.py`'s `get_distinct_cameras()`
  (superseded by the richer `get_camera_stats()`) and `count_clips()`,
  `storage.py`'s `bytes_remaining()` and `apply_retention_policy()` (the
  app only ever calls its `apply_retention_policy_paths()` sibling), and
  four `vision.py` availability-check functions
  (`is_opencv_available`/`is_object_detection_available`/
  `is_depth_estimation_available`/`is_segmentation_available`) orphaned by
  the pre-5.0.0 consolidation of per-stage CV toggles into
  `ai_enhanced_detection_enabled` — only their sibling
  `is_face_recognition_available()` survived that consolidation, since
  face recognition kept its own dedicated toggle and Biometrics-tab
  affordance. Also removed `media_server.py`'s unused `download_path`
  constructor parameter/attribute. No behavior change; each removal was
  cross-checked against every call site (production and tests) before
  deleting, and the full test suite (99.35% coverage) passes unchanged.

### Bug fixes — CI (numpy dependency, config schema drift)

- **Fix: `numpy` was used unconditionally in `tests/test_vision.py` (and
  lazily but unguarded-for-pyright in `vision.py`) without ever being
  declared as a dependency**, so any CI environment that only installs the
  `test` extra (as `.github/workflows/ci.yaml` does) failed to collect
  `test_vision.py` (`ModuleNotFoundError: No module named 'numpy'`) and
  pyright failed with `reportMissingImports` on every `numpy`/`torch`
  import in `vision.py`. `numpy` is now a core dependency (`pyproject.toml`,
  `requirements.txt`) — it's lightweight and needed for real (not mocked)
  array/image plumbing in tests, unlike the heavy `vision` extra
  (torch/ultralytics/opencv/transformers/facenet-pytorch), which stays
  optional. The remaining bare `torch` imports in `vision.py` got the same
  `# type: ignore[import-not-found]` suppression already used on its
  `cv2`/`ultralytics`/`transformers` imports, since torch is still not
  installed in CI.
- **Fix: `config.yaml`'s `schema` section still listed the four pre-5.0.0
  CV toggles** (`ai_cv_preprocessing_enabled`, `ai_object_detection_enabled`,
  `ai_depth_estimation_enabled`, `ai_segmentation_enabled`) that were
  consolidated into `ai_enhanced_detection_enabled` for this release —
  `options` and `schema` had drifted out of sync (an option with no schema
  entry, and four schema entries with no matching option), which the HA
  add-on config validator rejects. `schema` now matches `options`/`config.py`
  exactly.

### Hardening — Docker image vulnerability count

- **Fix: an earlier setuptools/wheel security upgrade wasn't actually taking
  effect.** Both packages were reinstalled with `--upgrade --ignore-installed`
  to work around Debian's apt-managed `python3-wheel` having no pip RECORD
  file (which otherwise crashes a plain `--upgrade` and silently skips every
  package installed after it in the same block). `--ignore-installed`
  installs the new version without removing the old one first, though, so
  the old `setuptools`/`wheel` — and, since setuptools vendors its own
  bundled copy of `jaraco.context` internally, an old vendored copy of
  *that* too — stayed on disk and still showed up in a CVE scan even though
  nothing imported them anymore. `setuptools` now gets a plain `--upgrade`
  (it has a proper RECORD file, so this cleanly removes the old version's
  files, vendor bundle included); only `wheel` keeps `--ignore-installed`,
  with its now-superseded apt-owned copy explicitly deleted afterward.
- `apt-get upgrade` now runs right after `apt-get update`, before installing
  anything new, so already-installed base-image packages (e.g. `curl`,
  `libtasn1-6`) pick up whatever patched versions the base image's own apt
  sources already carry by build time — no new source added, nothing new
  installed, just existing packages caught up to already-available patches.
- Verified via `docker scout cves` against a full local build of both
  architectures: 301 → 278 vulnerabilities (12 fewer HIGH, plus a broader
  Medium/Low drop from the apt upgrade). The remaining CRITICAL findings are
  either baked into Home Assistant's own base image (a Go-compiled `tempio`
  binary, self-resolving once HA patches its upstream `trixie` base), an
  unavoidable `perl` transitive dependency of `postgresql-common` already at
  its latest available version, or have no fix published at any version yet
  (`transformers`) — none are fixable from this Dockerfile.

### Fixed — computer-vision pipeline model downloads on every add-on update

- **Fix: face recognition, object detection, depth estimation, and contact
  segmentation all re-downloaded their pretrained weights (~5-110 MB each)
  after every add-on update, not just once ever.** torch.hub
  (facenet-pytorch) and transformers/huggingface_hub (depth estimation,
  segmentation) both cache downloads under `$HOME/.cache` by default, and
  Ultralytics YOLO downloads to whatever directory the calling process's
  cwd happens to be — none of these are the `/data` volume, so a plain
  `docker restart` kept the cache (same container, same writable layer)
  but an add-on *update* (a new container from a new image) silently lost
  it, verified by hand. `TORCH_HOME`/`HF_HOME` now point at `/data`, and
  `ObjectDetector` resolves its model filename against that same
  persistent directory before handing it to `YOLO(...)`, since Ultralytics
  doesn't consult either env var itself.
- **Fix: enabling object detection could silently trigger a live `pip
  install` inside the running container.** `ObjectDetector` uses
  Ultralytics' `.track()` (not `.predict()`), which needs the `lap`
  package — not one of `ultralytics`'s own declared dependencies, only
  pulled in via its "AutoUpdate" self-healing fallback the first time
  `.track()` actually runs. Only surfaced by directly exercising object
  detection end-to-end (loading the model isn't enough to hit this — it
  only happens on the first real tracking call), not by anything the
  existing test suite's mocked-`ultralytics` tests could catch. `lap` is
  now installed alongside `ultralytics` at build time, so this never
  depends on the container having outbound network access at the moment a
  user's first clip is analyzed with object detection on.
- `e2e/smoke.mjs`'s tab-by-tab check was still only covering six of the
  eight nav tabs — missing exactly the two newest ones, Vehicles and
  Biometrics — so neither had ever actually been exercised by the
  automated Playwright smoke check that both CI and `scripts/smoke-test.sh`
  run. Added.

### Fixed — dark mode and modal styling

- **Card/InputText/Select/Textarea/FileUpload/Checkbox/Dialog ignored dark
  mode**, showing a white/light background under `.dark` throughout the
  Vehicles, Biometrics, and AI tabs. Unlike Button/Tag/Message/ToggleSwitch/
  Toast, Aura's presets for these components reference semantic tokens
  directly on a single flat `colorScheme`-less block — CSS custom
  properties are computed once at their `:root, :host` declaration and
  simply inherited, not re-evaluated per descendant, so the derived
  `--p-*-background` variable stayed frozen at the light-theme value no
  matter what `.dark` was doing elsewhere on the page. Added explicit
  `light`/`dark` `colorScheme` overrides for each of these components in
  `theme.ts`.
- **Modal/dialog backdrop turned fully black** instead of dimming the page
  behind it, most visibly on the "Clear stats?" confirm dialog. This app's
  dark palette is already very dark (`#0c0d16`-ish), and blending
  `rgba(0,0,0,0.6)` over a background that dark produces a color
  indistinguishable from solid black at any reasonable opacity — no amount
  of opacity tuning fixes it. Matched the app's own pre-existing
  `.modal-bg` pattern instead: `backdrop-filter: blur(3px)` on
  `.p-overlay-mask`, so the dimmed page is still visibly (if blurrily)
  there behind every PrimeVue overlay, in both themes.

### Fixed — spacing between adjacent interactive elements

- **Biometrics' "Enroll" button sat flush against the "Approve
  immediately" toggle above it** (0px gap) — the button had no
  `margin-top` of its own. Added `.enroll-submit-btn { margin-top:
  0.9rem }`.
- **Automations' notification-test result messages (email/Discord/mobile)
  had no spacing above or below**, PrimeVue's `Message` component ships
  with no default margin. Added `.channel-result { margin: 0.6rem 0 }`.

### Fixed — PostgreSQL startup logged a spurious FATAL on every boot

- **`FATAL: role "root" does not exist`** on every single add-on start:
  `services.d/blink-downloader/run`'s `pg_isready` readiness loop connected
  with no explicit role, so libpq fell back to the OS user running the
  script (root, since this service isn't `s6-setuidgid`'d the way the
  postgresql service itself is) — never a real database role here.
  Harmless (`pg_isready` only cares whether the server responds at all,
  and an auth rejection still counts), but alarming log noise on every
  cold start. Fixed with `-U blink`.
- That fix alone traded it for a different but equally spurious
  **`FATAL: database "blink" does not exist`**: without an explicit `-d`,
  libpq defaults the target *database* to match the *role* name, and the
  role (`blink`) and the actual database (`blink_clips`) are deliberately
  different names. Fixed with `-U blink -d blink_clips`; postgres startup
  logs are now completely clean, verified against a real HA Supervisor
  install.

### Fixed — issues found testing under a real Home Assistant Supervisor install

The fixes above (dark mode, spacing, postgres) were also found and
verified this way. Additional issues surfaced only by running the add-on
inside an actual Supervisor instance with real Blink/OpenAI credentials,
rather than the Vite dev server or a bare `docker run`:

- **The sidebar's connection badge showed "Unknown" instead of
  "Disconnected"** for the entire time Blink authentication was failing
  (bad credentials, still connecting, config error) — `extra_status`
  (the dict backing `/api/stats`'s `connected` field) was only ever
  populated on a *successful* connect, so a client that loaded the UI
  before that point saw no `connected` key at all rather than `false`,
  and the frontend only distinguishes "Disconnected" from "Unknown" when
  that key is present. `connected` now defaults to `False` from the
  moment the media server can answer requests, flipping to `True` only
  once Blink auth actually succeeds.
- **The Library page's Storage stat card overflowed its box** instead of
  wrapping, hard-clipped by an ancestor's `overflow: hidden` — its label
  reused `.lib-stat`'s `white-space: nowrap` (fine for the other cards'
  short static text like "Today") for a much longer, dynamic string
  ("Storage — 645.7 MB used · Free: 764.42 GB") that doesn't fit on one
  line at typical card widths. That one label now wraps normally.
- **The Models tab had no top padding and, along with Vehicles and
  Biometrics, no way to scroll to content past the viewport**: every
  other content tab has a `#page-<name> { overflow-y: auto; padding:
  1.75rem }` rule overriding `.page`'s own `overflow: hidden`, added
  individually as each tab shipped — these three simply never got one.
  Vehicles/Biometrics already padded themselves internally (at a
  slightly-off `1.5rem`, now `1.75rem` to match everyone else) so only
  needed the scroll fix; Models had neither and needed both.
- **AI Usage's stat tiles (Clips Analyzed, Total Tokens, etc.) ran
  noticeably larger and bolder than the equivalent numbers on the AI
  tab's Queue Status card** (`1.95rem`/800 weight vs. `1.5rem`/700) — the
  one visible font-scale inconsistency in the app once both tabs are open
  side by side. Sized to match.
- **A clip that failed AI analysis (rate limit, auth error, timeout,
  connection drop, ...) was silently recorded as a successful, "not
  suspicious" analysis with an empty summary, and never retried.** Every
  provider's `_call_model` returns `""` on failure (already logging the
  specific reason), but `analyze_clip()` fed that straight into
  `parse_response()`, which treats an empty string as a normal,
  confidently-not-suspicious result — permanently recording a false
  negative for a clip that was never actually analyzed, since
  `AnalysisQueue` only ever re-selects `status='pending'` rows. A clip
  that was genuinely suspicious could be silently marked safe. `""` after
  frames were successfully extracted is now treated as a hard failure
  (raises, so the caller correctly marks it "failed" instead of
  "completed" — visible in the AI tab's Queue Status card).
- **Hitting an OpenAI/Anthropic/Moondream Cloud rate limit mid-batch
  re-attempted every remaining clip in that batch anyway**, each one
  doomed to hit the exact same limit immediately (and each retrying
  internally via the provider SDK before failing) — pure wasted time and
  repeated `429` log spam for no benefit. `AnalysisQueue` now stops
  working through the current batch as soon as a rate limit is detected,
  leaving the rest pending for the next check cycle once the limit has
  had a chance to cool down.

### Fixed — a second round of real-account testing (real Blink + OpenAI credentials)

- **Every PrimeVue form control (Button/InputText/Select/Textarea/
  FileUpload/Message) across Vehicles, Biometrics, and the confirm
  dialog rendered noticeably larger than the rest of the app** —
  Aura's own default size is close to 40px/16px text, and even the ones
  already passing `size="small"` (0.875rem/0.625rem padding) were still
  visibly bigger than this app's pre-existing hand-rolled small-button
  scale, since nothing had ever overridden PrimeVue's own tokens to
  match it. Card/Dialog titles (1.25rem) and Tag (0.875rem, no `size`
  prop to opt out of at all) were similarly oversized next to every
  hand-rolled heading/badge elsewhere. `theme.ts` now overrides the
  shared `form.field.sm.*` tokens those components' `size="small"`
  variant reads from, plus direct Card/Dialog/Tag overrides where no
  size prop exists — and every control that was still on the unstyled
  default now explicitly passes `size="small"` so it benefits from them.
- **The sidebar's Cameras section (per-camera clip counts) only ever
  showed on the Library tab**, unlike every other persistent sidebar
  element (the connection badge, Sync, Refresh) — switching tabs hid it
  entirely even though the data was already loaded. Now shown on every
  tab once cameras have loaded; clicking a camera from elsewhere both
  applies the filter and switches to Library, so the click still has a
  visible effect.
- **Clip-card selection checkboxes couldn't be clicked** — they rendered
  unconditionally but had no click handler of their own, so the click
  always bubbled up and opened the clip modal instead. Selecting a clip
  only ever worked by clicking "Select" first, with no hint from the
  checkbox itself that that was required. It now stops propagation and
  emits its own event; clicking it enters select mode (if not already
  active) and toggles that clip in one click.
- **Clicking "Prompt" in a clip's AI panel appeared to do nothing** —
  it actually opened, just rendered behind the already-open clip modal.
  `ClipModal` is deliberately `<Teleport to="body">`'d (so it survives
  its tab going `display:none` on switch), landing it as a sibling of
  `#app` rather than nested inside it, while `PromptOverlay`/
  `HelpOverlay` render inside `#app` at the same default z-index —
  opening either from within an open clip modal put it behind that
  modal. Both now use z-index 150, matching the precedent
  `TwoFAOverlay` already set for the same reason. That surfaced a second
  bug once fixed: stacking two overlays' own 82%-opaque + blur(3px)
  backdrops compounds to ~97% opaque — the same "turns fully black" bug
  as before, just two layers deep — so these two specifically now use a
  lighter backdrop, since `ClipModal`'s own already dims the real page
  underneath both.
- **A several-hundred-clip thumbnail backlog took hours to catch up**
  after enabling `download_thumbnails` (5 clips backfilled per poll
  cycle) — long enough that it read as broken rather than gradually
  working. Raised to 15/cycle; each is a sub-second ffmpeg
  `-frames:v 1` extract, so this still leaves plenty of margin in a
  300s+ poll cycle.
- **`ai_object_detection_model`'s description explained the n/s/m/l/x
  size tradeoff but never showed the actual value to type** (e.g.
  `yolo11n.pt`) — a user reading it had no way to know the expected
  format. Both the add-on's Configuration tab description and the
  `config.yaml` comment now spell out the exact filenames.

### Fixed — a third round of real-account testing (reviewing actual prompts/responses)

- **The AI prompt's "time of day" context used the clip's raw UTC hour**
  instead of local time — a clip at 17:10 in a UTC-3 timezone (broad
  daylight) showed up in the prompt as "night (20:10 UTC)", working
  directly against the prompt's own instruction to factor time of day
  into the suspicious/not-suspicious judgment. Now converts to the
  container's configured local timezone first (the same one
  `ai_schedule_start`/`end` and `digest_time` already rely on).
- **The background analysis queue hit the AI provider's real API every
  single idle poll cycle** (default every 60s) just to immediately find
  nothing to do — its health-check cache (30s) was shorter than the
  poll interval, so it never actually prevented a call. Now checks the
  local pending count first and skips the real network call entirely
  when there's nothing queued.
- Added a connection-state icon (wifi / times-circle / question-circle)
  to the sidebar's Connected/Disconnected/Unknown tag — a plain
  color-only badge was easy to miss at a glance.

### Fixed — a fourth round of real-account testing (short viewports, mobile)

- **The sidebar's camera list (and everything else in the sidebar) could
  be silently squeezed down to a sliver on a shorter screen.** Every
  direct child of the sidebar's column flex layout defaulted to
  `flex-shrink: 1` with no minimum, so on a short viewport the layout
  algorithm shrank the camera list (and brand/tabs/utility rows) below
  their own `max-height`/content size to make everything fit — on a
  660px-tall viewport this crushed the camera list down to ~29px, hiding
  every camera but "All Cameras" with no visible scrollbar to hint more
  was there. Pinned every fixed-size section to `flex-shrink: 0` so only
  the deliberately-flexible spacer compresses; the sidebar as a whole now
  scrolls (it already had `overflow-y: auto`) if content still doesn't
  fit after that, rather than one specific section vanishing.
- **The Vehicles and Biometrics tabs overflowed horizontally on a phone-width
  screen**, clipping paragraph text and form fields off the right edge of
  the viewport instead of wrapping. Both pages' top-level containers were
  missing the `min-width: 0` that `.auto-content` (used by
  Automations/AI/Models) already has — flex items default to
  `min-width: auto`, refusing to shrink below their content's natural
  width unless told otherwise.
- **A raw, unformatted Ultralytics warning and settings-file notice printed
  straight to stdout** the first time the object-detection model loaded
  each container start, bypassing the add-on's own structured logging.
  It happens because `$HOME/.config/Ultralytics` isn't writable by the
  add-on's runtime user; ultralytics falls back to `/tmp` on its own, but
  announces the fallback with unlabeled print statements. Now points
  `YOLO_CONFIG_DIR` at the same persistent, already-writable directory the
  model weights cache under, so no fallback (and no notice) is needed, and
  the settings file survives a container recreation like the weights do.
- **HA persistent notifications ("HA Notifications") are now off by
  default.** With `notify_ha` previously defaulting on, a real,
  continuously-syncing Blink account generated a notification per
  downloaded clip — signal quickly turning into noise. Existing installs
  that already have this explicitly enabled are unaffected; this only
  changes the default for new installs.
- **Library tab polish from real-account feedback**: the top stat badges
  (Today/This week/Total/Starred/Library size/Storage) now center their
  label and number instead of left-aligning; the Source and Tag filter
  dropdowns show "All sources"/"All tags" placeholder text; the plain
  "Loading…" text while clips load is now a themed spinner; and the bulk
  "★ Star all"/"🗑 Delete all" buttons — which only ever acted on
  individually-checked clips, doing nothing when none were checked — are
  now "★ Star selected"/"🗑 Delete selected" alongside a real "Select all
  N" action that selects every clip currently loaded in the grid.

### Fixed — a fifth round of real-account testing (car-zone accuracy, mobile top bar)

- **A person standing right next to (but not overlapping) a protected
  vehicle could score near-zero "zone motion"**, causing the ZONE MOTION
  prompt hint to actively tell the AI "away from the protected vehicle's
  usual spot" for exactly the near-miss case it most needs to catch.
  `VehicleZonePicker`'s only instruction is to draw a box around the
  vehicle itself, so the zone is normally a tight fit around the car's own
  footprint — a person standing beside it generates motion pixels adjacent
  to, not inside, that box. `_zone_motion_fraction` now measures motion
  within the zone padded outward by 20% of its own width/height, so
  immediately-adjacent activity registers as zone-relevant instead of
  reading as unrelated background motion elsewhere in frame. (Confirmed via
  a real clip during testing that this specific hint — not a detection
  failure — was what pushed a near-vehicle event to a confident
  not-suspicious verdict.)
- **Object detection model (`ai_object_detection_model`) can now be picked
  from a dropdown** in the Supervisor's Configuration tab, matching how
  `ai_provider` already works, instead of requiring the exact filename
  (`yolo11n.pt`/`yolo11s.pt`/`yolo11m.pt`/`yolo11l.pt`/`yolo11x.pt`) to be
  typed by hand.
- **The mobile top bar's Refresh/Sync buttons stacked into a two-line
  column** (Refresh above Sync) inline within the same row as the
  connection badge and icon buttons, making that row roughly twice as tall
  as everything beside it and the whole header noticeably bulkier than it
  needed to be on a phone screen. They're now icon-only in a single row
  under 600px width, matching the icon-only treatment the nav tabs already
  get at that breakpoint (tooltips/`aria-label`s still carry the text).
- **The computer-vision pipeline (object detection/tracking, depth,
  contact segmentation, face recognition) and the car-zone check gave no
  indication in the logs — even at debug level — that they ran at all**,
  beyond a one-time "model ready" line the first time each model loaded.
  Real per-clip results (detected classes, tracking, depth/contact, face
  match counts) were reaching the AI prompt correctly the whole time, but
  there was no way to see that from the logs, making it impossible to
  confirm the features were doing anything without manually inspecting a
  stored prompt. `analyze_clip` and `VisionPipeline.process_clip` now each
  log one DEBUG summary line per clip — whether a car zone was found for
  that camera and what fraction it computed, and what every enabled vision
  stage actually detected. Face recognition results are logged as counts
  only (never names), matching the same name-free guarantee the prompt
  hint itself already follows. The motion-trajectory ("smart brain"
  approaching/retreating) hint had the exact same problem and now gets its
  own DEBUG line too.
- **Routine coming and going through a non-vehicle access-point camera
  (front door, back door, etc.) was getting flagged suspicious more than
  it should**, with descriptions like "attempting to unlock it" or "trying
  to access the mailbox" for completely ordinary behavior the prompt's own
  rules already say is not suspicious. Root cause: every OpenAI reasoning
  model (o1/o3/o4/gpt-5 family) was hardcoded to the lowest
  `reasoning_effort` tier for every analysis, on the theory that
  suspicious/not-suspicious classification is a short, well-defined task.
  Real-account testing didn't bear that out — correctly weighing "resident
  using their own door normally" against a long rule list with several
  deliberate "favor flagging when in doubt" carve-outs needs more than the
  minimum effort tier to apply reliably. Raised to `"medium"` (the OpenAI
  API's own default), trading a modest amount of latency/cost for fewer
  false positives on this class of judgment call.
- **`ai_escalation_provider` now shows a dropdown** in the Supervisor's
  Configuration tab (same provider list as `ai_provider`, plus a blank
  option to leave escalation disabled) instead of requiring the exact
  provider string typed by hand.
- **Debug-level logs were dominated by the `openai` SDK's own internal
  request/response tracing** — including the full base64 image data for
  every frame and the complete prompt text, logged in full on every single
  analysis call — plus raw per-byte connection tracing from `httpcore`
  underneath it. Together these buried this add-on's own debug output (the
  per-clip vision-pipeline/car-zone/trajectory lines) under what was
  effectively an unreadable wall of SDK internals and duplicated image
  data. Both loggers are now capped at WARNING regardless of the add-on's
  own `log_level`, so genuine SDK-level problems (retries, deprecation
  notices) still surface, but routine per-request tracing doesn't.
  `httpx`'s own logging is untouched — it only ever contributes one
  concise, useful line per request.

### Fixed — a sixth round of real-account testing (install-blocking config.yaml bug)

- **`config.yaml` had a committed `image: ghcr.io/brianbaggs35/blink_clip_downloader`
  field, which would have broken installation for every real user.** When an
  add-on's `config.yaml` declares `image:`, Home Assistant Supervisor pulls
  that exact tag from the registry instead of building from the bundled
  `Dockerfile`/`build.yaml` — it never falls back to a local build if the
  pull fails. No CI job in `.github/workflows/ci.yaml` publishes to that (or
  any) registry — the `build` job only runs a local `docker build` and
  `docker save`s the result as a workflow artifact for `smoke-test` to
  consume, with `permissions: contents: read` (no `packages: write`). A
  Supervisor install attempt against a freshly recreated test environment
  reproduced this directly: `Failed to fetch manifest ... 404` followed by
  `manifest unknown`. Removed the `image:` field so Supervisor builds the
  add-on locally from `Dockerfile`/`build.yaml` — the standard distribution
  model for a repository add-on installed via *Settings → Add-ons →
  Repositories*, and the only one CI actually supports.
- **`ai_escalation_provider`'s shipped default (`""`) failed HA Supervisor's
  own schema validation, blocking every fresh install from starting at
  all** — a regression from the `ai_escalation_provider` dropdown fix
  earlier this round. That fix correctly changed the option's *type* from
  `str?` to the optional enum `list(ollama|...|openai)?` so the
  Configuration tab renders a real dropdown, but left the *default value*
  as `""`. Unlike `str?`, an optional `list(...)?` only accepts "unset" as
  a fully absent key — a stored `""` fails with `value must be one of
  [...]`. Reproduced directly against a real Supervisor instance (`ha apps
  start` refused to start the add-on with this exact error) before being
  traced back to the shipped default. Removed the default line entirely
  (the app's own options-loading in `config.py` already treats a missing
  key as `""` internally, so no Python change was needed) rather than
  changing the value, since the field's whole point is "unset by default."
- **Activating a Moondream Cloud fine-tuned checkpoint from the AI tab's
  Fine-Tune card didn't survive an add-on restart.** `set_finetune_model`
  only ever updated the live analyzer's in-memory state; nothing persisted
  the activated model id anywhere, so a restart silently reverted to
  whichever `moondream_finetune_model` (if any) was last saved in
  `options.json` — defeating the purpose of activating a checkpoint in the
  first place. Fixed by mirroring the existing `camera_configs.json`/
  `vehicle_settings.json` pattern: activation now also writes to a new
  `finetune_state.json`, which takes priority over the
  `moondream_finetune_model` option once written (see
  `app.py`'s `_load_finetune_model_from_ui`).
- **Toast notifications for short messages (e.g. "Camera configs saved")
  looked off-center** — a wide empty gap sat between the message and the
  close button. Root cause: PrimeVue's Aura theme hardcodes a flat 25rem
  width for every toast regardless of message length. Overrode it to
  `fit-content` in `theme.ts`, following the same pattern already used
  there for Tag/Card/Dialog's other oversized Aura defaults, plus a
  `max-width` cap (`base.css`) so long messages still wrap instead of
  overflowing on mobile. Also removed the old hand-rolled `.toast` CSS
  class this replaced — confirmed dead, no template has referenced it
  since the toast host moved to PrimeVue's own `<Toast>` component.
- **Success toasts showed two checkmarks** — PrimeVue's `success` severity
  already renders its own check icon, but five toast messages
  ("Camera configs saved ✓", "Signed in to Blink ✓", etc.) also had a
  literal `✓` baked into the text. Removed the redundant character from
  all five.
- **Several tabs (Automations/AI/AI Usage/Models/Status/Vehicles/
  Biometrics) had content sitting flush against the bottom edge when
  scrolled all the way down**, unlike the Library tab. Bumped
  `padding-bottom` on each page container from the shared 1.75rem to
  3rem.
- **Plain "Loading…" text replaced with a spinner** (matching the
  Library tab's own pattern from an earlier round) on every *page*-level
  loading state: the AI tab, AI Usage, Status, Vehicles, Biometrics, the
  Suspicious Activity Feed, and the AI tab's Camera Configurations
  section. New shared `components/layout/LoadingIndicator.vue` avoids
  repeating the same spinner+label markup at each of those seven call
  sites. Left as plain text: two genuinely small inline status rows
  (`ClipAiPanel`'s and `FineTuneCard`'s own compact "Loading…", both
  0.8rem font in a tight flex row) where a full-size spinner would look
  disproportionate rather than better.

### Improved — Biometrics face enrollment clip picker

- **`EnrollFromClipPicker` (Biometrics tab) only ever offered clips from a
  fixed, uncustomizable recent window**, so on an actively-recording
  camera the available thumbnails could all be nighttime/IR shots with no
  way to reach back further for a better-lit frame. Added a "Show clips
  from" dropdown (6h / 24h / 48h / 7 days, default 24h) next to the
  existing camera picker, and raised the clip count from 8 to 24 so a
  wider window actually surfaces more choices instead of just spacing the
  same 8 further apart.

### Added — face-bypass auditability, and PrimeVue Select dark-mode fix

- **No way to tell whether the suspicious-flag face-recognition bypass was
  firing correctly** — it's designed to be all-or-nothing and never names
  anyone in a prompt (see `analyzer.py`'s `_face_bypass_applies`), but that
  also meant there was no way to *see* it working, or catch it if it were
  ever bypassing for the wrong person. Every bypass now logs a local-only
  INFO line naming the matched approved member(s) and the clip/camera, and
  `analysis_results` gained `face_bypass_applied`/`face_bypass_names`
  columns so this is queryable, not just grep-in-the-logs. The Biometrics
  tab's new "Face-bypass activity" card (`GET /api/ai/faces/bypass-stats`)
  shows the running total, a per-person breakdown, and recent events —
  local-only display, same as everything else on that tab.
- **PrimeVue `Select`'s dropdown panel ignored dark mode**, always
  rendering with a white background and dark text regardless of the active
  theme — the same root-cause pattern already fixed here for Card/
  InputText/Checkbox/Dialog (`theme.ts`'s dark-mode-color-scheme comment):
  the panel is a separate `overlay` token section from the closed input
  box's `root`, and only `root` had an explicit dark declaration. Fixed by
  adding the equivalent `overlay.select.*` override.

Confirmed already correct, no change needed:
- **Face recognition already matches across every camera, not just the one
  a person was enrolled from** — `FaceRecognizer.recognize()` and
  `list_face_enrollments()` have no camera parameter or filter at all
  (`face_enrollments` doesn't even have a camera column), so an enrollment
  is inherently global.
- **Removing an enrolled person already uses the app's real confirmation
  modal** (`useConfirm()`/`useConfirmStore`), not a native browser prompt.

### Added — pagination for the face-enrollment clip picker

- **`EnrollFromClipPicker`'s clip strip had no way to look further back**
  than whatever the current time-range window returned — if none of those
  clips had a clean shot of the face, there was nowhere else to go. Added
  ‹/› paging buttons flanking the thumbnail strip (offset-based, reusing
  `listClips`' existing `offset` param), with the outer arrow disabled once
  a page comes back short (the signal that there's nothing older left) and
  the inner arrow disabled at the first page. Changing camera or the
  lookback window resets back to the first page rather than keeping a now
  out-of-context offset.

### Fixed — 🔔 notified badge stuck on after a clip was correctly re-analyzed

- **A clip re-analyzed to "not suspicious" (e.g. via the Library's
  Re-analyze button, or after a prompt/model fix like this round's
  `reasoning_effort` change) kept showing the 🔔 notified badge forever.**
  Root cause: `add_analysis_result` always inserts a new row rather than
  replacing the previous one, so a re-analyzed clip has multiple
  `analysis_results` rows — but `get_clips`' `notified` computation checked
  whether *any* row was ever suspicious, not just the current one.
  Reproduced directly against real data: one of this session's own
  test clips had exactly this row history (`{suspicious, not-suspicious}`)
  and was still showing as notified despite its current, correct verdict
  being "clear." Scoped the check to only the clip's most recent
  `analysis_results` row, matching `get_analysis_for_clip`'s own
  "latest wins" semantics.

### Fixed — reconciled clips showed no Duration in the Library

- **A clip re-imported by the startup library scan (`library_scanner.py`,
  triggered when `/data`'s database is wiped but `download_path`'s files
  survive — e.g. an add-on reinstall) always showed Duration as "—".**
  Unlike the normal download path (which reads `duration` straight off the
  Blink API's own clip response), reconciliation only ever had the bare
  file to work with and hardcoded `duration: 0` rather than reading it
  from the file itself. Duration is embedded in every video file's own
  container metadata though, so — unlike `source` (a Blink-side "how was
  this clip triggered" fact with no equivalent anywhere in the file
  itself, which necessarily stays blank for reconciled clips) — it's
  genuinely recoverable. Reconciliation now probes it with `ffprobe`
  (already implicitly available — the add-on's AppArmor profile already
  allows executing anything under `/usr/bin/`, where `ffprobe` ships
  alongside the `ffmpeg` this add-on already depends on), falling back to
  the existing "—" placeholder if a probe ever fails.

### Fixed — ★ Starred count stat stuck until a manual page refresh

- **Starring/unstarring a clip (from the modal or in bulk) updated the
  clip's own star icon immediately but left the "★ Starred" stat badge at
  the top of the Library tab showing the stale count** until the whole
  page was reloaded. The per-card patch (`onStarred`) and the bulk-star
  flow (`bulkStar`) both updated `clips` but never touched the separately-
  loaded `stats` aggregate. `onStarred` now adjusts `stats.starred_count`
  by ±1 in place (only when the clip's starred state actually changes, so
  a duplicate event for an already-starred clip can't double-count), and
  `bulkStar` now reloads stats alongside its existing clip-list reload.

### Fixed — toast checkmark icon not vertically in line with the message

- **Toast messages put their text in PrimeVue's `detail` field, leaving
  `summary` unset — but `ToastMessage.vue` always renders the `summary`
  `<span>` unconditionally (only `detail` is behind a `v-if`).** That left
  an empty-but-still-laid-out line above every message, which pushed the
  visible text down a line while the severity icon stayed aligned to the
  top of the whole block — reading as the checkmark sitting above/outside
  the text rather than next to it. Toasts now populate `summary` (the
  field this template actually expects to always be present) and leave
  `detail` unset, eliminating the phantom line entirely.

### Fixed — sidebar Connected badge and icon row left-aligned, not centered

- **The Connected/Disconnected badge and the theme/help/notification icon
  buttons above the Refresh/Sync buttons were left-aligned**
  (`.app-nav-conn-tag { align-self: flex-start }`, `.app-nav-icon-row` with
  no `justify-content`), leaving visibly unused space to their right —
  inconsistent with Refresh/Sync directly below them, which are full-width
  and center their own label/icon. Both now center within the sidebar
  column (`align-self: center` on the tag, `justify-content: center` on
  the icon row) to match.

### Improved — Library storage stat now states the configured quota as text

- **The Library tab's compact "Storage" stat only ever described free disk
  space in words** (e.g. "Storage — 1270.8 MB used · Free: 785.41 GB") —
  the configured `max_storage_gb` quota was only visible via the thin
  progress bar underneath, easy to miss, and the label made it read as if
  the whole disk were available regardless of quota. The backend has
  always returned `quota_gb` alongside `free_gb` (`storage.py`'s
  `disk_stats()`), and the Status tab's own Storage card already showed it
  as an explicit "Quota" row — the Library stat just never used the field.
  It now reads "Storage — 1270.8 MB used of 10.0 GB quota · 785.41 GB free
  on disk" whenever a quota is configured, falling back to the prior
  disk-only wording when it isn't (`quota_gb: 0` — no quota configured).

### Fixed — page loading spinner appeared top-left on the Status tab only

- **`LoadingIndicator.vue`'s own wrapper only centered its children
  (spinner + label) *within itself* — but as a plain block element it
  shrink-wraps to its content's width, so `align-items: center` had
  nothing wider to center against.** Gave the shared component
  `width: 100%` so it fills whatever container it's placed in, which is
  the right fix in general — but the Status tab's own loading/error
  states are direct children of `.page.active` (`display: flex`), and a
  flex item with no explicit width shrink-wraps to its content regardless
  of what its own children ask for, so the shared-component fix alone
  couldn't reach it. Every other tab avoids this because its loading
  state sits inside its own already-`width: 100%` block wrapper
  (`.auto-content` for AI/AI Usage/Automations/Models, `.vehicles-page`/
  `.biometrics-page` for Vehicles/Biometrics) — normal block children
  fill their container's width by default, so the shared-component fix
  was sufficient there. Status has no such wrapper, so its loading/error
  `<div>`s now also set `width: 100%` directly, giving them a definite
  width to fill the row before `LoadingIndicator`'s own centering takes
  over. Audited every other tab and their nested cards
  (`CameraConfigsSection`, `SuspiciousFeed`, `FaceBypassActivityCard`) —
  all already sit inside a `width: 100%` block wrapper and needed no
  change.

### Investigated — "the Prompt button isn't showing on the clip modal anymore"

- **Confirmed not a regression.** `ClipAiPanel.vue`'s "📝 Prompt" button is
  intentionally gated behind `promptDebugEnabled`, wired end-to-end from
  `ai_prompt_debug_enabled` (`LibraryPage.vue` → `ClipModal.vue` →
  `ClipAiPanel.vue`) — confirmed live against the real add-on instance
  (`ai_prompt_debug_enabled: false`), which is also its schema default
  (`config.yaml`). The wiring is intact; the button is legitimately hidden
  because the setting is off, not broken. It has no toggle anywhere in the
  web UI yet, though — the only way to reach it is the raw HA Supervisor
  Configuration tab, which explains why it can feel like it "disappeared"
  after being on for a stretch of testing without leaving an obvious way
  back. Not addressed further here (a proper web UI toggle for it is a
  larger change than this round's scope); the empty-state fix below covers
  the concrete rest of the request.

### Fixed — Prompt overlay showed a raw fallback sentence inside a code block

- **When a clip's analysis ran without prompt-debug on, clicking "📝
  Prompt" (once visible — see above) rendered `usePromptOverlayStore`'s
  hardcoded `'No prompt was captured for this clip.'` fallback string
  inside the same monospace `<pre>` block used for real prompt text** —
  read as an odd, code-styled non-answer rather than an explanation. The
  store now passes through whatever it's given, unsubstituted, and
  `PromptOverlay.vue` renders a proper explanatory message in its place
  when empty: prompt-debug was off when that analysis ran, and since the
  button is only reachable when it's on *now*, re-analyzing the clip will
  capture it.

### Added — cap auto-analysis to the newest few clips in a download burst

- **A genuine backlog burst — a fresh install's first poll pulling a busy
  24h window, or catch-up after the add-on being down for a while — used
  to enqueue every single downloaded clip for AI analysis unconditionally,
  with no cap distinct from `max_clips_per_poll` (default 50).** Downloads
  are already reasonably bounded, but analysis costs real per-clip API
  tokens, and nobody wants dozens of already-hours-or-days-old clips
  auto-analyzed the moment the add-on starts. `_on_clips_downloaded` now
  auto-queues only the `_MAX_AUTO_ANALYZE_BURST` (5) most recent clips —
  by timestamp, not download order — whenever a single batch exceeds that;
  every clip in the batch still downloads, gets its notification/webhook/
  manifest entry, and appears in the library exactly as before, just
  without automatic analysis for the older ones. Analyzable on demand any
  time via the existing "Analyze Now" button. Routine polling (normally
  1-2 new clips) is unaffected — the cap only ever changes behavior when a
  batch is larger than 5.
- **Investigated separately: the "only pull the last 24h unless the
  database already has more" behavior already existed** —
  `download_new_clips()` has always derived its Blink API `since` filter
  from the download tracker's persisted cursor (`/data/downloaded_clips.json`),
  falling back to 24h-ago only when that cursor is genuinely absent (a
  fresh tracker). A normal restart/upgrade keeps the real cursor (however
  far back it goes); only a full wipe (uninstall, or `/data` loss) resets
  it to the 24h default — and even then, `library_scanner.py`'s
  reconciliation of surviving clip files never enqueues analysis on its
  own (confirmed by code inspection: it only calls `db.add_clip`, never
  the analysis queue), so a reconciled backlog was never actually at risk
  of a token-burning analysis flood in the first place. No change needed
  here beyond the auto-analyze cap above.

### Improved — AI Connection card now visually separates tier-1 from tier-2

- **The AI tab's AI Connection card interleaved tier-1 (primary model) and
  tier-2 (escalation model) controls with no visual grouping** — the
  escalation box sat between the plain Provider/Model text and the tier-1
  fetch/select/copy buttons, so the two tiers' controls didn't even appear
  next to each other, let alone read as distinct groups. Reordered so all
  tier-1 content (Provider/Model, the model picker, Moondream local
  install) is contiguous, followed by tier-2's escalation box (only when
  `ai_escalation_provider` is configured), each now under its own small
  uppercase divider label ("🎯 Tier 1 · Primary Model" / "🪜 Tier 2 ·
  Escalation Model") matching the sidebar's existing section-label style.

### Changed — fresh-connect download lookback shortened from 24h to 6h

- **A reconnect with no download history yet (first install, or after
  re-authenticating the Blink account) pulled clips from as far back as 24
  hours, on top of the 5-clip auto-analyze cap added earlier this round.**
  Six hours comfortably covers "what happened while this was being set
  back up" with much less chance of a large backlog landing on the very
  first poll; anything older is still reachable manually via "Analyze
  Now" once it's downloaded. A normal restart/upgrade is unaffected — this
  only applies when the download tracker has no persisted cursor at all.

### Added — bulk-select multiple clips and analyze them together

- **New "🔬 Analyze selected" action in the Library tab's bulk-select bar**,
  alongside the existing Star/Delete/ZIP actions — select multiple clips
  and analyze all of them without opening each one individually. Gated
  behind a confirmation dialog stating exactly how many clips will be
  analyzed (matching the existing bulk-delete confirmation pattern) since,
  unlike starring or deleting, this spends real AI provider tokens. Capped
  at 25 clips per batch (matching the existing ZIP-export cap) and run
  **sequentially**, not in parallel like the other bulk actions — unlike
  the background analysis queue (used for normal downloads), which already
  throttles and backs off on rate limits, firing many concurrent requests
  at the synchronous per-clip analyze-now endpoint would have no such
  protection. Only shown when AI analysis is actually enabled/configured.
  A per-clip failure doesn't abort the rest of the batch (same as
  bulk-delete); the final toast reports how many succeeded.

### Verified — release build/publish workflow, tier-1-only, and disabled-feature paths

- **Full review of `.github/workflows/build.yaml`** (triggered on `release:
  published` / manual dispatch): confirmed the per-arch matrix
  (aarch64/amd64) and base images match `build.yaml`'s own `build_from`
  mapping, the `Dockerfile`'s three `ARG`s (`BUILD_FROM`/`BUILD_ARCH`/
  `BUILD_VERSION`) line up exactly with the build-args the workflow passes,
  and the multi-arch manifest step correctly combines both per-arch pushes
  into a single `:VERSION` (and `:latest`) tag. No bugs found in the
  workflow itself. One drive-by fix: `Dockerfile`'s `BUILD_VERSION` default
  (only used for a manual `docker build` with no `--build-arg` — every real
  build, CI or HA's own, always passes it explicitly) was stuck at a stale
  `2.8.1`, now `5.0.0`. Two things worth the user's attention that aren't
  code fixes: (1) the workflow reads its version purely from `config.yaml`,
  not the git release tag — nothing cross-checks that a release's tag name
  actually matches `config.yaml`'s `version:`; (2) whether these published
  images ever get pulled by a real install depends on `config.yaml` having
  a matching `image:` field (currently absent — see the CI-verification
  entry earlier this round) and the GHCR package's visibility being set to
  public, a one-time GitHub web UI step this workflow doesn't (and can't)
  control.
- **Verified tier-1-only operation** (no escalation model configured) both
  by code (`BaseAnalyzer._maybe_escalate`'s very first line is
  `if not response or self._escalation_analyzer is None: return response`
  — a true no-op, no side effects, before touching anything escalation-
  related) and against real historical data: queried the live database for
  `analysis_results` rows with an empty `escalation_provider` and confirmed
  well-formed `is_suspicious`/`confidence`/`summary` values across several
  real clips.
- **Verified optional advanced features degrade cleanly when disabled**:
  `VisionPipeline.process_clip` gates enhanced detection and face
  recognition behind their own config flags (both `False` by default), and
  the heavy per-stage dependencies (`ultralytics`, etc.) are only imported
  inside each stage's actual detection call — never at `VisionPipeline`
  construction time, which happens unconditionally on every startup
  regardless of whether any stage is enabled.

### Improved — smoke-test coverage for the newer tabs

- **`e2e/smoke.mjs` (the script CI's smoke-test job actually runs) already
  derives its tab list from `AppSidebar.vue`'s own `TABS` array, so it was
  already clicking through Vehicles and Biometrics along with everything
  else** — no change needed there. `e2e/verify.mjs` (an ad-hoc dev/AI
  screenshot helper, not run in CI) had a separate, hand-maintained tab
  list that had gone stale from before those two tabs existed; updated to
  match. CI's own endpoint smoke checks already covered
  `/api/ai/faces` (Biometrics) but nothing Vehicles-specific — added
  `/api/vehicle/settings` and `/api/ai/camera-configs` alongside it.

### Fixed — Connected badge stuck until visiting Library or Status

- **The sidebar's Connected/Disconnected badge only ever updated as a side
  effect of Library's or Status's own `/api/stats` polling** — if the app
  opened straight to a different tab (e.g. AI) while the Blink connection
  was still being established, the badge stayed at whatever it started
  as until the user happened to navigate to one of those two tabs, or
  reloaded the page. `AppSidebar.vue` is the one thing that's always
  mounted for the app's whole lifetime, so it now owns a small
  independent poll (every 10s, plus once immediately on mount) of its
  own, matching what the store's own doc comment already claimed
  ("a cross-cutting concern surfaced in the shell, not owned by one tab")
  but the implementation didn't actually do.

### Redesigned — Library storage widget, and a follow-up dark-mode contrast fix

- **The Library tab's storage stat crammed three pieces of information
  into one wrapped label above an oversized (Aura's default 1.25rem)
  progress bar**, reading as cramped and visually heavy against its
  sibling stat cards. Restructured into a small title ("💾 Storage"), a
  prominent used/quota line, a secondary free-space line, and a
  noticeably slimmer 0.4rem bar. Re-confirmed while doing this that the
  bar's percentage was already quota-based (`used_bytes / quota_bytes`),
  not total-disk-based — no calculation change needed, just the layout.
  Text contrast improved along the way: the free-space line now uses
  `var(--text-dim)` instead of `var(--muted)`, which read as too low-
  contrast at this size.
- **Found and fixed a second, related dark-mode contrast bug while
  investigating a report about dropdown option text being hard to
  read**: `Select`'s dropdown *panel* background was already fixed
  earlier this round (`overlay.select.*`), but the individual *option
  row text* is a separate token section (`option.color`, referencing
  `{list.option.color}`) that hadn't been re-declared under an explicit
  `colorScheme.light`/`dark` split — same root cause as every other
  Aura dark-mode fix this release (a flat component-level token only
  ever evaluated once, under `:root`, in the light scheme), just a
  different field within the same component than what was fixed before.
  Option text was landing at its light-mode color, unreadably dim
  against the now-correctly-dark panel.

### Changed — `download_thumbnails` now defaults to on

- **`download_thumbnails` defaulted to `false`, but the Vehicles tab's
  car-zone picker (both browsing clips and drawing the zone) and the
  Biometrics tab's clip-browsing strip both display a clip's thumbnail
  directly** — without one, they show a broken image with no way to
  pick a clip at all. (Biometrics' actual frame-extraction-for-
  enrollment step is unaffected either way — it pulls frames from the
  video file on demand, per `/api/clips/{id}/frames` — but the strip you
  use to *choose* a clip in the first place still needs the thumbnail.)
  Now defaults to `true` so both tabs work without a manual settings
  change first; `config.yaml`'s description text (shown by Supervisor
  next to the toggle) explains why. Still fully toggleable off for
  anyone who doesn't use either tab and wants to save the disk/bandwidth.

### Added — 👤 face-recognized badge on clip thumbnails

- **New `face_recognized` field on `/api/clips`, and a 👤 badge on the
  clip's thumbnail in the Library grid, when that clip's most recent
  analysis had an approved household member recognized (the same
  face-bypass that clears the suspicious flag)** — previously the only
  way to confirm the bypass had actually fired for a clip was to open
  the Biometrics tab's activity card or check the clip's own AI panel;
  now it's visible at a glance across the whole grid, same as the ★
  starred and 🔔 notified badges. Same "latest analysis wins" scoping as
  the notified badge (`get_clips`'s existing pattern, mirrored for this
  field) — a clip that no longer bypasses after a later re-analysis
  doesn't keep showing the badge forever. Placed just left of the
  selection checkbox rather than overlapping it — that checkbox is
  always present in the grid's top-right corner, not just during
  bulk-select, so it wasn't actually free space.

### Added — biometric accuracy feedback (report a wrong or missed face match)

- **New "Wrong match" / "Report a missed face match" buttons on a clip's AI
  panel, alongside the existing correct/incorrect suspicious-verdict
  feedback** — distinct from that existing feedback (which is about
  whether the suspicious flag itself was right), this is specifically
  about whether face *recognition* got it right. A clip where the
  face-bypass fired shows "Wrong match" (the wrong person was recognized,
  or the bypass shouldn't have applied); a clip where it didn't fire shows
  "Report a missed face match" (an enrolled person was actually present
  but wasn't recognized). Backed by a new `face_recognition_feedback`
  table and `GET`/`POST /api/ai/faces/feedback` endpoints, separate from
  the existing `analysis_feedback` table used for suspicious-verdict
  corrections.
- **Deliberately a pure audit trail, not wired to any automatic threshold
  adjustment** — unlike the suspicious-flag confidence threshold (which
  can only ever get *more* conservative from feedback, see
  `get_effective_confidence_threshold`), automatically loosening
  face-match tolerance from a handful of reports risks the opposite
  mistake: causing the false bypass the safety design explicitly warns
  against (see this repo's CLAUDE.md and `analyzer.py`'s
  `_face_bypass_applies` docstring — a false bypass is a missed genuine
  intrusion, not a cosmetic bug). This data is surfaced for a human to
  review and act on (e.g. re-enrolling someone with clearer reference
  photos), not consumed automatically.
- The Biometrics tab's **Face-bypass activity** card now also lists recent
  reports (type, camera, and time) under a new "🚩 Reported accuracy
  issues" section, so filing a report has a visible place to land instead
  of disappearing into the database.

### Verified — aarch64 release build and runtime behavior

- **`build.yaml`'s aarch64 leg builds and publishes correctly as-is —
  confirmed against this repo's actual GitHub Actions history**, not just
  local reasoning. (An earlier pass through this file briefly added a
  `docker/setup-qemu-action` step in the belief that Buildx can't cross-
  build for a foreign platform without it; that step was reverted after
  checking real run logs — see below.) `docker/build-push-action`'s
  Buildx `docker-container` driver (`moby/buildkit`) carries its own
  build-time multi-platform emulation and has successfully built and
  pushed the `linux/arm64` image for every tagged release back through
  v4.0.2 and earlier, all without a QEMU-setup step. `setup-qemu-action`
  registers emulation for *running* a foreign-platform container
  (`docker run --platform ...`) at the kernel's `binfmt_misc` level — a
  different mechanism from Buildx's own build-time execution, and not
  needed for this workflow, which only ever builds and pushes, never runs
  a foreign-arch container itself.
- **Verified the actual dependency set installs and runs correctly on
  aarch64**: ran a full real (QEMU-emulated) build of this add-on's
  Dockerfile for `linux/arm64` end to end — apt packages,
  `requirements.txt`, and the full optional computer-vision stack
  (`torch`/`torchvision` from PyTorch's CPU wheel index, `ultralytics`,
  `lap`, `opencv-python-headless`, `transformers`, `facenet-pytorch`, and
  `moondream`/`kestrel`) all installed successfully with real prebuilt
  aarch64 wheels — no source compilation, no missing distributions. Then
  actually **ran** the built aarch64 image (not just built it, this time
  via a separately-registered QEMU handler at the container-run level,
  the same mechanism `setup-qemu-action` provides): PostgreSQL 17
  initialized and started correctly on `aarch64-unknown-linux-gnu`, the
  Python app booted, the media server bound to its port and answered
  `/health`, `/`, and `/api/stats` correctly, and a deliberately-invalid
  Blink login was rejected with the same clean error handling (no
  crash-loop) as on amd64.
- No architecture-specific code paths, hardcoded CUDA device selection,
  or arch-conditional file paths were found anywhere in the Python
  backend, rootfs service scripts, or `apparmor.txt` — the one existing
  `platform.machine()` reference (`media_server.py`'s Moondream
  install-status message) is unreachable dead code left over from before
  4.1.0's Debian base-image switch (`_moondream_arch_supported()` always
  returns `True` now) and reflects no live bug.
- On real aarch64 Home Assistant OS hardware (unlike this session's
  amd64 devcontainer), the add-on builds natively with no emulation
  involved at all regardless of the above — `config.yaml` has no
  `image:` field yet, so Supervisor always builds locally rather than
  pulling a prebuilt image (see the earlier "release build/publish
  workflow" review).

### Fixed — tag input, tag filter staleness, and accidental-removal protection

- **Adding a tag with spaces (e.g. "Test tag") silently dropped the
  space** instead of preserving a word boundary (`onTagInputKeydown`'s
  sanitizer stripped anything outside `[a-z0-9_-]` with no substitution
  step first) — "Test tag" became "testtag". Spaces are now converted to
  a single dash before the character filter runs, so "Test tag" becomes
  "test-tag"; multiple/repeated spaces collapse to one dash.
- **A newly-added or just-removed tag didn't appear/disappear from the
  Library tab's tag filter dropdown until a manual page reload.**
  `LibraryPage.vue`'s tag list was fetched once behind a `tagsLoaded`
  guard and never invalidated; `ClipModal.vue`'s tag save never signaled
  anything back to the Library page. Removed the one-time-load guard
  (folded `loadTags()` into the existing `loadAll()`, which the page
  already re-runs on the shared refresh signal) and had `saveTags()`
  bump that shared signal after every add/remove, matching the pattern
  already used for AI feedback (`ClipAiPanel.vue`) — no full-page reload
  needed for either direction.
- **Added a confirmation dialog before removing a tag** (`useConfirm()`,
  the same composable already used for clip deletion and removing an
  enrolled face) — the × was previously a single accidental click away
  from silently removing a tag.

### Verified — thumbnail dependency claim, filter dropdown contrast, and the face-bypass activity card

- **Re-confirmed, against current source, that `VehicleZonePicker.vue`
  is fully `download_thumbnails`-dependent** (both its clip-browsing
  strip and the actual zone-drawing canvas image use `clipThumbUrl`),
  **while `EnrollFromClipPicker.vue` only needs thumbnails for its
  browsing strip** — the actual face-picking step calls a separate
  on-demand endpoint (`GET /api/clips/{id}/frames`) that runs `ffmpeg`
  directly against the clip file, independent of `download_thumbnails`.
  No change from the earlier statement of this — re-verified line by
  line rather than re-asserted from memory.
- **Filter dropdown text contrast in dark mode, checked live in a real
  browser (Playwright) against the running add-on**: every option in
  the Library tab's date-range/source/tag/sort filters, and the
  Biometrics tab's "Show clips from" lookback filter, renders unselected
  options in solid white and the selected option in a tinted purple
  highlight — the fix already shipped earlier in this branch. A reported
  screenshot showing washed-out grey text on these same dropdowns
  reflected a build from before this session's latest redeploy, not the
  current code.
- **The Biometrics tab's Face-bypass activity card is present and wired
  correctly** — it's just showing its empty state, confirmed against the
  live database (0 of 41 analyses this session have `face_bypass_applied
  = true`). This is plausible rather than broken: the bypass only has
  something to clear when the AI's own raw judgment first flags a clip
  suspicious, and re-analyzing recent Front Door clips (including the
  one clip from earlier this session that *was* flagged suspicious) shows
  the AI already judging them non-suspicious on its own — leaving nothing
  for the bypass to override. No evidence of a bug in the bypass logic
  itself was found; if the user wants to force a concrete live example
  from this exact account, that's a further, separate investigation.

### Fixed — AI analysis startup log always showed `model=(auto)` for non-Ollama providers

- **`  AI analysis    : on (provider=..., model=...)` hardcoded `ollama_model`
  regardless of `ai_provider`**, so any non-Ollama provider (openai,
  anthropic, moondream_cloud, ...) always logged `model=(auto)` even with a
  real model configured — found live, testing a real OpenAI setup that had
  `openai_model="gpt-5.4-nano"` explicitly set. `_finish_startup` now maps
  each provider to its own configured model field, matching
  `create_analyzer()`'s own provider dispatch. Covered by two new tests
  (openai and anthropic, to confirm the fix is provider-aware and not just
  an openai-specific patch).

### Added — dedicated Enable Tier-2 Escalation toggle; fixed `ai_escalation_provider` never appearing in Configuration

- **Real, user-facing lockout bug found live-testing this round**:
  `ai_escalation_provider`'s dropdown never appeared in HA Supervisor's
  Configuration tab on a fresh install. Root cause confirmed by direct
  testing against a live Supervisor instance (schema, validation, and
  persistence all worked correctly via the Supervisor API) — the field was
  deliberately optional with no default, to avoid a startup-validation
  failure a stored `""` causes for an optional enum, but HA Supervisor's
  Configuration UI never renders a row for an optional select field that
  has no value in options.json. Every fresh install starts in exactly that
  state, so no one could ever turn escalation on through the UI alone.
- **Fixed properly rather than patched around**: added a new **Enable
  Tier-2 Escalation** toggle (`ai_escalation_enabled`, off by default) as
  the real on/off switch. `ai_escalation_provider` is now a required field
  with a real default (`"ollama"`) — always has a concrete value for its
  dropdown to show — and is only consulted when the toggle is on;
  `_resolve_ai_escalation()` forces it back to disabled regardless of
  whatever provider is selected when the toggle is off. The existing
  `openai_escalation_model` legacy-migration path (for installs from before
  two-tier escalation existed) now also implicitly turns the new toggle on,
  so upgrading installs relying on it keep working unchanged.
- **Verified all downstream consumers needed zero changes** — `create_analyzer()`'s
  escalation wiring, `media_server.py`'s status API, and the AI tab's tier-2
  display all key off the already-resolved provider string, which stays the
  empty-string "disabled" contract they already expected.
- **Filled a real test-coverage gap found while auditing this**: no existing
  test combined face-recognition bypass with escalation, despite that being
  a safety-critical interaction (see this file's face-bypass section).
  Added coverage confirming the bypass correctly overrides an *escalated*
  (tier-2) suspicious verdict when every face in the clip is an approved
  household member, and that the adversarial "an approved member and a
  stranger both present" case still stays suspicious through the
  escalation path too — the bypass must never regress here, escalated or
  not.
- Added missing translations for `ai_escalation_provider`, `ai_escalation_model`,
  `ai_escalation_enabled`, `ai_prompt_debug_enabled`, and
  `moondream_finetune_model` — all previously rendered as raw snake_case
  option names with no description in the Configuration tab. Removed the
  stale `openai_escalation_model` translation entry left over from when
  that option itself was already removed from `config.yaml`'s schema in an
  earlier round.

### Added — automatic CPU-compatibility guard for the computer-vision pipeline

- **Real risk found researching aarch64/Raspberry Pi deployment**: PyTorch's
  official ARM builds assume the CPU supports the ARMv8.1 LSE atomic
  instructions. Raspberry Pi 4 and older boards (Cortex-A72 and earlier)
  don't have them, and this has caused long-standing, still-unresolved
  upstream `illegal instruction` crashes across many PyTorch versions
  (e.g. [pytorch/pytorch#176993](https://github.com/pytorch/pytorch/issues/176993)).
  Critically, this is a hardware-level signal (SIGILL), not a Python
  exception — nothing in this add-on's existing "report unavailable rather
  than raise" pattern for missing dependencies could have caught it, since
  that pattern only guards against `ImportError`, and the crash happens
  *during* the import itself. Raspberry Pi 5's Cortex-A76 is unaffected.
- `vision.py` now checks CPU compatibility (reading `/proc/cpuinfo` for the
  `atomics` feature flag, always true on non-ARM) *before* every
  torch-dependent stage's import — object detection, depth estimation,
  contact segmentation, and local face recognition — via a new
  `torch_cpu_compatible()` check and a dedicated `CPUIncompatibleError`
  raised early enough to prevent the risky import from ever executing.
  Each stage reports itself unavailable (a clean warning, no crash) exactly
  like the existing missing-package case, distinct from an unrelated
  `RuntimeError` during model loading so that failure mode keeps its own
  full-traceback logging. `is_face_recognition_available()` — already
  surfaced to the web UI and gating the face-enrollment endpoint — now
  factors this in too, and the general AI status API exposes a new
  `torch_cpu_compatible` field for the frontend to use going forward.
- Updated README.md and DOCS.md to describe this as automatic protection
  rather than a "don't enable this" warning users would have to remember.
- **Biometrics nav tab now hides itself** when face recognition is
  unavailable (incompatible CPU or missing dependencies) rather than
  sending users into a tab where every action would fail — new
  `useCapabilitiesStore`, checked once by `AppSidebar` via the existing
  `GET /api/ai/faces` `available` field. Verified the **Vehicles** tab
  (including the car-zone rectangle picker) needs no equivalent change —
  it's built entirely on frame-diffing and JSON storage, no PyTorch
  dependency at all, so it already works identically regardless of CPU
  compatibility.
- **CI now builds and smoke-tests on real aarch64, not just amd64** —
  `build` and `smoke-test` in `ci.yaml` are now a 2-way matrix using
  GitHub's native arm64-hosted runners (`ubuntu-24.04-arm`, free for public
  repos), so both jobs run natively on each architecture with no QEMU
  involved for either building or running. This is what actually would
  have caught the Pi 4-class illegal-instruction risk in CI going forward,
  rather than relying on this round's one-off manual verification.

### Added — persisted vehicle-zone reference image, Clear confirmation, and freeform (lasso) zone drawing

- **The car-zone picker's reference frame is now persisted at save time**,
  instead of always showing whichever clip happens to be newest whenever
  the Vehicles tab is revisited. Saving a zone captures a still snapshot of
  the exact frame it was drawn on (served from a new
  `/data/vehicle_zone_snapshots/<camera>.jpg`, one per camera) and shows
  that frozen image with the zone overlaid from then on — so something
  that shows up in a *later* clip (another car, a person) never visually
  overlaps a zone that was set before it arrived, even though the
  underlying saved zone data was never actually affected by this in the
  first place.
- The picker is now a **preview/edit** flow rather than always-interactive:
  preview shows the persisted snapshot + zone (read-only) with **Edit
  zone**/**Clear zone** actions; edit shows the interactive thumb-strip +
  drawing canvas, entered explicitly, with nothing persisted until **Save
  zone** is clicked (drawing a rectangle no longer silently auto-commits on
  every drag release the way it used to).
- **Clear zone** now asks for confirmation (the existing app-wide confirm
  dialog) before removing a saved zone and its reference image, landing on
  a clear empty state ("No vehicle selected. Select your vehicle in a
  frame below and click save to set a vehicle.") rather than an ambiguous
  blank picker.
- **New freeform ("lasso") drawing mode**, alongside the existing
  rectangle tool, via a PrimeVue `SelectButton` mode switch — click, hold,
  and trace an outline around the vehicle; releasing the pointer anywhere
  auto-closes the shape back to the start point, matching a real paint
  app's lasso tool rather than requiring a precise manual trace back to
  where you started. Useful for a vehicle a rectangle would necessarily
  over-include a lot around (parked at an angle, boxed in by neighbors).
- `car_zone` is now a shape-discriminated value (`{"shape": "rect", ...}`
  or `{"shape": "polygon", "points": [...]}`) end to end —
  `_normalize_car_zone` (backend validation), the frontend `CarZone` type,
  and `_zone_motion_fraction`'s AI-prompt "zone motion" signal (true
  point-in-polygon matching for freeform zones, not just a bounding-box
  approximation) all understand both shapes. Zones saved before this
  feature existed have no `shape` key at all and are treated as
  rectangles — no data migration needed. The Moondream fallback proximity
  hint (used when a clip's own car detection finds nothing) uses a new
  `_car_zone_bbox` helper to reduce either shape to a plain bounding box,
  since that one code path is already just an approximation, not exact
  geometry.
- New dedicated endpoints — `PUT`/`DELETE /api/vehicle/zone/{camera}`,
  `GET /api/vehicle/zone-snapshot/{camera}` — so saving or clearing a zone
  takes effect immediately, the same way the rest of the Vehicles tab's
  camera settings already do, rather than staying implicit in the
  page-level "Save Camera Settings" batch action (which still round-trips
  `car_zone` unchanged, so nothing about that existing flow broke). Saving
  a zone now also force-sets `is_car_camera: true` on that camera's config,
  since the picker is only reachable once that flag is on but it's
  normally only persisted by the separate batch save — without this, a
  zone saved before ever clicking that batch save would have silently had
  no effect.

### Testing — coverage pushed further toward 100%

- Backend now at 99.96% (`analyzer.py`/`database.py` each have exactly one
  remaining line, both confirmed structurally unreachable rather than
  untested: `_clean_summary`'s dedup loop can't produce an empty split
  segment once `text.strip()` has already run, and `get_feedback_stats`'s
  `not row` guard can't fire because a bare aggregate query with no
  `GROUP BY` always returns exactly one row in PostgreSQL, even over zero
  matching rows). Closed real gaps along the way, including a genuine
  async double-checked-locking race in `MoondreamLocalAnalyzer._ensure_model`
  (a second caller blocked on the load lock must see the model already
  ready once it acquires it, not reload it) and several `self._pool is
  None` "not connected yet" guards in `database.py` that had no direct
  test.
- Frontend now at 99.16% statements / 99.84% lines (up from 98.69% /
  99.47%), including closing every reachable gap the new vehicle-zone-picker
  code introduced. Remaining gaps are almost entirely branch-only (both
  sides of a conditional are already exercised by different tests; V8's
  branch counter just wants every logical-operator permutation individually)
  spread thinly across many files — chasing those further has real
  diminishing returns against the 80% CI gate both suites already clear
  comfortably.

### Testing — CI smoke test now verifies real tab content, not just clicks

- `e2e/smoke.mjs` previously clicked through every nav tab and only checked
  for console/page errors — a tab stuck on its loading spinner forever, or
  one that silently rendered nothing, passed the smoke test as long as
  nothing *threw*. It now waits (with a real, failing timeout, not a fixed
  sleep) for a tab-specific piece of text that only appears once that
  page's own component has actually mounted and its data fetch has
  resolved into its real UI — e.g. Library's "No clips found" empty state,
  the AI tab's "AI Analysis Not Configured" card, Vehicles' "No cameras
  found" message — scoped to that tab's own `#page-<name>` container so it
  can't accidentally match a different, inactive tab's still-mounted (but
  CSS-hidden) DOM. Also confirms each tab's loading spinner is actually
  gone once its content renders, catching a stuck/partial render that a
  content-only check would miss. Verified against a real locally-built
  image before landing this — every assertion passed on the first run.
- `scripts/smoke-test.sh`'s curl/jq endpoint checks had drifted out of sync
  with `ci.yaml`'s inline copy (missing the `/api/vehicle/settings` and
  `/api/ai/camera-configs` checks CI already had) despite both claiming to
  be "one source of truth" — resynced.

### Added — new CI job installs the add-on through a real HA Supervisor instance

- New `supervisor-install-test` job in `ci.yaml`, independent of and
  running in parallel with `build`/`smoke-test`. Where the existing
  smoke-test boots the add-on via a bare `docker run` (fast, but bypasses
  Supervisor entirely), this job runs the same `ghcr.io/home-assistant/
  devcontainer:5-apps` Supervisor-in-Docker environment this add-on has
  been manually verified against all through development: bootstraps a
  real Supervisor, copies the checked-out source into its local-apps
  directory, and lets Supervisor itself discover, build, and install the
  add-on from source — the same path a real HAOS install takes, since
  `config.yaml` has no `image:` field. Catches the class of bug a bare
  container can't see at all: config.yaml schema validation, AppArmor
  profile registration, and whatever the generated Configuration tab
  actually renders — not hypothetical, this is exactly the shape of bug an
  earlier round of this same testing session found by hand (an
  optional-select schema quirk that permanently hid a Configuration field
  in the real Supervisor UI while every container-level check stayed
  green).
- Every command in the new job was verified against a real, disposable
  Supervisor instance before landing (not just written from documentation)
  — including confirming the actual CLI verb for a *fresh* local-add-on
  install (`ha refresh-updates` to make Supervisor discover it, then
  `ha apps install`, which does not auto-start — a separate `ha apps
  start` is required), which this project had never exercised before
  (every prior manual round only ever rebuilt an add-on already installed
  from an earlier session). A real from-scratch build (no Docker layer
  cache at all, full CV-pipeline dependencies included) took about 6.5
  minutes; the job's 20-minute timeout leaves comfortable headroom above
  that plus Supervisor's own bootstrap.
- Found one real, pre-existing issue while verifying this: Supervisor logs
  `App local_blink_clip_downloader uses build.yaml which is deprecated.
  Move build parameters into the Dockerfile directly` on every install —
  not fixed here (out of scope for a CI-only change), flagged for a
  follow-up.
- The job's first real runs (both on GitHub Actions and under local `act`)
  failed before ever reaching the add-on itself, exposing three bugs the
  earlier by-hand command verification hadn't caught because it never ran
  the assembled script back-to-back on a cold environment:
  - The devcontainer and its three volumes were named identically to this
    project's own long-running local Supervisor dev environment
    (`supervisor-mnt`/`supervisor-docker-lib`/`supervisor-containerd-lib`).
    On a machine where that dev environment is already running, the job's
    `docker run` silently attached to those in-use volumes instead of
    getting fresh ones, and its cleanup step could have removed them out
    from under the dev environment. Renamed to a `ci-supervisor-*` prefix,
    with defensive pre-removal before creating them, so the job is safe to
    run repeatedly alongside that dev environment without ever touching it.
  - `supervisor_run` is started via a detached `docker exec -d` so the step
    can return immediately, but that means its stdout/stderr weren't the
    container's own entrypoint output — `docker logs` on failure showed
    nothing useful. Redirected to a file inside the container that the
    failure branch now dumps.
  - Two separate readiness races: the job could invoke `supervisor_run`
    before the container's own nested Docker daemon had finished starting,
    and — less obviously — `hassio_cli` existing is not the same as
    Supervisor's own internal state machine reaching `running`; commands
    issued in between fail with `System is not ready with state: setup`.
    Both are now polled for explicitly before moving on. The second poll
    initially looked broken even after this fix (a real `act` run failed
    in ~30s, far short of its own timeout) — the actual bug was one level
    down: `ha info` itself exits non-zero while not ready, and capturing
    it into a variable first (`state_line=$(...)`) before testing it is an
    ordinary assignment statement, not the direct condition of an `if`, so
    it wasn't exempt from the workflow runner's `bash -e` and killed the
    step on the very first "not ready" check instead of retrying.
  - Verified with a full local `act` run reaching `Job succeeded`
    end-to-end: Supervisor bootstrap, add-on discovery, a from-scratch
    install, start, and the media-server health check all passed.
  - That local pass didn't catch everything: the same fixes still failed
    on a real GitHub Actions run, one step later this time — the add-on
    itself reached Supervisor's own `state: started` promptly, but the
    following health-check step exhausted a 10-attempt/30s budget with
    *every* attempt failing outright (not "succeeded on a late attempt").
    Root cause: Supervisor's "started" bookkeeping only means the
    container process was launched, not that the app inside has finished
    booting — this add-on's entrypoint initializes a brand new PostgreSQL
    17 data directory from scratch before the Python app can even connect,
    let alone bind its port, and a real GitHub-hosted runner is slower and
    more contended than the local machine this was developed against
    (where the same check had passed in well under a second). Both the
    add-on-start check and the health-check loop are now more generous,
    and re-verified via another full local `act` run — which itself this
    time took over twice as long to reach `state: running` as the previous
    local run (system load varies run to run), a real illustration of why
    a tight, "worked on my machine" timeout isn't a safe bet for a shared
    CI runner.
  - A third real GitHub Actions run, after that timing fix landed, failed
    differently again: the media-server health check exhausted its full
    (now 40-attempt/120s) budget with *every single attempt* failing, not
    a late-attempt near-miss — ruling out "just needs more time" entirely.
    The dumped `hassio_supervisor` log (not the add-on's own log) showed
    the real cause: a wall of `s6-ipcserver-socketbinder: fatal: unable to
    create socket: Permission denied`, an internal control socket
    Supervisor's own container was stuck permanently retrying and never
    winning. Root cause: GitHub's Ubuntu runner images run with AppArmor
    active by default, unlike the host this job was developed and locally
    verified against via `act` (`/sys/module/apparmor/parameters/enabled`
    reads `N` there — the kernel has no AppArmor enforcement to trigger in
    the first place). `--privileged` on this job's own outer
    `ha-supervisor-ci` container doesn't make its *inner* dockerd's own
    default container security profile unconfined for the containers *it*
    launches (`hassio_supervisor`, two levels of nesting deep) — on a host
    where AppArmor is actually enforcing, that inner container hit a
    real confinement conflict. This is an acknowledged, known class of
    issue for nested/privileged containers on GitHub-hosted runners
    specifically (`actions/runner-images#10015`: "apparmor should be
    disabled by default on Ubuntu" — these are single-job ephemeral VMs
    with full root access already, so AppArmor there has no real security
    benefit, only the cost of exactly this kind of failure). Added a
    GitHub-Actions-only step (`aa-teardown`, falling back to `systemctl
    stop apparmor`) immediately after checkout to unload it before the
    Supervisor devcontainer starts. **Could not be verified locally** —
    the whole point of the fix is a host difference `act`/this dev
    machine structurally cannot reproduce (confirmed: the new step
    correctly no-ops there, and the rest of the job still passes) — this
    one needs a real GitHub Actions run to confirm either way.
  - **That AppArmor fix did not work.** A real GitHub Actions run showed
    the new `aa-teardown` step executing successfully ("Unloading AppArmor
    profiles") and the exact same `s6-ipcserver-socketbinder: Permission
    denied` wall still appearing — direct evidence AppArmor enforcement
    wasn't the (whole) cause, since tearing it down host-wide before the
    nested container even exists should have prevented it entirely if it
    were. Re-reading the fuller log changed the diagnosis in a second way
    too: Supervisor's own bookkeeping (`ha apps info` → `state: started`)
    reported success even though `docker logs
    addon_local_blink_clip_downloader` came back **completely empty** —
    not slow to populate, empty, meaning the container never actually ran
    at all. That means the socket errors were the real blocker after all,
    just not for the reason first suspected. Root cause, on a second,
    more targeted search: Docker 20.10+ defaults new containers to a
    *private* cgroup namespace on a cgroup v2 host, which breaks nested
    Docker-in-Docker tooling like this whose inner dockerd needs to
    manage its own containers' cgroups the way a *host* cgroup namespace
    allows — `--privileged` alone does not change this. Confirmed this
    dev machine's own WSL2 Docker already behaves like `--cgroupns=host`
    by default regardless of flags (a fresh container's `/proc/self/cgroup`
    shows a flat `0::/`, not the nested `0::/docker/<id>` path a real
    private cgroup namespace produces) — direct evidence for *why* this
    class of bug specifically cannot reproduce locally on this machine,
    on top of the general "GitHub's runner differs from this dev
    machine" pattern the AppArmor entry above already covers. Added
    `--cgroupns=host` to the outer `ha-supervisor-ci` container's
    `docker run`, unconditionally (harmless on a host where it isn't
    needed, unlike the AppArmor step there's no reason to gate it behind
    `!env.ACT`). Sanity-checked locally (still passes), but — same
    caveat as the AppArmor attempt — the actual fix can only be confirmed
    by a real GitHub Actions run.
  - **That cgroup fix didn't resolve it either** — a real GitHub Actions
    run showed the exact same `s6-ipcserver-socketbinder: Permission
    denied` wall, unchanged. Found the actual missing piece by reading the
    [home-assistant/devcontainer](https://github.com/home-assistant/devcontainer)
    project's own README rather than general Docker/kernel research: this
    devcontainer image has its own internal AppArmor handling, independent
    of anything the outer job does at the runner-host level — "If the host
    kernel supports AppArmor, it is automatically active inside the
    devcontainer for the Supervisor and apps," loading its own
    `hassio-supervisor` profile. The earlier `aa-teardown` step tore down
    AppArmor on the *outer* GitHub runner host before `ha-supervisor-ci`
    even existed, but that doesn't stop the devcontainer's own entrypoint
    from separately detecting kernel-level AppArmor support and re-loading
    its own profile regardless — host-level teardown and the
    devcontainer's own internal activation are independent mechanisms.
    `SUPERVISOR_UNCONFINED=1` is that project's own documented environment
    variable for making the Supervisor container run `apparmor=unconfined`
    instead (normally set via `containerEnv` in a `devcontainer.json`,
    which is just a plain container environment variable, so `-e` on a
    bare `docker run` does the same thing). Added it alongside the
    existing `--cgroupns=host` and `aa-teardown` fixes, all three kept
    together since each targets a distinct, independently-confirmed
    mechanism. Worth noting this may only cover Supervisor's *own*
    confinement — `hassio_supervisor`'s log separately showed
    `[supervisor.host.apparmor] Adding/updating AppArmor profile:
    local_blink_clip_downloader`, a **second**, per-add-on AppArmor
    profile Supervisor generates dynamically from the add-on's own
    `apparmor.txt`, which `SUPERVISOR_UNCONFINED` doesn't obviously
    address — flagged as a likely next thing to investigate if this round
    doesn't fully resolve it either. Sanity-checked locally (still
    passes), same caveat as both previous attempts — only a real GitHub
    Actions run can confirm whether it actually works.
  - **Confirmed: that flagged per-add-on profile was the actual cause all
    along.** A real GitHub Actions run finally produced the *complete*
    diagnostic dump (earlier rounds had been working from a truncated
    view). It showed the socket-permission wall starting the instant
    Supervisor logged `Starting Docker app
    local/amd64-addon-blink_clip_downloader`, interleaved with that
    add-on's own s6-overlay's first-ever boot line (`s6-rc: info: service
    s6rc-oneshot-runner: starting`) — meaning this was **the add-on's own
    container failing to boot**, the whole time, not `hassio_supervisor`
    itself. It only ever *looked* like Supervisor's own problem because
    Supervisor's docker manager attaches to a freshly-started add-on and
    folds its output into `docker logs hassio_supervisor`, while `docker
    logs addon_local_blink_clip_downloader` directly came back empty
    every round (the add-on container's own log capture apparently never
    got far enough to attach before this crashed it). Retroactively,
    every fix so far had been aimed at the wrong container: `aa-teardown`
    and `SUPERVISOR_UNCONFINED` both only affect Supervisor's *own*
    confinement, and `--cgroupns=host` targets the outer job container —
    none of them touch the **separate** AppArmor profile Supervisor
    generates and loads per add-on (`local_blink_clip_downloader` here,
    confirmed via `[supervisor.host.apparmor] Adding/updating AppArmor
    profile: local_blink_clip_downloader` in the log), which is what
    actually confines the add-on's container. There's no documented
    per-add-on equivalent of `SUPERVISOR_UNCONFINED`, and this add-on's
    own `config.yaml` is deliberately *not* being changed to opt out —
    that's a real security boundary for actual end-user installs, not a
    knob worth trading away just to unblock a CI-only nested-container
    artifact. Instead, mask AppArmor's kernel interface (`securityfs` at
    `/sys/kernel/security/apparmor`) from everything inside the outer
    `ha-supervisor-ci` container before Supervisor ever starts (a tmpfs
    mounted over it, only if present), so Supervisor's own
    host-capability detection correctly concludes AppArmor isn't usable
    at all in this environment — uniformly, for itself and for every
    add-on it manages — without touching anything the add-on ships or how
    a real install behaves. Also added `--security-opt apparmor=unconfined`
    explicitly to the outer container (`--privileged` should already
    imply this, but costs nothing to state directly). Kept all of the
    previous fixes in place alongside these two — cumulatively addressing
    every AppArmor/cgroup-namespace mechanism found across this whole
    investigation, not replacing earlier attempts. Sanity-checked locally,
    though this dev machine has no `/sys/kernel/security/apparmor` at all
    to mask in the first place, so — more than any fix so far in this
    thread — only a real GitHub Actions run can actually confirm this one.
  - **That fix worked for the add-on's own boot failure — the
    `s6-ipcserver-socketbinder` wall is gone entirely — but introduced a
    new regression in the process.** Masking only the `apparmor/`
    subdirectory left it existing-but-empty, and Supervisor's own
    plugin-launch code (used for *every* container it starts, not just
    the add-on) separately does `open(/sys/kernel/security/apparmor/
    profiles)` to check whether a specific profile is loaded, hard-erroring
    on a plain "file not found" instead of treating AppArmor-unavailable
    as the graceful fallback — a real run's error, verbatim: `Could not
    check if docker-default AppArmor profile was loaded: open
    /sys/kernel/security/apparmor/profiles: no such file or directory`.
    That blocked *every* plugin container (`hassio_dns`/`hassio_audio`/
    `hassio_multicast`/`hassio_observer`, all stuck in `Created`, never
    started) — worse than the original symptom, since Supervisor never
    even reached `hassio_cli` this time. An empty-but-present `apparmor/`
    directory is an unusual, thinly-tested state; genuinely having no
    AppArmor kernel support at all (the parent securityfs path itself
    absent) is the far more common, robustly-handled real-world case that
    Supervisor's own code is much more likely to have been tested
    against. Changed the mask to cover the *parent* (`/sys/kernel/
    security`) instead of just the `apparmor/` subdirectory, so the whole
    path — and everything under it — genuinely doesn't exist rather than
    existing hollow. Confirmed locally this path is already empty on this
    dev machine (so masking it is a true no-op there, same verification
    limit as the previous attempt) before landing.
  - **That theory was wrong too — proven by the identical error recurring
    byte-for-byte on the next real run.** `open()` raises the same "no
    such file or directory" whether the immediate file or a parent
    directory is missing, so a recurring identical error message doesn't
    distinguish those cases — the real signal was that masking the parent
    made *no observable difference at all*. That means Supervisor's
    plugin-launch code has no graceful fallback for this specific check
    at all (unlike its general AppArmor capability detection elsewhere,
    which does degrade gracefully): it unconditionally tries to open
    exactly `/sys/kernel/security/apparmor/profiles` whenever starting
    any container, and treats any failure to open it as fatal, regardless
    of the reason. The only way to satisfy that is to make the file
    genuinely exist and be readable — empty is fine, since empty
    correctly means "no profiles currently loaded" — not to make the
    surrounding path vanish more thoroughly, which was exactly backwards.
    Reverted to masking just the `apparmor/` subdirectory (which is what
    actually fixed the add-on's own boot failure) and added `touch
    /sys/kernel/security/apparmor/profiles` inside it, so the specific
    `open()` call Supervisor's own error message named succeeds.
  - **That fix worked for its own specific check, and moved the failure
    one level deeper again — which turned out to be the actual dead end.**
    A real run confirmed the "check if loaded" error was gone, replaced
    by a new one: `AppArmor enabled on system but the docker-default
    profile could not be loaded: running '/usr/sbin/apparmor_parser -Kr'
    failed with output: Cache read/write disabled: interface file
    missing.` Every fix up to this point worked by making a userspace
    file *read* succeed (does a path exist; does opening a specific file
    return sensible content) — this one is fundamentally different:
    `apparmor_parser` needs to actually **load a profile into the
    kernel's real AppArmor LSM**, a genuine kernel operation that no
    amount of tmpfs file-stubbing from inside a container can provide,
    since the kernel itself is the only thing that can process it. Nine
    rounds of real GitHub Actions failures (see the full account above)
    fixed every layer that could be faked from userspace; this is the
    layer that can't be. Removed the `supervisor-install-test` job
    entirely rather than continue — the entries above are kept as-is,
    unedited, as a record of what was tried and why, in case a future
    attempt at Supervisor-based CI testing for this add-on wants to pick
    up from here instead of rediscovering the same nine layers.

### Fixed — `build.yaml` deprecation warning

- Supervisor logged `App local_blink_clip_downloader uses build.yaml which
  is deprecated. Move build parameters into the Dockerfile directly` on
  every install (first noticed while verifying the CI job above). As of
  Supervisor 2026.04.0, `BUILD_FROM` is no longer auto-provided from
  `build.yaml`'s per-arch `build_from` mapping; the [official migration
  guide](https://developers.home-assistant.io/blog/2026/04/02/builder-migration/)
  recommends a single hardcoded `FROM` in the Dockerfile instead. Deleted
  `build.yaml` and changed the Dockerfile's `FROM ${BUILD_FROM}` (with a
  per-arch `ARG BUILD_FROM`) to a single `FROM
  ghcr.io/home-assistant/base-debian:trixie` — confirmed via `docker
  buildx imagetools inspect` that this is a real multi-platform manifest
  covering both `linux/amd64` and `linux/arm64` under one tag, not a
  per-arch image, so BuildKit resolves the right platform automatically
  from whatever `--platform`/`platforms` the build is invoked with.
  `BUILD_ARCH` is unaffected (the migration guide keeps it; still used for
  the `io.hass.arch` OCI label) and both this repo's CI workflows already
  drove target architecture via their own `--platform`/`platforms` inputs
  rather than reading `build.yaml`, so `.github/workflows/build.yaml` and
  `ci.yaml`'s `build` job needed only their now-unnecessary `base_image`/
  `build_from` matrix fields and `BUILD_FROM=` build-args removed, no
  structural changes.
- Verified with real, from-scratch builds on both architectures (not just
  reading the manifest) before landing: amd64 built and ran natively;
  aarch64 built and ran under QEMU emulation, including the full add-on
  entrypoint (s6-overlay init, a real PostgreSQL 17 bootstrap, the app
  starting in web-only mode without `/data/options.json`, then a graceful
  shutdown) and confirming every optional computer-vision dependency
  (`torch`, `torchvision`, `ultralytics`, `facenet-pytorch`, `opencv`)
  still imports cleanly on aarch64.

### Verified — final pre-release pass against the real live account

Before this release: a full automated re-run (ruff format/check, pyright,
pytest, eslint, prettier, vue-tsc, vitest) confirmed no regressions from
everything landed this cycle (backend 99.96% coverage, frontend 99.16%
statements, 568 frontend tests), and a real browser testing pass against
the live devcontainer (real Blink account, real OpenAI credentials)
covered every nav tab, the vehicle-zone-picker end to end (viewing an
already-saved zone, entering edit mode, drawing a rectangle, canceling
without saving, and the clear-zone confirmation dialog — all confirmed to
persist nothing unless explicitly saved), a mobile viewport pass (no
horizontal overflow), and dark mode.

- **Added — graceful fallback when a clip's video can't be played.**
  `ClipModal.vue` previously let Video.js's own raw, unstyled "The media
  could not be loaded…" browser error render directly inside the player
  chrome on any playback failure. It now shows the clip's own thumbnail
  with a plain-language message and a "Download instead" link, matching
  the rest of the UI, and resets cleanly when navigating to another clip
  instead of carrying a stale error over. **Important correction to how
  this was found**: initial browser testing this session showed *every*
  clip failing this way, which looked like a serious, widespread codec
  bug — it wasn't. That testing used Playwright's bundled open-source
  Chromium, which (unlike real Chrome, Edge, Safari, or Firefox) lacks
  licensed H.264 decoding by design; re-testing the identical clips,
  through the real app UI, with real Google Chrome confirmed every one
  plays correctly, including the original one that looked broken.
  Verified with `ffprobe` too: the files themselves are standard,
  well-formed H.264 (`ffprobe` reports `probe_score=100`). Kept the
  fallback anyway as a genuine hardening improvement for any real future
  playback failure (a corrupted download, a truly unsupported edge case)
  rather than reverting it — it does not trigger for clips that actually
  play, confirmed via the same real-Chrome re-test.
- **Flagged, not changed**: this file's own `## 5.0.0` section has grown
  very long (180+ subsections) tracking the full development/debugging
  history rather than reading as end-user-facing release notes. Worth a
  developer decision — condense for the actual release announcement, or
  keep as-is and write user-facing notes separately — before publishing,
  not resolved here.

### Fixed — 👤 face-recognized badge almost never showed, even when recognition succeeded

- **Reported against a real clip** (a Front Door recording where the
  household member was looking directly at the camera) as "facial
  recognition doesn't appear to be working." Reproduced with a direct,
  targeted diagnostic rather than reasoning from the code alone: extracted
  the exact frames `analyzer.py` would have sampled from that clip via the
  same `ffmpeg` command it uses, ran the same MTCNN + InceptionResnetV1
  models against them, and compared the result to the person's real
  enrolled embeddings pulled from the live database. Recognition had
  actually succeeded — one sampled frame matched an enrolled embedding at
  0.8075 cosine similarity, comfortably above the 0.75 match threshold.
  The bug was never detection accuracy; it was that the Library's only
  "recognized" signal (`face_recognized` on `GET /api/clips`) was derived
  from `face_bypass_applied`, which only ever gets set when a clip is
  *also* suspicious (see `_face_bypass_applies`, gated behind
  `if is_suspicious and ...`). The ordinary case — a household member's
  own routine visit, which the AI never called suspicious in the first
  place — never reaches that gate at all, so the badge essentially never
  had a chance to show for the case it exists to cover.
  Fixed by adding a new field, `approved_faces_seen`, computed from the
  exact same all-or-nothing recognition condition `_face_bypass_applies`
  already checks (at least one approved match, zero unrecognized or
  unapproved faces anywhere in the clip's sampled frames) but recorded
  unconditionally rather than only when the bypass fires. `get_clips`'
  `face_recognized` now reads this new field instead of
  `face_bypass_applied`. The safety-critical bypass logic itself —
  `_face_bypass_applies`, and the suspicious-flag clearing it gates — is
  untouched; `approved_faces_seen` is purely an additional, informational
  read of the same already-computed result. The Biometrics tab's bypass
  audit card (`get_face_bypass_stats`) also keeps querying
  `face_bypass_applied` directly, so it still reports only genuine
  suspicious-flag-clearing events, not every routine recognized visit.
  New `analysis_results.approved_faces_seen` column via a migration
  (existing rows default `FALSE` until their next re-analysis).
- **Second, deeper bug found re-testing the same clip live**: re-analyzing
  the exact reported clip after the fix above still returned
  `approved_faces_seen: false`. Diagnosed directly against the real
  pipeline (not a re-implementation): `extract_frames()` pulls a generously
  oversampled raw pool (14 frames for this clip), but
  `_downselect_frames()` immediately trims that down to just the handful
  actually sent to the AI (5 by default), chosen by *motion* — entry frame,
  peak-motion frame, exit frame, spread across the timeline. Face
  recognition was running against that already-trimmed set, not the raw
  pool. A person standing still to look directly at the camera is exactly
  a *low*-motion moment, so this clip's one clean, front-on, high-confidence
  frame (MTCNN detection probability 0.9999) was consistently the frame
  motion-scoring dropped — confirmed by literally calling the real
  `_downselect_frames()` against the real raw pool and checking whether
  that frame's index survived (it didn't). Fixed by threading the raw,
  pre-down-selection pool through to face recognition specifically
  (`analyzer.py`'s new `_apply_vision_pipeline(..., raw_frames=...)` /
  `vision.py`'s new `VisionPipeline.process_clip(..., face_recognition_frames=...)`
  parameters), while every other stage — object detection, depth, contact,
  and what actually gets sent to the AI model — keeps using the same
  down-selected set as before, unchanged. This is a strict widening of the
  data face recognition gets to look at against the same, unmodified
  matching logic; it cannot make a real stranger *less* likely to be
  caught, only make a real household member *more* likely to be found.
- **Flagged, not changed — a third, deeper layer under the two fixes
  above.** Re-running the real `FaceRecognizer.recognize()` against the
  widened raw pool for this same clip does now find the approved match
  (`approved_names=["Brian"]`) — but `unrecognized_present` is *also* still
  `True`, so `_face_bypass_applies`'s all-or-nothing condition still isn't
  met and `approved_faces_seen` stays `False` for this specific clip.
  Root cause: `recognize()` scores every detected face independently, and
  as the same real person walks toward a camera their face is naturally
  captured at a range of quality — a few frames of this clip detected a
  face that scored well below the 0.75 match threshold (similarity
  0.27-0.43) against the enrolled reference photos, most likely motion
  blur or an off angle mid-stride, not a second person. The current logic
  has no way to distinguish "the same approved person at a bad angle"
  from "an actual stranger" — it treats any non-matching detection as
  the latter, by design (`_face_bypass_applies`'s docstring: "a single
  stranger... must still allow the clip to be flagged; this is a hard
  safety requirement, not a convenience default, so do not loosen this
  condition without equally strong justification"). Deliberately **not**
  changed here: distinguishing the two cases correctly needs real
  cross-frame identity tracking (e.g. clustering a low-confidence
  detection with a high-confidence approved match in an adjacent frame by
  spatial continuity) — meaningfully more surface area in exactly the code
  this repo's own CLAUDE.md singles out as safety-critical, and a genuine
  false-negative-rate trade-off on a security feature that deserves a
  deliberate decision rather than a same-session judgment call. Net effect
  today: recognition is now substantially more likely to succeed than
  before this round of fixes (any clip where the person is clearly visible
  in *any* extracted frame, without a lower-quality detection elsewhere,
  now works), but a clip where the same person is also caught at a poor
  angle elsewhere can still fail to show the badge / fire the bypass —
  the system stays conservative (keeps the suspicious flag, if any) rather
  than risking a false clear.

### Added — recognized clips name the household member instead of "a person"

- **AI analysis summaries now name an approved household member whenever
  one was recognized, even on an already-not-suspicious clip** — "Brian
  walked up the driveway" instead of "A person walked up the driveway".
  Previously `_personalize_summary` only ran inside the safety-bypass
  branch (`if is_suspicious and bypass_condition_met`), so a clip the AI
  never called suspicious in the first place — the overwhelmingly common
  case — kept the generic wording despite recognition having succeeded.
  Restructured `_analyze_clip_locked` so personalization runs whenever the
  same all-or-nothing recognition condition is met, independent of
  `is_suspicious`; clearing the suspicious flag itself (`face_bypass_applied`,
  the actual safety bypass) stays exactly as gated as before. No change to
  `_face_bypass_applies` or any safety-critical logic — this only affects
  which text a summary the AI already wrote gets rewritten with, entirely
  locally, same as the existing bypass-path personalization always did.
- **New 👤 Recognized stat** on the Library's stats row, alongside Today/
  This week/Total/★ Starred — a live count of non-archived clips whose
  latest analysis has `approved_faces_seen`, same semantics and latest-row
  scoping as the `face_recognized` column `get_clips` already returns.
- **Face-recognized badge moved to the thumbnail's bottom-right corner**,
  now the only badge there — previously top-right, squeezed to the left of
  the always-present selection checkbox. Also removed the separate
  duration-pill overlay that used to occupy that corner (duration remains
  shown as text in the info row below the thumbnail, where it was already
  duplicated) so the corner is unambiguously the face badge's alone. Every
  corner is now single-purpose: ★ star top-left, 🔔 notified bottom-left,
  👤 face-recognized bottom-right, selection checkbox top-right — any
  combination of star/notified/face can show simultaneously without ever
  competing for the same spot.

### Fixed — Codecov patch-coverage gaps from the 5.0.0 PR

- Closed all four lines Codecov's patch-coverage check flagged on the
  actual 5.0.0 pull request (`vision.py` 2 partial branches, `database.py`
  1 partial branch, `downloader.py` 1 partial branch) — confirmed the exact
  lines by running the same `pytest --cov-branch` CI uses locally and
  cross-referencing against the PR's real diff (`git merge-base` against
  `upstream/main`, which is pinned at 4.0.2), rather than guessing from
  file-level percentages alone. `downloader.py` had six other long-standing
  partial branches from well before this PR's base commit — left alone,
  since only the one from a July 13 commit (atomic local-storage downloads)
  was actually part of this patch. Added targeted tests for each: an
  object-detection model path with an explicit directory component (left
  untouched, not joined with the model cache dir), a subject/vehicle pair
  evaluated after a better one was already found (must not replace it), a
  depth comparison that comes back empty even though a pair was found, a
  local-storage download failing before any partial file was ever written
  (nothing to clean up), a face-bypass stats row with blank names (DB-layer
  defensive code, not reachable through analyzer.py's own invariants but
  not something that should crash the aggregation either), and a feedback-
  stats aggregate query defensively handling a `None` row (unreachable
  through real Postgres aggregate semantics without `GROUP BY`, which
  always return exactly one row — covered directly via a stand-in for the
  pool object, since asyncpg's real `Pool` doesn't allow monkeypatching
  individual methods).

### Fixed — clip Duration showed "—" for every real clip

- **Found while investigating why the duration overlay badge "wasn't
  showing" on the Library thumbnails** — checked the real live database
  directly rather than assuming a frontend display bug: all 143 real
  clips had `duration = 0`. Every one of them downloaded and plays
  correctly, so this was never a bad file — the main download path
  (`downloader.py`'s `_download_clip`) stores `duration` straight from
  the Blink API's own clip-list response, and on this account that field
  is consistently null/0 even for perfectly normal clips. (An earlier fix
  in this same changelog, "reconciled clips showed no Duration," assumed
  the normal download path was fine and only reconciliation needed a
  fallback — that assumption didn't hold up against real data.)
  Local-storage downloads had the same problem for a different reason:
  `duration` was simply hardcoded to `0`, since local-storage items never
  carry it in their own metadata at all. Fixed both the same way
  reconciliation already handled its own version of this problem: probe
  the actual downloaded file with `ffprobe` — duration is embedded in
  every video file's own container metadata regardless of what the API
  says. Moved the existing `library_scanner.py` probing helper (used only
  for reconciliation) into `downloader.py` as `probe_clip_duration`, used
  as a fallback whenever the API's own value is `<= 0` on the main path,
  and unconditionally for local-storage downloads; `library_scanner.py`
  now imports the shared version instead of keeping its own copy.
- **Existing clips already stored with `duration=0` don't get fixed by the
  above alone** — the fallback only runs at download time, and these
  clips were already downloaded. Added a startup backfill
  (`app.py`'s `_backfill_clip_durations`, mirroring the existing
  `_reimport_library` background task): scans for clips with
  `duration <= 0`, probes each still-present file, and updates the row.
  Self-limiting — a clip successfully backfilled has a real duration from
  then on, so later startups only re-check the shrinking remainder (or
  none, once caught up). New `database.py` methods
  `get_clips_missing_duration()` / `update_clip_duration()`.

### Improved — Library stats row decluttered

- **Removed the "Library size" stat** — redundant with the "💾 Storage"
  card right next to it, which already shows the same figure as "X MB
  used of Y GB quota."
- **Storage card is now a single text line + progress bar**, not three
  stacked text lines (a separate "STORAGE" title, a "used of quota" line,
  a "free on disk" line) plus the bar. Reported as making the stats row
  taller than it needed to be — `.lib-stats-row`'s `align-items: stretch`
  means every stat card matches the *tallest* card's height, so the
  storage card's extra lines were shrinking the clip grid's scroll area
  below it for every card in the row, not just itself.
- **Follow-up, same report**: even compacted, the storage card was still
  wide enough (a full sentence of text) that it always wrapped onto its
  own row below the other five stat cards, leaving visible empty space to
  their right and *still* pushing the clip grid down. Removed "Total"
  (redundant with the Status tab's own "Total clips" figure, same
  reasoning as the "Library size" removal above) and rebuilt the storage
  card to match the other cards' compact label/value layout ("💾 Storage"
  / "560.1 MB / 10 GB") instead of a sentence — it now fits on the same
  row as the others, top-right, matching their height instead of
  stretching them. Free-disk-space detail (previously its own visible
  line) moved to the card's hover tooltip — there's no room for a second
  line at this width, and it's secondary information next to the quota
  figure most users came to check.
- **Second follow-up**: centered the stats row (`justify-content: center`)
  so the empty space to the right of the last card is distributed evenly
  instead of all sitting on one side.

### Added — 👤 Recognized filter

- New checkbox filter next to ★ Starred/🔔 Notified, restricting the
  Library grid to clips with `face_recognized` true — same underlying
  `approved_faces_seen` condition the badge and stat already use. New
  `get_clips(recognized_only=...)` parameter (parameter-free, unlike
  `notified_only`/`min_confidence` — `approved_faces_seen` has no
  equivalent threshold to pass through) and `GET /api/clips?recognized=1`.

### Added — Biometrics: add more photos to an already-enrolled person

- Match accuracy scales directly with how many reference angles/distances/
  lighting conditions a person has enrolled — this already worked at the
  database level with zero changes needed (`face_enrollments` has no
  uniqueness constraint on `name`; every row is an independently-matched
  reference photo, and `enrollFace()` already just adds another one under
  whichever name it's given). The only real gap was discoverability: the
  Biometrics tab only ever offered a free-text Name field, with no
  guaranteed-exact-match way to target an existing person — a typo'd or
  differently-cased name would silently create a new, separate person
  instead of adding to the right one. Added a "— or —" dropdown of already-
  enrolled names next to the existing "+ Enroll" button, with its own
  "➕ Add to person" action that reuses the exact same clip-frame/photo
  picker and enrollment call, just guaranteed-targeting the selected
  person's exact name and preserving their current approval state rather
  than resetting it.

### Fixed — add-on failed to start on a real Home Assistant OS install

- **PostgreSQL init crashed the container's entire s6 boot** — surfaced only
  when testing an install on a real Home Assistant OS host (not the
  nested-Docker Supervisor devcontainer this add-on had been validated
  against up to this point, which turned out to be more permissive than real
  hardware here, the same way it previously was about AppArmor enforcement).
  `01-postgres-init.sh`'s `chown postgres:postgres /data/postgresql` failed
  with "Operation not permitted", `cont-init.d` treated that as fatal, and s6
  stopped the container before any service — including the media server —
  ever started. `apparmor.txt` granted broad `file,` access but no
  `capability` rules at all; AppArmor mediates Linux capabilities (`CAP_CHOWN`
  among them) separately from file access, and denies anything not
  explicitly listed even when Docker's own default capability set (which
  already includes `CAP_CHOWN`, unlike Supervisor's separate opt-in
  `privileged` config.yaml option, which covers a different, more dangerous
  set of capabilities and doesn't include it) would otherwise allow it. Added
  a bare `capability,` rule to `apparmor.txt` alongside the existing `file,`
  one.
- **The computer-vision pipeline could permanently break for the rest of a
  container's lifetime** after a burst of clips at startup (a backlog, or
  simply `concurrent_downloads` > 1) — every stage in `vision.py` guards its
  *own* first model load with an `asyncio.Lock`, but nothing stopped two
  *different* stages (e.g. object detection and face recognition) from each
  hitting their first-ever `import cv2`/`torch`/`ultralytics`/
  `facenet_pytorch` at the same moment on different threads, and
  `FrameEnhancer.enhance()` (unlike every other stage) imported `cv2`/
  `numpy` on every call with no protection at all. CPython's import
  machinery isn't safe against two threads both performing the first import
  of the same native extension module at once, and running Ultralytics
  object detection and biometrics face recognition concurrently made this a
  real, reproducible race rather than a theoretical one — once triggered, it
  left `numpy`/`cv2` raising `ImportError: cannot load module more than once
  per process` on every subsequent call, silently disabling object
  detection, enhanced-frame preprocessing, and face recognition (surfacing
  in the web UI as the Biometrics tab disappearing, since it hides itself
  when face recognition reports itself unavailable) for as long as the
  container kept running. Found via a real burst of concurrent clip analysis
  on a fresh Home Assistant OS install. A single lock now serializes every
  stage's first load against every other stage's.
- **Library's Recognized stat and filter stayed visible even when face
  recognition itself was unavailable** (see above) — unlike the Biometrics
  tab, which already correctly hides itself in that case. Checking the
  filter or reading the stat in that state was misleading (it can only ever
  read zero, since nothing was ever able to recognize anyone), and if
  availability flipped to unavailable while the filter was checked, clips
  stayed silently filtered by a criterion no longer shown anywhere. Both now
  hide behind the same availability check, and the filter clears itself if
  availability drops while it's checked.
- **The CV pipeline/face-recognition CPU requirement was undocumented in the
  web UI itself** — a Raspberry Pi 4 (or older) owner would just see the
  Biometrics tab and Library's Recognized filter silently missing, with no
  explanation anywhere they'd actually be looking. README.md and DOCS.md
  already covered it, but the in-app Models tab (the one static/reference
  page shown to everyone regardless of hardware) didn't. Added a hardware
  note there matching the existing one for `moondream_local`'s GPU
  requirement — confirmed the underlying detection itself already correctly
  reports every x86_64 host (any age) and Raspberry Pi 5+ (any ARMv8.1+
  Cortex-A76-class CPU) as compatible.
- **There was no way to get a Home Assistant notification specifically for
  suspicious clips.** `notify_ha` fires a persistent notification on *every*
  new-clip download, plus the daily digest and system events (2FA/auth
  failures, storage full) — useful for some, but far too noisy for anyone
  who only wants to know when something's actually flagged. Mobile
  push/email/Discord already had this suspicious-only behavior via
  `NotificationDispatcher.dispatch()`; HA persistent notifications didn't.
  Added a new, independent `notify_ha_suspicious` option (default `false`)
  wired into that same dispatch path — alongside a **Send test HA
  notification** button on the Automations tab's Notification Channels
  panel, matching the existing email/Discord/mobile test buttons. Also
  fixed DOCS.md's `notify_ha` default, documented as `true` but actually
  `false` since it was introduced.

## 4.0.2

### Bug fixes

- **Fix: the AI Usage tab's Per-Model Breakdown could show the same
  escalation model twice.** `get_token_usage_stats` grouped escalation rows
  by `(escalation_model, escalation_provider)`; rows written before the
  `escalation_provider` column existed backfill to `''` via the schema
  migration, so once newer rows carried the real provider value, the same
  model split into two duplicate-looking rows. Escalation rows are now
  grouped by `escalation_model` alone (matching how tier-1 rows were always
  grouped), with a representative non-empty provider surfaced for the
  label.

### New features

- **Added a "Daily Usage (Last 14 Days)" table to the AI Usage tab**,
  showing per-day analyses, total tokens, and estimated cost so usage
  trends are visible without leaving the tab. Each day's tokens are priced
  per-model server-side (same approach as the Per-Model Breakdown) before
  being summed into a single daily total; days with no analysis activity
  are simply omitted rather than zero-filled, keeping the table small.

## 4.0.1

Bug-fix release addressing two real-world accuracy reports: a second
protected-vehicle miss (distinct from the one fixed in 4.0.0) traced to the
two-tier escalation system itself, and a pattern of ordinary front-door
coming-and-going being flagged suspicious.

### Bug fixes — two-tier escalation

- **Fix: the two-tier escalation system only ever double-checked a
  *suspicious* tier-1 verdict, never a "clear" one.** A user leaning
  against, and resting a foot on, their protected vehicle was analyzed as
  "clear" at 89% confidence by tier 1 — because that verdict wasn't
  suspicious, tier 2 was never consulted, so a stronger model never got the
  chance to catch what tier 1 missed. `_maybe_escalate` now applies a
  high-recall policy on protected-vehicle cameras (`ai_car_cameras`, or
  every camera when that list is empty): tier 2 is always consulted, and a
  suspicious verdict from *either* tier wins. Every other camera keeps the
  original, cost-optimized behavior — a non-suspicious tier-1 result is
  still trusted outright and never escalated, since those cameras should
  flag less, not more.

### Bug fixes — front-door false positives

- **Fix: brief, ordinary door interactions (unlocking, opening, stepping
  out to leave) were frequently flagged suspicious** despite the prompt's
  existing explicit rule that this is routine. Added a code-computed SHORT
  EVENT hint: a clip at or under `_SHORT_EVENT_DURATION_SECONDS` (10s) now
  tells the model that a brief, single interaction is far more consistent
  with routine coming-and-going than with lingering, casing, or tampering —
  framed as a hint the model can still override for a clip that visibly
  shows real tampering.
- **Fix: a thumbs-down with no typed note carried no reusable signal.**
  `get_prompt_corrections` only folds corrections with a non-empty note
  into future prompts, so a bare "incorrect" click — the most common way to
  rate a clip — taught the system nothing. The feedback API now
  auto-generates a correction note from the direction of the correction
  (over-flagged vs. missed) whenever the reviewer doesn't type one, so
  every negative rating becomes usable few-shot guidance.

### Internal

- De-duplicated three copies of the "does protected-vehicle protection
  apply to this camera" check into a single `_car_protection_applies`
  helper, shared by prompt-building and the new escalation policy.

## 4.0.0

Major release: a security-intelligence pass on the AI analysis pipeline,
prompted by a real-world false negative (a user leaning on, touching, and
resting a foot on their own protected vehicle went unflagged, with the
description incorrectly stating "not the protected vehicle").

### Bug fixes — protected-vehicle accuracy

- **Fix: a person directly touching the protected vehicle could go
  unflagged when Moondream's vehicle disambiguation guessed the wrong
  box.** `_detect_protected_vehicle`/`_detect_protected_vehicle_sync` run
  two independent zero-shot `/detect` calls on the same frame — a generic
  "car" query and a description-specific query — to tell the protected
  vehicle apart from any other visible vehicle. These two calls can
  legitimately draw slightly different boxes for the *same* physical car
  (more so the moment a person leans on/touches it, since their body
  changes what's visibly "car"), which was enough to push the boxes'
  IoU below the match threshold and misclassify the real vehicle as
  "another vehicle" right at the moment contact happens. Proximity is now
  measured against every detected car box, not just the one disambiguation
  labelled "protected" — vehicle identity still gates the vehicle-to-vehicle
  case (a second car parked nearby), but a person's contact with *any*
  vehicle on a car-protected camera is never missed on an identity guess.
- **Fix: an unusual `ai_car_description` (e.g. including a license plate
  number) could derail Moondream's disambiguation entirely.** A plate
  number isn't a visual feature a zero-shot detector can ground, so
  including it in the detect query risked matching the wrong region or
  nothing at all. The description shown to the model in the text prompt is
  unchanged (a plate there is useful reasoning context), but the text sent
  to the `/detect` API call is now stripped of plate mentions first.
- **Fix: the shared prompt (all 6 providers) had no guidance for the
  "only one vehicle visible" case**, so an unconfirmed color/plate match
  under night/infrared (often grayscale) conditions could make the model
  hedge and describe a person's contact with their own car as involving
  "the dark car, not the protected vehicle." The prompt now explicitly
  says: if only one vehicle is visible at all, treat it as the protected
  one by default — never withhold a contact finding over an unconfirmed
  color/plate/make detail.
- **Fix: routine lawn equipment/wind-blown debris rules didn't distinguish
  "merely nearby" from "actually causing damage."** A rock flung by a
  mower, or a trash bin blown with force into the vehicle, was previously
  suspicious=false alongside ordinary yard maintenance. The rule now
  splits: no-contact proximity stays routine, but a visible strike, dent,
  or scrape is suspicious=true regardless of whether a person was at
  fault. Animal contact (a dog jumping on or urinating on the vehicle) is
  also now explicit rather than folded into "otherwise investigate."
- **Fix: the add-on manifest's default `ai_prompt` (`config.yaml`, what a
  fresh install actually gets) had drifted out of sync with the richer
  Python-level default in `config.py`**, missing explicit coverage for
  mail/package theft, security-camera tampering, casing behavior, and the
  delivery-vs-theft distinction. Both defaults are now identical (enforced
  by a new test), so a new install's actual prompt matches the one this
  project has been tuning all along.

### New feature — car zones

- Added an optional **car zone**: a per-camera rectangle (set via the
  Camera Configurations panel in the web UI's AI tab, shown once "Protected
  vehicle visible from this camera" is checked) marking roughly where the
  protected vehicle normally sits. Since Blink cameras are fixed in place,
  this is stable ground truth that doesn't depend on any single frame's
  object detection succeeding.
  - A **zone-motion** signal is computed per clip (reusing the existing
    grayscale frame-diff "smart brain" machinery, no new dependencies) and
    fed into the prompt as structured evidence: what share of the clip's
    overall motion actually happened inside the configured zone versus
    elsewhere in the frame.
  - For Moondream providers, the zone is also used as a **fallback
    proximity reference** — if a clip's car detect finds no vehicle at all
    this frame, a person standing where the car normally sits still
    produces a proximity hint instead of silently applying none.
  - Considered adding real OpenCV (`cv2`) for this — ruled out for this
    add-on specifically because this Docker image is Alpine-based and
    `opencv-python-headless` publishes no musllinux wheels, so it would
    require compiling OpenCV from source in the build (slow, fragile, the
    same class of problem already documented for `moondream_local` on
    aarch64). The zone-motion feature reuses the existing Pillow-based
    frame-diff approach instead, with identical functional value and zero
    Docker build risk.

### Testing

- New/updated tests for all of the above; `media_server.py` reaches 100%
  coverage, overall project coverage holds at 99.4%.

## 3.2.0

Bug-hunting pass across the codebase (excluding `analyzer.py`, covered
previously), prompted by a user report of routine front-door coming-and-going
being flagged suspicious.

### Bug fixes

- **Fix: `/api/activity?days=N` silently returned no data for `days<=0`.**
  `_handle_activity` only clamped the upper bound (`min(..., 30)`) — a zero
  or negative value shifted the activity query's cutoff to today or into the
  future, so the endpoint returned an empty result instead of erroring or
  behaving sensibly. Now clamped to `max(1, min(..., 30))`, matching the
  `limit`/`offset` clamping already used by `_handle_list_clips` and
  `_handle_ai_suspicious` in the same file.
- **Fix: `/api/ai/analyze/{clip_id}` ("Analyze Now" button) could return a
  raw HTML 500 error page instead of a clean JSON error.** Unlike the
  sibling `/api/ai/test` endpoint, this handler didn't wrap the
  `analyze_clip()` call in a try/except — an unexpected analyzer failure
  (network blip, corrupt clip, etc.) would propagate out of the handler and
  surface as aiohttp's generic error page, breaking the web UI's error
  display instead of showing `{"error": "..."}`. Now mirrors `/api/ai/test`'s
  error handling.

### AI prompt

- **Fix: a resident leaving through the front door could be flagged
  suspicious.** The default `ai_prompt`'s NOT SUSPICIOUS rules only
  explicitly covered a person walking up to the front door, opening it, and
  going *inside* — opening the door and stepping *out* to leave (for work,
  to take out trash, walking to a car, etc.) had no matching carve-out, so
  it fell through to a more alarming reading purely for "opening a door and
  walking away." Added a symmetric rule: exiting the front door and calmly
  walking off is exactly as routine as entering, unless the person then
  lingers, repeatedly looks around, or otherwise matches one of the existing
  SUSPICIOUS behaviors (casing, fleeing after tampering, etc.) — those are
  untouched, so this only narrows the specific "calm exit" false-positive
  pattern and does not weaken detection of genuine intrusion/tampering
  behavior.
- Note: true person-recognition ("learn who I am") would need a much larger
  feature (face embeddings, a trusted-persons registry, biometric data
  handling) with real privacy tradeoffs — not attempted here. See the
  conversation notes for the fuller discussion of why the prompt fix above
  was chosen instead.

### Testing

- Added regression tests for both media-server fixes and the new AI-prompt
  carve-out. `media_server.py` reaches 100% coverage; overall project
  coverage holds at 99.4%.

## 3.1.9

Static-analysis cleanup pass (SonarQube). No user-facing behavior changes.

### Bug fixes

- **Fix: the moondream local-install background task could be garbage
  collected mid-install.** `asyncio.create_task()`'s result wasn't kept
  anywhere — asyncio only holds a weak reference to a running task, so an
  unreferenced task can be silently collected before it finishes. The task
  is now held on the `MediaServer` instance for its duration.
- **Fix: two `except` clauses listed `json.JSONDecodeError` alongside
  `ValueError`.** `JSONDecodeError` is a `ValueError` subclass, so the extra
  entry was redundant (harmless, but flagged as dead code) in the cached
  Blink auth loader (`downloader.py`) and the daily-digest state loader
  (`digest.py`).

### Code quality

- Replaced several `logger.error(...)` calls inside `except` blocks with
  `logger.exception(...)` so the full traceback is captured in the add-on
  log for genuinely unexpected failures (Moondream model loading/fine-tune
  calls, Blink authentication, Anthropic/OpenAI API errors) — same log
  level, more diagnostic detail, no behavior change.
- Two floating-point equality checks (`confidence == 0.0`, `gap == 0.0`)
  were rewritten as `<= 0.0`. Both values are already clamped to be
  non-negative before the comparison, so this is behaviorally identical but
  no longer trips a "don't compare floats for equality" warning.
- Extracted two nested ternary expressions (subject left/right and top/
  bottom framing in the AI position hint) into plain `if`/`elif`/`else`
  statements for readability.
- De-duplicated the repeated vision-provider system prompt (Ollama,
  Anthropic, OpenAI each had their own copy of the same 5-line string) into
  one shared `_VISION_SYSTEM_PROMPT` constant, and the repeated `"Clip not
  found"` HTTP 404 literal in `media_server.py` into `_CLIP_NOT_FOUND`.
- Reduced cognitive complexity in two functions by extracting a helper with
  identical behavior: `StorageManager._apply_retention_policy` (the per-file
  delete-if-expired check moved to `_delete_if_expired`) and
  `HAEventWatcher._connect_and_watch` (the per-message WebSocket handling
  moved to `_handle_ws_message`).
- Converted `BlinkClipDownloaderApp._write_stats` from `async def` to a
  plain method — it did no `await`-ing of its own and both call sites were
  plain sequential calls, not part of any interface that requires it to stay
  a coroutine.
- Fixed a stray U+2013 "–" (en dash) in `__init__.py`'s module docstring,
  replaced with a plain ASCII hyphen.

### Reviewed, left unchanged (documented reasoning)

A larger set of SonarQube findings were reviewed and intentionally left as
they are — either because the "fix" would change or risk behavior for a
purely cosmetic gain, or because the finding doesn't hold up once this
add-on's specific design is taken into account:

- **"Use asynchronous features or remove `async`" (~20 locations).** Verified
  every instance: they're either (a) `@abc.abstractmethod` declarations on
  `BaseAnalyzer` (`health_check`, `fetch_models`, `_call_model`, `close`)
  that every concrete provider subclass overrides with real `await`-ing
  code, (b) a `_get_session()`/`stop()`/`close()` lifecycle method called
  generically through a uniform async interface elsewhere (e.g.
  `app.py`'s `_shutdown_step`), or (c) an aiohttp route handler, which
  **must** be `async def` to satisfy `aiohttp`'s router regardless of
  whether that specific handler awaits anything. Removing `async` from any
  of these would require rewriting the calling convention everywhere that
  provider/handler is used polymorphically, for no functional benefit.
- **"Ensure `asyncio.CancelledError` is re-raised" (`analysis_queue.py`,
  `event_watcher.py`).** Both loops deliberately catch cancellation to exit
  their `while` loop cleanly on shutdown instead of propagating — this is
  intentional, existing, and covered by a test for each
  (`test_is_in_schedule_uses_local_time_not_utc`-style regression tests
  exist for this exact "breaks the loop without re-raising" behavior).
  Re-raising would skip that clean-exit path for no observable benefit,
  since both tasks are already cancelled and gathered with
  `return_exceptions=True` during shutdown.
- **Cognitive Complexity (~15 functions, up to 65).** Left as-is beyond the
  two smallest/safest extractions above. These are large, business-critical
  functions (AI prompt building, config loading, database queries, app
  orchestration) where a mechanical split carries real risk of changing
  control flow in a subtle way, for a style-only benefit. Happy to tackle
  specific ones on request.
- **`create_analyzer` has 20 parameters (limit 13).** Bundling them into a
  config object would touch the one call site and every test that
  constructs an analyzer — deferred as a larger, lower-value change.
- **Dockerfile: "image might run as root."** Confirmed intentional and
  required: this add-on's base image starts via s6-overlay's `/init`
  (documented in the Dockerfile), which needs root to supervise services
  inside the container — this is the standard pattern for virtually all
  Home Assistant add-ons. Security is instead enforced via the add-on's
  `apparmor.txt` profile (confines filesystem/capability access) plus
  Supervisor-managed container isolation, not a non-root Docker `USER`.
  Switching to a non-root user would very likely break add-on startup.

### Testing

- Added ~20 regression tests closing previously-uncovered branches found
  while verifying the fixes above, focused entirely on `app.py`'s main
  orchestration (`run()`/`_shutdown()`'s conditional background-task and
  cleanup paths for the media server, HA event watcher, and AI analysis
  queue; `_connect_with_retry`'s interruptible per-second wait;
  `_wait_with_trigger_check`'s fast-poll and trigger-file-unlink-failure
  branches; anomaly-baseline recording in `_on_clips_downloaded`) — these
  were only reachable with config flags the shared test fixture disables by
  default. `app.py` went from 89% to 100% coverage; overall project coverage
  raised from 98.5% to 99.4%.

## 3.1.8

### New features

- **Add-on icon and logo.** The add-on previously used the Supervisor's
  generic puzzle-piece placeholder; it now has a dedicated `icon.png` and
  `logo.png`.
- **Custom confirmation modal for "Clear Stats".** Replaced the native
  browser `confirm()` dialog (which HA ingress iframes can suppress or
  render inconsistently) with an in-app modal, matching the styling of the
  rest of the web UI. Only this button was changed — clip-delete
  confirmations are unaffected.
- **"Send Test Email" button in the AI tab.** Once `smtp_host` and
  `smtp_recipients` are configured, an Email Alerts card appears with a
  button that sends a one-off test email — even while `smtp_enabled` is
  still `false` — so SMTP credentials can be verified before waiting for a
  real suspicious-activity alert.
- **Car-protection status surfaced in the web UI.** The AI tab now shows a
  warning banner under Camera Configurations when a camera is checked
  "Protected vehicle visible from this camera" but `ai_car_description` is
  empty — previously the checkbox silently had no effect in that case with
  no indication why.
- **Shorter add-on store description that leads with AI analysis.** The
  Supervisor add-on card previously truncated the description mid-sentence;
  it's now short enough to display in full and mentions AI-powered
  suspicious activity detection up front.

### Bug fixes

- **Fix: a truncated or malformed escalation-tier (tier 2) response could
  silently suppress a genuine suspicious alert.** When `openai_escalation_model`
  is configured, a suspicious tier-1 verdict is re-checked by the stronger
  model; if that tier-2 response came back non-empty but truncated (e.g. a
  reasoning model's invisible "thinking" tokens consumed its completion
  budget before the JSON closed), it failed to parse and was treated as an
  implicit `suspicious: false` — silently overriding and discarding tier 1's
  correct suspicious call, with no alert sent. The escalation call now
  verifies tier 2's response is syntactically complete JSON before trusting
  it; a truncated/malformed tier-2 response now falls back to tier 1's
  verdict instead of being mistaken for a real "not suspicious" result.
- **Fix: `ai_schedule_start`/`ai_schedule_end` were compared against UTC
  instead of local time.** The analysis schedule window is documented (and
  configured) in local wall-clock time, matching `digest_time` elsewhere in
  the add-on, but the queue was checking it against `datetime.now(UTC)` —
  on any host not already in UTC, the configured window silently ran on the
  wrong hours.
- **Fix: `time_window_start`/`time_window_end` clip filtering compared
  against UTC instead of local time.** Same class of bug as above, in the
  downloader's per-clip time-window filter: Blink's `created_at` timestamp
  is UTC and was compared directly against the documented-as-local window
  bounds without converting to local time first.
- **Fix: a camera name of `.` or `..` could resolve outside the configured
  storage directory.** `_safe_name()` sanitizes camera/clip names for use as
  filesystem path components but left an all-dots result (e.g. `".."`)
  untouched, which `StorageManager.resolve_path()` would then use as a
  literal path segment — a malformed or malicious camera name could escape
  the configured base download directory. All-dots results now fall back to
  `"unknown"` like other unusable names.
- **Fix: a disk I/O error mid-download (e.g. disk full) left a permanent
  partial clip file on disk.** `_stream_to_file()` retried on network errors
  (`aiohttp.ClientError`/`asyncio.TimeoutError`) but not `OSError` raised
  while writing chunks to disk — an `OSError` skipped the retry/cleanup path
  entirely, leaving a truncated file behind that a later poll's
  `dest.exists()` pre-check would mistake for a completed download,
  permanently. `OSError` is now caught alongside the network errors.
- **Fix: several genuinely suspicious car-camera and general scenarios were
  not covered by the default AI prompt.** Added explicit rules for: another
  vehicle making physical contact with the protected vehicle (bump/scrape/
  sideswipe, including hit-and-run); a person tampering with a security
  camera itself; repeated door/lock handle manipulation beyond normal use;
  casing behavior (repeatedly peering into windows/vehicles or pacing with
  no clear purpose); and the mail/package-theft signature of picking up a
  delivery and leaving instead of entering the home. Also added explicit
  non-suspicious carve-outs for routine lawn equipment operated near a
  vehicle and wind-blown debris contacting a vehicle or property, so those
  don't get flagged just because they bring an object physically close to
  the protected vehicle.
- **Fix: default AI prompt could under-flag genuinely suspicious activity
  on car/driveway cameras while over-flagging routine front-door entries.**
  The default `ai_prompt` required ALL of three unrelated behaviours to
  co-occur for a "suspicious" verdict — a bar routine activity already
  clears by matching just one of them (e.g. "touching the door"), while
  effectively suppressing rarer but genuinely suspicious car-camera events.
  Rewritten as a clearer set of specific ANY-of-these-applies criteria
  (tampering with a lock, entry through an unusual opening, hiding beside
  property, fleeing after contact) with explicit non-suspicious examples
  for ordinary door use. The prompt's definition of "confidence" was also
  corrected from image clarity (which systematically favours well-lit
  cameras like a front door over dimmer or farther ones) to certainty in
  the suspicious/not-suspicious verdict itself.
- **Fix: `openai_escalation_model` had no label or description in the
  Configuration tab.** It rendered as the raw snake_case key with no
  explanation; added a proper translation entry.
- **Fix: missing `claude-sonnet-5` pricing entry.** Anthropic's Claude
  Sonnet 5 was not in the pricing table or fallback model list, so
  selecting it fell back to a generic/incorrect rate; added with its
  current tiered rate.

### Documentation

- Added a prerequisite note under Per-Camera Configuration: the "Protected
  vehicle visible from this camera" checkbox does nothing until
  `ai_car_description` is also set.
- Documented the new "Send Test Email" button under Email (SMTP).

### Testing

- Added regression tests for every fix above, plus additional coverage for
  previously-untested error paths in the OpenAI two-tier escalation flow,
  Blink connect()/2FA edge cases, clip-list pagination and time-window
  filtering, and USB Sync Module local-storage downloads. Overall coverage
  raised from 97.3% to 98.5%.

## 3.1.7

### New features

- **Escalation count and cost now tracked in the AI Usage tab.** When
  `openai_escalation_model` is configured, escalation-tier analyses now
  appear as their own row in the AI Usage panel (tagged "escalated"),
  with their own token counts and cost estimate, plus a new "Escalations"
  total. Previously escalation-tier tokens were silently merged into the
  tier-1 model's totals and never shown separately.
- **"Clear Stats" button for the AI Usage tab.** Lets you reset the
  token/cost/escalation counters — useful after switching AI providers so
  old provider's usage doesn't keep accumulating into the total. This only
  resets the displayed counters; per-clip analysis history (Suspicious
  Clips, clip detail view) is untouched.
- **Escalation token count now shown in the AI Usage tab.** A new
  "Escalation Tokens" stat sits alongside "Escalations" so you can see the
  token cost of tier-2 re-analysis at a glance, not just how many clips
  were escalated.
- **Copy button next to "Fetch Models".** After fetching the live model
  list, click **Copy** to copy the selected model id to the clipboard for
  pasting into `openai_model`/`anthropic_model`/`ollama_model` in the
  add-on configuration. There's no supported way for an add-on to write
  directly into another add-on's YAML options from its own web UI, so copy
  and paste remains the safest option.
- **OpenAI: adopted Structured Outputs for schema-conformant JSON.**
  `gpt-4o`, `gpt-4.1`, the `gpt-5` family (including `gpt-5.4-nano` and
  `gpt-5.4`), and `o4-mini` now request `response_format:
  {"type": "json_schema", ...}` with `strict: true` instead of the looser
  `json_object` mode, guaranteeing the `suspicious`/`confidence`/
  `description` fields are always present with the right types. Older
  models that don't support Structured Outputs (e.g. `gpt-4-turbo`) keep
  using `json_object`.
- **OpenAI: reasoning models now use `reasoning_effort: "low"` and a larger
  token budget.** `o1`/`o3`/`o4`/`gpt-5`-family requests now set
  `reasoning_effort="low"` — appropriate for this add-on's single-verdict
  classification task — and `max_completion_tokens` was raised from 512 to
  1024, since these models bill invisible reasoning tokens from the same
  budget as the visible completion and 512 could leave too little room for
  the actual JSON response on a harder clip.

### Bug fixes

- **Fix: AI Usage cost estimate used a single blanket rate for all rows.**
  Cost is now computed per model/tier using that model's actual pricing,
  so usage from multiple providers or models no longer gets mis-priced
  against whichever model happened to be selected most recently.
- **Fix: `fetch_models()` mis-priced dated OpenAI/Anthropic model
  snapshots.** The live models list can return dated ids like
  `gpt-4o-mini-2024-07-18` instead of the bare alias; pricing lookup now
  matches by prefix instead of requiring an exact key match, so these
  snapshots get correct pricing instead of falling back to a generic
  default.
- **Fix: stale/incorrect OpenAI pricing for `o3` and `o1-mini`.** Both were
  priced against outdated per-token rates; corrected to match OpenAI's
  current published pricing. `gpt-5.2` also had no explicit entry and was
  silently mispriced by falling through to the bare `gpt-5` rate; it now
  has its own entry (`gpt-5.1` was added alongside it for clarity, though
  it already resolved to the same rate via fallback).
- **Fix: `reasoning_effort: "low"` could be sent to "-pro" tier reasoning
  models** (e.g. `gpt-5.2-pro`), which the OpenAI API only accepts `"high"`
  for and would reject the request. These models are no longer sent a
  `reasoning_effort` value, letting the API fall back to its own default.

## 3.1.6

### New features

- **GPT-5 family support for the OpenAI provider.** `gpt-5`, `gpt-5-mini`,
  `gpt-5-nano`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.4-nano`, and `gpt-5.5` are
  now recognized as vision-capable models with accurate pricing shown in
  **Fetch Models** and the AI usage panel. `gpt-5.5-pro` is intentionally
  excluded — it's only available via OpenAI's Responses/Batch APIs, not the
  Chat Completions API this add-on uses.
- **Two-tier escalation for the OpenAI provider.** A new `openai_escalation_model`
  option lets you pair a cheap/fast model (`openai_model`) with a stronger one:
  every clip is analyzed with the cheap model first, and only clips it flags as
  suspicious get a second, more careful analysis from the escalation model,
  whose verdict is what's recorded and alerted on. Most motion clips aren't
  suspicious, so this cuts cost on the common case while still applying a
  stronger model where it matters. Leave `openai_escalation_model` empty
  (the default) to keep the previous single-model behaviour.
- **OpenAI cost estimate now shown in the web UI.** The AI usage panel's
  "Estimated cost" figure previously only appeared for the Anthropic
  provider even though OpenAI pricing/token tracking was already
  implemented — it now also renders for `openai`.

### Bug fixes

- **Fix: OpenAI requests to `gpt-5`-family and `o1`/`o3`/`o4-mini` models
  failed with HTTP 400 `Unsupported parameter: 'max_tokens'`.** These models
  reject the legacy `max_tokens` chat-completions parameter and require
  `max_completion_tokens` instead; the OpenAI analyzer now selects the
  correct parameter based on the model name.
- **Fix: a suspicious tier-1 verdict with an empty `description` field never
  escalated to the tier-2 model.** Two-tier escalation required both
  `suspicious=true` and a non-empty description before re-analyzing with
  `openai_escalation_model`; a terse tier-1 response that set `suspicious`
  but left `description` blank silently skipped the stronger second look it
  was supposed to get. Escalation now triggers on `suspicious=true` alone.
- **Fix: repeated, uncached health-check calls to cloud AI provider APIs
  showed up as constant traffic in the logs.** The web UI polls the AI
  status endpoint every 10 seconds while the AI tab is open, and the
  background analysis queue polls independently every `ai_check_interval`
  seconds — each poll triggered a fresh authenticated API call (e.g.
  OpenAI's `GET /v1/models`) for every cloud provider (OpenAI, Anthropic,
  Ollama Cloud, Moondream Cloud). Health-check results are now cached for
  30 seconds per provider, cutting redundant API traffic without affecting
  how quickly a real outage is detected.
- **Fix: the OpenAI provider was missing from the AI status card's model
  picker.** The "Fetch Models" button never appeared for `openai` in the AI
  status card due to a missing provider entry, even though the picker
  worked correctly in the AI Usage tab.

### Documentation

- Clarified in `config.yaml`, `DOCS.md`, and the web UI's AI usage notes
  that two-tier escalation (`openai_escalation_model`) is an OpenAI-only
  feature — it has no effect for any other provider, and is not available
  for Moondream Cloud in particular since that provider only exposes a
  single selectable model.

## 3.1.5

### AI analysis improvements

- **Fix: parked/passing vehicles near the protected vehicle were flagged as
  "suspicious" with no person involved.** Users were seeing notifications
  like "A silver Kia Forte is parked in the driveway, close to the
  protected vehicle" or "Three cars are parked in the driveway" — routine
  parking with no person or animal in frame, marked suspicious purely on
  vehicle-to-vehicle proximity. The `PROTECTED VEHICLE` prompt rules (used
  by every provider) now state that another vehicle parking, stopping, or
  passing near the protected one is always `suspicious=false` when no
  person or animal is involved, no matter how close it parks — only a
  person or animal actually touching, lingering near, or reaching toward a
  vehicle is suspicious.
- **Moondream (Cloud and local): the above policy is now also enforced in
  code, not just the prompt.** Moondream's small vision-language model
  doesn't reliably honor negative instructions, so a frame where detection
  found only vehicle-to-vehicle proximity (no person or animal) now has its
  `suspicious` verdict forced to `false` after the model responds,
  regardless of what the model itself reported — closing the gap that let
  a "close to the protected vehicle" description slip through as a
  notification anyway. `_vehicle_proximity_hint()` was also reworded to be
  unconditional rather than gap-dependent, since even a vehicle genuinely
  stopping or parking close by isn't a security concern by itself.

## 3.1.4

### New features

- **Notification filter for the clip library.** A "🔔 Notified" checkbox in
  the Library filter bar (alongside "★ Starred") restricts the clip grid to
  clips whose AI analysis was suspicious at or above the currently
  configured `ai_min_confidence` — the same clips that would have triggered
  a notification — so you no longer have to scroll through every clip to
  find the ones worth reviewing. Clips matching this now also show a 🔔
  badge on their thumbnail. Backed by a new indexed, schema-migration-free
  `EXISTS` query in `get_clips()`, so it scales the same way existing
  filters do even with thousands of clips.

### AI analysis improvements

- **Refined protected-vehicle scoping for multi-car scenes.** The
  `PROTECTED VEHICLE` prompt section now explicitly tells the model that
  when more than one vehicle is visible (e.g. an apartment parking lot, a
  neighbor's car, street parking), the distance/tampering rules apply only
  to the vehicle matching the configured description — a different vehicle
  parked or passing nearby is not itself suspicious. This directly
  addresses multi-vehicle properties where the described car needs to be
  identified and monitored as "the" protected vehicle, distinct from any
  other car in frame.

### Bug fixes

- **Fix: a non-numeric `confidence` value in an otherwise-valid AI JSON
  response crashed that clip's analysis.** `_try_parse_json()` parsed
  `confidence` with `float(...)` outside the `try`/`except` that guards
  JSON decoding, so a provider returning valid JSON with e.g.
  `"confidence": null` raised an uncaught `TypeError` instead of falling
  back to `0.0` like every other malformed-response case.
- **Fix: `download_local_storage_clips()` never persisted the download
  tracker.** Unlike `download_new_clips()`, the Sync Module USB
  local-storage download path only called `tracker.mark_downloaded()` in
  memory and relied on the clean-shutdown `save()` to flush it — an
  add-on container OOM-kill or ungraceful Supervisor stop between polls
  would lose those records, causing already-downloaded local-storage clips
  to be re-counted (though not re-downloaded or corrupted) on the next
  restart. Both the normal completion path and the early return on a
  storage-quota breach now call `tracker.save()` directly, matching
  `download_new_clips()`.

## 3.1.3

### AI analysis improvements

- **Reduced low-value/false-positive suspicious-activity notifications.**
  Several changes work together to cut down on alerts describing static
  background scenery, routine passersby, or low-confidence hedges instead of
  genuine security concerns:
  - The analysis prompt now explicitly states that a scene-baseline
    deviation is frequently just lighting, weather, shadows, or a day/night
    transition, and instructs the model to set `suspicious=false` unless a
    specific new person, animal, or vehicle is clearly visible.
  - A new prompt rule ties `suspicious=true` to a documented confidence
    floor of 0.5 — the model is told this is not a hedge value, and that an
    ambient scene change alone is never sufficient grounds for a suspicious
    verdict.
  - The "a person or animal simply passing through is not suspicious"
    guidance is now camera-agnostic instead of only applying to cameras with
    a protected vehicle configured, so false-positive reduction benefits
    every camera, not just driveway/car cameras.
  - `ai_min_confidence` now defaults to `0.5` instead of `0.0`, aligning the
    alert-dispatch gate with the confidence floor the prompt itself uses for
    a genuine suspicious verdict, so low-confidence guesses no longer
    trigger notifications (results are still analyzed and stored either
    way).

### Bug fixes

- **Fix: Moondream's vehicle-disambiguation pipeline could report a car
  parked alone as "another vehicle stopped right next to the protected
  vehicle."** A single parked car sometimes produces two overlapping
  bounding boxes from Moondream's generic `car` detection query (e.g. a
  full-body box and a tighter crop of the same car). These duplicate boxes
  were never deduplicated against each other before being compared to the
  protected-vehicle detection result, so the second box for the *same* car
  was mistaken for a second, distinct vehicle. Both `MoondreamCloudAnalyzer`
  and `MoondreamLocalAnalyzer` now collapse heavily-overlapping duplicate
  boxes (IoU ≥ 0.3) before running vehicle disambiguation.

## 3.1.2

### Bug fixes

- **Fix: the Home Assistant Supervisor token could be sent to a
  user-configured Discord webhook or mobile-notification service.**
  `HANotifier` and `NotificationDispatcher` each attached the Supervisor
  bearer token as a default header on their shared `aiohttp.ClientSession`,
  so *every* request made through that session carried it — including
  `call_webhook()` and `send_discord()`, which POST to an arbitrary
  user-supplied URL. The token is now attached per-request only on the
  actual HA API calls (`_post()`'s notify call, `send_mobile()`), so
  third-party webhook/Discord requests never see it.
- **Fix: SMTP notifications over port 465 hung or failed the TLS
  handshake.** Email always sent with `start_tls=True`, but port 465 is
  *implicit* TLS (the socket is TLS from the first byte) — an
  incompatible negotiation from STARTTLS on 587/25. The SMTP channel now
  branches on the configured port and passes `use_tls=True` instead for
  465.
- **Fix: reflected XSS via the `X-Ingress-Path` request header.** The web
  UI's `_handle_index()` interpolated this header directly into a
  `<script>` block (`_HTML.replace("'__HAROOT__'", f"'{ingress_path}'")`)
  with no escaping, so a value like `'};alert(1);//` broke out of the JS
  string literal. The header is now serialized with `json.dumps()` (proper
  quote/backslash escaping) with `</` additionally swapped to `<\/` so a
  value containing `</script>` can't close the surrounding tag early.
- **Fix: stored XSS via camera names, tags, and clip source fields
  rendered in the web UI.** Several `innerHTML` call sites (camera list,
  clip cards, the clip detail modal, tag chips, the status page) inserted
  these values without escaping. All of them now go through `_esc()`.
  `_esc()` itself was also fixed: its textContent round-trip escaped `&`,
  `<`, `>` but left quote characters raw, which was exploitable anywhere
  the result was placed inside a quoted HTML attribute (e.g.
  `data-tag="${_esc(t)}"`) — it now also escapes `"` and `'`.
- **Fix: negative `limit`/`offset` query parameters could bypass
  pagination and dump the entire clip or suspicious-clips table.** SQLite
  treats a negative `LIMIT` as "no limit" and a negative `OFFSET` as
  invalid; `_handle_list_clips()` and `_handle_ai_suspicious()` now clamp
  both to non-negative values.
- **Fix: concurrent `analyze_clip()` calls on the same analyzer instance
  could corrupt each other's results.** `analyze_clip()` stashes per-call
  state (`_current_camera`, token counters) on `self` across many awaited
  I/O calls, which is only safe if calls never interleave — an assumption
  the background `AnalysisQueue` and the media server's on-demand
  "Analyze Now"/"Test" HTTP handlers (which share one analyzer instance)
  could violate. `analyze_clip()` now serializes its body behind a
  per-instance `asyncio.Lock`.
- **Fix: a timed-out `ffmpeg` frame-extraction process was left running
  as an orphan/zombie.** `extract_frames()` awaited
  `proc.communicate()` under `asyncio.wait_for(..., timeout=30)` but on
  timeout just returned `[]` without touching the still-running child
  process. It now calls `proc.kill()` and awaits `proc.wait()` before
  returning.
- **Fix: a `ZipFile` handle kept open across an entire month's clip batch
  in `archiver.py` risked losing the whole archive on a crash mid-batch**
  (the central directory is only written on `close()`). `_archive_month()`
  now opens and closes the archive once per clip, so a crash can lose at
  most the one clip in flight instead of the month's whole archive.
- **Fix: `app.py`'s `_shutdown()` could skip later cleanup steps (closing
  the database, persisting tracker state) if an earlier step raised.**
  Each shutdown step now runs in its own try/except via a `_shutdown_step`
  helper, so one failing step (e.g. `analyzer.close()`) no longer prevents
  the database from closing or the tracker from saving.
- **Fix: `ON DELETE CASCADE` constraints in the clip database schema were
  silently inert.** SQLite requires `PRAGMA foreign_keys=ON` per
  connection; `database.py` never set it, so deleting a clip left orphaned
  rows in its analysis tables instead of cascading. The pragma is now set
  immediately after connecting.
- **Fix: `tracker.json` and the Blink `auth_credentials.json` file could
  be left truncated/corrupt if the add-on crashed mid-write.** Both are
  now written to a temp file and moved into place with `os.replace()`
  (atomic on the same filesystem) instead of being written in place.
- **Fix: `ClipTracker`'s downloaded-ID pruning could drop an arbitrary
  subset of IDs instead of the oldest ones.** `_downloaded` was a
  `set[str]`; CPython set iteration order is a hash-table artifact, not
  insertion order, so `_prune_if_needed()`'s "keep the last N" slicing
  wasn't actually keeping the most recently downloaded IDs. It's now an
  insertion-ordered `dict[str, None]`, so pruning genuinely drops the
  oldest entries.
- **Fix: clips beyond `max_clips_per_poll` could be permanently skipped
  instead of picked up on a later poll.** `download_new_clips()` advanced
  the tracker's `since` cursor to "now" on every poll regardless of
  whether the per-poll cap left clips undownloaded; because Blink's API is
  filtered by `since=`, any clip behind that advanced cursor was never
  fetched again. When a poll leaves a backlog, the cursor is now held back
  at the pre-poll `since` value instead of advancing.
- **Fix: `_stream_to_file()` didn't retry on request timeout and left a
  partial file behind on failure.** It only caught `aiohttp.ClientError`,
  but a `ClientTimeout` expiry raises a bare `asyncio.TimeoutError`, which
  went unhandled; a non-200 response also returned immediately instead of
  retrying like other failures. It now catches both exception types,
  retries non-200 responses with the same backoff as exceptions, and
  unlinks the partial destination file before retrying.
- **Fix: `_generate_thumbnail()`'s `ffmpeg` subprocess had no timeout** and
  could hang indefinitely on a corrupt clip. `proc.wait()` is now wrapped
  in a 30s `asyncio.wait_for()`; on timeout the process is killed and
  reaped before returning failure.
- **Fix: files deleted by the storage retention policy left orphaned rows
  in the clip database.** `apply_retention_policy()` only touched the
  filesystem with no awareness of `ClipDatabase`. A new
  `apply_retention_policy_paths()` returns the deleted clip paths, and
  `app.py`'s poll cycle now removes the matching database row for each one
  when `enable_library_db` is set.

## 3.1.1

### Bug fixes

- **Fix: `moondream_local` silently sent camera frames to Moondream Cloud,
  unauthenticated, instead of running on-device.** The `moondream` PyPI
  package's local-inference architecture changed considerably since this
  provider was written — a `moondream>=0.0.5` version pin that once made
  `md.vl(model=...)` load an on-device CPU model was later dropped in favor
  of an unpinned install, and current versions of the package default to
  `CloudVL` (the hosted API) whenever the now-required `local=True` flag is
  omitted. Because this provider never passed that flag, every detect/
  caption/query call was silently routed to `api.moondream.ai` with no API
  key attached — clips were leaving the device despite `moondream_local`
  being chosen specifically to avoid that, and every call failed
  unauthenticated (HTTP 401), so analysis silently produced empty results
  while `health_check()` still reported the provider as ready. `local=True`
  is now passed explicitly, so hosts without a supported GPU fail loudly and
  cleanly (`_ensure_model()` correctly reports the provider as unavailable)
  instead of silently degrading into a cloud data leak. The `moondream`
  install (Dockerfile build step and the AI tab's **Install** button) is now
  pinned to `>=1.3,<2` instead of unpinned, so a future upstream rewrite
  can't silently break this provider again. See `DOCS.md`'s Moondream Local
  section for the current on-device hardware requirement (CUDA or Apple
  Silicon GPU — pure-CPU inference is no longer offered by the package).
- **Fix: long clips (>30s) were under-sampled relative to short ones.**
  `_target_frame_count()` previously added a flat `+2` bonus frames for
  clips over the 30s threshold; a 55-60s clip now covers roughly twice the
  timeline of a 30s clip, so it gets its full configured frame budget
  **doubled** instead, keeping sampling density roughly constant from a
  10s clip up to Blink's 60s ceiling. The frame budget is now sized from the
  clip's real duration (from Blink API metadata) when the caller has it,
  rather than only estimating from the extracted frame count — plumbed
  through from `AnalysisQueue` and the AI tab's **Analyze Now**/**Test**
  buttons in the web UI.
- **Fix: a low-confidence "suspicious" hedge could permanently block the
  scene baseline from learning a new normal.** The visual scene-baseline
  ("smart brain") feature only folded non-suspicious clips into the learned
  background, so a persistent-but-benign change (a car parked overnight, a
  trash can put out for collection) that the model flagged out of caution
  — often because the scene-deviation hint itself nudged it to "look
  closer" — would never get absorbed into "normal," causing the same hint
  and the same hedge to keep firing on every future clip indefinitely. Only
  a *confident* suspicious verdict (confidence ≥ 0.5) now withholds a clip's
  frame from the baseline; a genuine intruder is still never absorbed into
  what's normal for that camera.
- **Fix: some AI notifications contained wall-of-text, repetitive
  descriptions instead of the one-or-two-sentence summary the analysis
  prompt asks for.** Small vision models (chiefly Moondream) occasionally
  ignore the prompt's length instructions and fall into a degenerate
  repetition loop instead of stopping — e.g. repeating "the person is
  standing near the car's rear ___" once per body part in view, or
  answering with a list of nearly every sentence it could think of. Because
  that text arrives as valid JSON in the `description` field, it previously
  passed through completely uncapped — only the non-JSON keyword-matching
  fallback path had a length limit. `parse_response()` now runs every
  description (JSON or fallback) through a new `_clean_summary()` step that
  keeps at most the first two sentences, cuts off immediately at the first
  sentence that repeats one already kept, and falls back to a hard
  character cap for text with no sentence punctuation to split on at all.
- **Fix: restarting the add-on could knock Home Assistant's own Blink
  integration offline (camera battery levels etc. showing "unavailable"
  until that integration was manually reloaded).** `disconnect()` — run on
  every graceful shutdown, including ordinary Supervisor restarts — called
  Blink's `/client/{id}/logout` endpoint, revoking this add-on's own auth
  token server-side every time it stopped. That defeated the token caching
  `connect()` is built around (`AUTH_FILE`): the next start would find its
  cached token already revoked and fall back to a full username/password
  OAuth login instead of a quiet token-based reconnect. A full re-login is
  an account-wide auth event that can transiently invalidate other
  sessions on the same Blink account, including Home Assistant's own Blink
  integration. `disconnect()` no longer calls Blink's logout endpoint at
  all — it only closes this add-on's local HTTP session, leaving the
  persisted token valid server-side so restarts reconnect quietly and
  never disturb any other client authenticated on the same account.

## 3.1.0

### Features

- **New "Frames Analyzed" status card.** The Status page now shows a card
  underneath Storage with the total number of frames/images the AI has
  analyzed, and how many were analyzed today. This is tracked separately
  from clip counts since each clip's AI analysis inspects multiple frames.

### Improvements

- **Shorter, cheaper, still-accurate AI descriptions.** 3.0.8's richer
  Moondream pipeline improved detection accuracy but also made descriptions
  noticeably more verbose — narrating background scenery (other parked
  vehicles, utility poles, power lines, foliage, general neighborhood
  description) that adds nothing to a security summary while driving up
  completion tokens. Descriptions are now capped at one sentence (two only
  when genuinely necessary), scoped strictly to the notable person, vehicle,
  or animal and what they're doing, e.g. "A person is walking past the car."
  Static background scenery is explicitly excluded. Moondream Cloud/local
  grounding captions now request `length="short"` instead of `"normal"`,
  avoiding the exhaustive scene inventory that was leaking into final
  descriptions. The detect-augmented accuracy pipeline (person/vehicle/animal
  detection, proximity hints, reasoning) is unchanged — only the verbosity of
  the final text and the grounding caption's detail level were reduced.

### Bug fixes

- **Fix: Status/AI Usage/Automations/AI pages could be forced up to ~3x
  wider than the mobile viewport, clipping content with no way to scroll
  back.** `.page.active{display:flex}` makes `.status-grid` and
  `.auto-content` flex items, which default to `min-width:auto` — so
  content with a large intrinsic width (the 7-day activity chart, or the
  Automations event table's long unbreakable `sensor.blink_downloader_status`
  / `blink_clip_downloaded` identifiers) silently forced the whole page
  hundreds of pixels past the screen edge, and `body{overflow:hidden}`
  clipped the overflow with no scroll gesture able to reach it. Both
  containers now get `min-width:0` so they properly shrink to the viewport,
  and the two data tables (Automations event table, AI Usage per-model
  breakdown) are wrapped in a dedicated horizontally-scrollable container so
  content that genuinely can't shrink further (like those identifiers)
  scrolls locally instead of blowing out the page. Desktop layout is
  unchanged.

### Notes

- Verified the AI tab's Queue Status card (Pending/Processing/Completed/
  Failed) already counts one entry per clip, not per frame — the
  `analysis_queue` table enforces a unique row per clip and the analyzer
  always returns a single result per clip regardless of how many frames it
  inspects internally. No change was needed there.

## 3.0.10

### Bug fixes

- **Fix: restoring an HA backup could trigger a wave of AI re-analysis,
  burning tokens.** When a backup restore rolls `/data` (the download
  tracker and clip database) back to an older snapshot while `/share` keeps
  the newer clip files, the next poll cycle re-fetches those clips from
  Blink, finds them already on disk, and re-links them into the tracker
  instead of re-downloading. Those re-linked clips were still being routed
  through the same pipeline as freshly-downloaded ones, including
  notifications, webhooks, and — critically — the AI analysis queue,
  silently re-running (and re-billing) analysis for clips that had likely
  already been analyzed before the restore. Re-linked clips are no longer
  treated as new downloads.
- **Fix: legacy Moondream Cloud rows split the Per-Model Breakdown into two
  "models".** Pre-3.0 analyses were stored under the provider name
  (`moondream-cloud` / `moondream_cloud`) instead of the actual model ID, and
  predate per-request token tracking, so they showed up as a second entry
  stuck at 0 tokens next to `moondream3-preview`. Those rows are now
  normalized to `moondream3-preview` on startup so usage stats reflect one
  real model.

## 3.0.9

### Bug fixes

- **Fix: "processing" queue items stuck forever after a restart.** When the
  add-on was restarted or crashed while analyzing a clip, those items were
  left with `status='processing'` in the database and never retried — the
  queue only picks up `status='pending'` entries. On startup the database now
  resets any stale processing items back to pending so they are retried on
  the next analysis cycle. This was the cause of the perpetual "X processing"
  count in the AI tab even with no active analysis.
- **Fix: missed car-proximity alerts when Moondream detect fails to find the
  car.** 3.0.8 introduced an explicit "The protected vehicle is not visible
  in this frame" hint whenever a person was detected but the `/detect car`
  call returned nothing. This actively suppressed the base prompt's
  vehicle-distance rules even when the car was genuinely in frame but the
  detect call happened to miss it — resulting in no alert despite the person
  being right next to the vehicle. The suppression hint is removed; the base
  prompt's rules ("never apply vehicle-distance rules unless a vehicle is
  genuinely visible in frame") remain in effect and let the model make its
  own judgment from the visual evidence. Applies to both `moondream_cloud`
  and `moondream_local`.

## 3.0.8

### Moondream — accurate captions on every camera, fewer false positives

- **Fix: non-car cameras stopped producing captions.** Animal detection was
  only run when a protected vehicle applied to the camera, and non-car
  cameras had no vehicle detection at all — so a camera with no person in
  frame (e.g. a cat crossing the yard, or a car simply passing by) always
  hit the hardcoded "no subject detected" skip response instead of reaching
  the model, silently suppressing captions for every camera except the one
  watching the protected vehicle. Animal detection now always runs, and
  non-car cameras also run a generic vehicle detect, so any person, animal,
  or vehicle visible on any camera reaches captioning.
- **Fix false "very close to"/"right next to the car" alerts for ordinary
  passing traffic.** Two vehicle bounding boxes can appear close or even
  touching in a single 2D frame while being many feet apart in real depth —
  a car driving past on the street routinely overlaps a parked car's box in
  screen space purely from camera perspective. The proximity hint shared
  with person/animal detection (where 2D distance is a reasonable proxy,
  since they share the vehicle's ground plane) was being applied to
  vehicle-to-vehicle proximity too, and instructed the model to parrot
  phrases like "right next to the car" from bounding-box gap alone. A
  dedicated, more conservative `_vehicle_proximity_hint` now handles
  vehicle-to-vehicle cases: it never suggests proximity language and only
  allows `suspicious=true` when the frames themselves show the other
  vehicle actually stopping, parking, or backing up close to the protected
  vehicle — ordinary through-traffic is described plainly (e.g. "a car
  drove up the street") with `suspicious=false`.
- Non-car cameras now inject a labeled position hint (Person/Animal/Vehicle)
  built from whichever subjects are actually detected on that camera, so
  each camera's caption reflects only what its own frames show — no
  borrowed car/driveway language from a different camera's perspective.
- Person/animal proximity rules (touching, within 1 foot, 1–3 feet, several
  feet) are unchanged: contact with or lingering within a foot of the
  protected vehicle still reliably produces `suspicious=true` at
  confidence ≥0.8.
- Applies identically to `moondream_cloud` and `moondream_local` — both
  share the same detection/hint pipeline via `_MoondreamDetectionMixin`.

## 3.0.7

### Dependencies

- **blinkpy** stays at `>=0.25.7` (already current).
- **aiohttp** bumped from `>=3.11.0` to `>=3.14.1`.
- **aiofiles** bumped from `>=24.1.0` to `>=25.1.0`.
- **aiosqlite** bumped from `>=0.21.0` to `>=0.22.1`.
- **aiosmtplib** bumped from `>=3.0.0` to `>=5.1.2`.
- **Pillow** bumped from `>=11.0.0` to `>=12.3.0`.
- **anthropic** bumped from `>=0.100.0` to `>=0.115.1`.
- **openai** bumped from `>=1.0.0` to `>=2.44.0` — note this crosses the
  OpenAI SDK's v1 → v2 major version boundary; `OpenAIAnalyzer` was verified
  against 2.x and required no code changes.
- Test-only dependencies bumped: **pytest** `>=8.0` → `>=9.1.1`, **pytest-asyncio**
  `>=0.23` → `>=1.4.0`, **pytest-cov** `>=5.0` → `>=7.1.0`, **aioresponses**
  `>=0.7.6` → `>=0.7.9`.
- `requirements.txt` (the Dockerfile's pre-install layer) now also lists
  **anthropic** and **openai** directly, instead of only picking them up via
  the later `pip install /app` step — keeps the Docker layer cache warm when
  only the app package changes.

If any of these updates cause problems, pin back to the 3.0.6 add-on version
to roll back to the prior dependency floors.

## 3.0.6

### AI analysis — world-class accuracy pass

- **Fix custom prompts silently reverting after being cleared in the UI.**
  The car-camera fix in 3.0.5 made `is_car_camera` a true full replace on the
  live analyzer, but per-camera `custom_prompt` was still merged with
  `dict.update()` — clearing a camera's custom prompt in the AI tab saved the
  change to `camera_configs.json` correctly, but the running analyzer kept
  using the last non-empty prompt until the add-on restarted. Descriptions,
  custom prompts, and car-camera flags are now all pushed to the live
  analyzer through dedicated `update_camera_prompts()` / `update_car_cameras()`
  methods that fully replace their mapping, matching the full-replace
  contract `update_camera_descriptions()` already had.
- **Sharpen car-camera distance rules to cut false positives on people
  passing at a distance.** The protected-vehicle rules now key off
  *lingering or contact* versus *simply passing through* rather than raw
  distance alone: someone or something walking, running, or driving past
  without stopping is never flagged regardless of how close their path
  happens to run, while touching/reaching/circling the vehicle — or an
  animal investigating it, or another vehicle stopping close beside it —
  is. The "not suspicious" distance floor also tightened from 5 feet to 3
  feet so genuinely nearby lingering isn't waved through.
- **Fix Moondream Cloud car cameras silently missing animals and second
  vehicles.** The detect-augmented fast path short-circuited to "not
  suspicious" for any frame where `/detect` found zero people — even on a
  car camera where a dog sniffing at the car, or another car stopping right
  beside it, should have been caught. Car-camera frames with no person now
  also check for an animal or a second vehicle near the protected car before
  being written off, and inject the same proximity-hint language used for
  people so the model still gets an evidence-based distance estimate.
- **Scene-baseline "smart brain" now refreshes after a persistent change.**
  The per-camera visual baseline learned in 3.0.5 used a slow exponential
  average (floor alpha 0.05) that could take 45+ clips to catch up after
  something was genuinely added to or removed from a camera's view. Once a
  baseline is established, 5 consecutive ordinary (non-suspicious) clips in
  a row showing elevated deviation are now treated as a real, lasting scene
  change and snap the baseline toward the new normal in one fast blend,
  instead of waiting dozens of samples for the slow steady-state average to
  catch up. A one-off flicker that doesn't repeat 5 times running still
  decays back to the slow EMA as before.
- **Strengthen how per-camera descriptions steer suspicion.** The camera
  "location and purpose" text configured in the AI tab now explicitly
  instructs the model to use that stated purpose to calibrate what counts as
  routine versus worth scrutiny for that specific camera, instead of relying
  on the model to infer scope from the description alone.

## 3.0.5

### AI analysis — full-clip frame coverage

- **Fix frame extraction only sampling the first few seconds of a clip.**
  Blink motion clips can run up to 60 seconds, but `extract_frames` requested
  exactly `max_frames` (or `2 × max_frames` in `smart` mode) frames from
  ffmpeg at the configured `frame_interval` — with the defaults (5 frames,
  2s interval) that's only the first 10–20 seconds. Anything that happened
  later in a longer clip, including the actual point of interest, was never
  extracted or seen by the AI. Extraction now always requests enough frames
  to cover a full 60-second clip regardless of strategy or `max_frames`;
  ffmpeg naturally emits fewer frames for shorter clips, so this only ever
  adds coverage, never cost.
- **`sequential` and `uniform` strategies now down-select their oversampled
  pool.** Since extraction now oversamples to cover the whole clip, all three
  frame strategies need a down-selection step before frames are sent to the
  AI, or the two non-`smart` strategies would send far more frames (and API
  calls) per clip than `max_frames` configures. `smart` and `sequential` both
  use the existing motion-weighted entry/peak/exit picker; the new
  `_select_uniform_frames` evenly spaces `uniform`'s picks across the whole
  extracted pool, preserving its "no motion analysis" contract while fixing
  its coverage.
- **Fix car-camera protection silently reverting after being disabled in the
  UI.** Unchecking every "protected vehicle visible from this camera" box in
  the AI tab persisted the change to `camera_configs.json` correctly, but the
  live analyzer's in-memory car-camera set was only updated when the new
  selection was non-empty — so a running add-on kept applying car-proximity
  rules to a camera until the next restart. `camera_configs.json` is the
  documented single source of truth for `is_car_camera`, so the live analyzer
  now always adopts the saved selection, including clearing it.
- **Broaden car-proximity prompt language to "anyone or anything."** The
  protected-vehicle distance rules only described people approaching the
  vehicle. They now also cover animals and other vehicles stopping, parking,
  or backing in close to the protected vehicle, while keeping the existing
  false-positive guidance that ordinary through-traffic and pedestrians who
  don't stop near the vehicle are not suspicious.

### Configuration — camera name fields

- **Clarify how `ai_camera_prompts`, `ai_camera_descriptions`, and
  `ai_car_cameras` camera names must be entered.** These add-on options are
  free-text fields in the Supervisor's config form — a platform limitation
  of the schema-driven options UI, which can't render a live dropdown of your
  actual Blink camera names. It wasn't clear whether the value you typed had
  to match the camera's exact name in Blink. The option descriptions now say
  explicitly that the name must exactly match your Blink camera name
  (case-sensitive), and point at the add-on's own web UI (**AI tab → Camera
  Configurations**) as the easier way to configure these per camera: it lists
  your actual cameras and lets you set the description, custom prompt, and
  car-protection flag directly against them, with no typing or guesswork.

### AI analysis — smarter frame budget and selection

- **Long clips now get a few bonus frames instead of stretching the same
  budget thinner.** `ai_max_frames`/`ai_frame_interval` are sized around a
  typical short motion clip; applying them unchanged to a clip estimated at
  over 30 seconds spread the same handful of frames across twice the footage,
  risking gaps in the AI's view of what happened. Clips estimated at 30
  seconds or less still use exactly the configured `max_frames`; anything
  longer now gets `max_frames + 2`, a small enough bump to keep token usage
  in check while giving longer clips a real chance at full coverage.
- **`smart`/`sequential` frame selection now spreads its picks across the
  whole clip instead of clustering around a single motion burst.** Previously
  the down-selector picked the single highest-motion frame plus whichever
  other frames had the next-highest motion-diff scores — for a clip with one
  concentrated burst of motion (e.g. a car passing through frame), most or
  all of the "extra" picks beyond first/peak/last could bunch up around that
  same moment, leaving the rest of the clip unrepresented. Frame selection
  now enforces a minimum spacing between selected frames so picks are spread
  across the timeline, falling back to the old unconstrained behavior only
  when the raw frame pool is too small to space picks out.

### AI analysis — visual scene baseline ("smart brain")

- **New: per-camera visual scene baseline learns what a camera's background
  normally looks like.** Blink cameras are stationary, so a given camera's
  clips almost always frame the same porch, driveway, or yard. Building on
  the existing time-of-day/frequency "Smart Security Brain" anomaly score,
  the analyzer now also reduces each clip's opening frame to a small
  grayscale thumbnail and blends it into a running per-camera baseline
  (`camera_scene_baselines` table). Once a camera has enough history (20
  clips), each new clip is compared against its baseline; a frame that looks
  like the camera's normal, empty background reinforces a calm read of the
  activity, while a frame that looks visually different from the norm (a
  package, a parked vehicle, an obstruction) is flagged in the prompt as
  worth a closer look. The baseline only learns from clips the AI did not
  flag as suspicious, so a genuine intruder or anomaly can't teach the
  system to treat itself as normal.

### AI analysis — reduced false positives, more professional tone

- **The AI now explicitly classifies people, vehicles, and animals before
  describing them**, instead of leaving subject identification implicit —
  reducing cases where a passing car's motion got described in
  person-oriented language or vice versa.
- **Ordinary passing traffic is now described as just that.** A car that
  drives up or down the street without stopping, parking, or slowing near a
  person or entryway is described plainly (e.g. "a car drove up the
  street"), never as being "near" the protected vehicle, a person, or
  anything else in frame — that language is now reserved for cases where a
  person, vehicle, or animal actually stops or lingers close to something.
  This applies both generally and to the protected-vehicle distance rules.
- **Refined tone: calm, factual, professional security-analyst language
  throughout.** The prompt now explicitly asks the model to state only what
  is observable, avoid speculation or alarmist wording, and reserve
  "suspicious" for genuine cause for concern, aiming to cut down on
  false-positive alerts from routine activity described in dramatic terms.

## 3.0.4

### Bug fixes

- **Fix car/driveway language leaking onto cameras that can't see the car.**
  Leaving the AI tab's "car camera" checkboxes unset for a camera makes
  `car_cameras` empty, which is documented as "applies to all cameras" — but
  the OUTPUT RULES block in the analysis prompt unconditionally seeded the
  model with a car/driveway example phrase regardless of which camera actually
  took the clip. A camera like Front Door, which has no vehicle in its field
  of view, could still get car-distance language in its description. The
  prompt now states explicitly when a camera does not view the protected
  vehicle, and only uses the car-distance example phrase for cameras where the
  vehicle distance rules actually apply.
- **Fix mobile web UI cut-off elements.** On narrow Android viewports the top
  navigation bar didn't wrap, so the rightmost buttons (Refresh/Sync) were
  clipped by the page's `overflow:hidden`. The nav now wraps onto a second row
  below 600px width, the toast notification no longer risks spilling past the
  left edge on very narrow screens, and grid layouts (clip grid, status cards,
  usage cards, AI cards) now shrink below their minimum column width instead
  of overflowing on viewports narrower than that minimum.

## 3.0.3

### Bug fixes

- **Fix local-storage sync crash.** The Blink API returns `size` as a string in
  the local-storage manifest.  Dividing it by `1024` for the log message raised
  `unsupported operand type(s) for /: 'str' and 'int'`, which caused every
  local-storage clip download to fail silently.  The value is now cast to `int`
  before the division.
- **Widen 2FA verification modal.** The "Verify" button was partially cut off at
  `max-width: 420px`; bumped to `480px` so the button is always fully visible.

### Dependencies

- Bumped minimum **blinkpy** requirement to `>=0.25.7`.  The 0.25.7 release
  initialises `response_text = ""` to prevent an `UnboundLocalError` on
  unexpected status codes in the OAuth login flow.

## 3.0.2

### Moondream Cloud — fine-tuning support

- **`MoondreamFineTuneManager` class.** A complete HTTP API wrapper for the
  Moondream Cloud fine-tuning API, enabling programmatic management of
  fine-tuning workflows entirely in the cloud (no local GPU required).
  Supported operations:
  - `create_finetune(name, rank)` — create a LoRA fine-tune (rank 8/16/24/32)
  - `list_finetunes()` / `get_finetune(id)` / `delete_finetune(id)` — manage
    fine-tune lifecycle
  - `generate_rollouts(finetune_id, image, question, num_rollouts, ...)` —
    generate multiple model outputs for scoring; supports `query`, `point`, and
    `detect` skills; automatic reward computation via `ground_truth`
  - `train_step(finetune_id, request, rollouts, rewards, mode, lr)` — execute
    one RL (reinforcement learning) or SFT (supervised fine-tuning) training
    step
  - `save_checkpoint(id)` / `list_checkpoints(id)` / `delete_checkpoint(id, step)`
    — checkpoint management
  - `log_metrics(id, step, metrics)` — record custom evaluation metrics
  - `get_model_id(finetune_id, step)` — static method that returns the
    inference model identifier (`moondream3-preview/{id}@{step}`) for use
    with `MoondreamCloudAnalyzer`

- **Fine-tuned model inference in `MoondreamCloudAnalyzer`.**  A new
  `finetune_model` parameter (also exposed in `create_analyzer()` as
  `moondream_finetune_model`) routes all `/query` and `/detect` requests to a
  custom fine-tuned checkpoint instead of the base `moondream3-preview` model.
  Build the value with `MoondreamFineTuneManager.get_model_id()` after
  training.  `model_name()` and `fetch_models()` both reflect the fine-tuned
  model when it is configured.

## 3.0.1

### AI analysis — improved responses and prompts

- **Fixed: internal spatial data leaking into descriptions.** AI responses were
  including raw technical terms like "bounding box overlaps", "normalised gap
  0.021", and "18.4% of the frame width" verbatim in the user-visible
  description.  All SPATIAL DATA context injected for Moondream Cloud is now
  labelled as `[INTERNAL PROXIMITY HINT — use for reasoning only]` so models
  treat it as internal context and write plain-English descriptions instead.

- **Enhanced prompt with explicit plain-language rule.** Every prompt now ends
  with an `OUTPUT RULES` section instructing the AI to write the description
  in natural language ("about 2 feet from the car") and never quote technical
  terms such as "bounding box", "normalized", "frame percentage", or "spatial
  data".

- **Anthropic: system prompt now used.** Claude models receive a dedicated
  `system` prompt separating role/format instructions from user content,
  improving JSON compliance and preventing internal analysis terms from
  appearing in descriptions.  `max_tokens` reduced to 512 (sufficient for
  a short JSON response).

- **OpenAI: system message + JSON object mode.** GPT-4o, GPT-4.1, and
  GPT-4-Turbo models now receive a system message with role and output rules
  and use `response_format: json_object` to guarantee valid JSON output.
  Image detail bumped from `"auto"` to `"high"` for better scene analysis.
  `max_tokens` reduced to 512.

- **Ollama: JSON format mode + system prompt.** The `/api/generate` payload
  now includes `"format": "json"` (forces valid JSON output on Ollama ≥ 0.1.9)
  and a `"system"` field with role and output rules.

- **Improved default AI prompt.** The built-in base prompt in `config.yaml`
  and `config.py` is rewritten as a clear step-by-step instruction that
  emphasises natural-language output and avoids ambiguous phrasing.

### Camera configuration — per-camera UI improvements

- **Car-camera checkbox in the AI tab.** Each camera card in the "Camera
  Configurations" section (AI tab → Camera Configurations) now shows a
  **"Protected vehicle visible from this camera"** checkbox.  Checking it
  enables car-proximity alert rules for that camera without editing
  `config.yaml`.  The setting is saved to `/data/camera_configs.json` and
  applied immediately without restart.

- **Car cameras now loaded from the web UI on startup.** Previously the
  `ai_car_cameras` list was only read from `options.json` at boot.  On startup,
  the add-on now loads camera flags set via the web UI (`is_car_camera: true`
  entries in `camera_configs.json`) and uses those as the authoritative source;
  `options.json` is kept as a backward-compatible fallback.

- **Custom prompts from the web UI now survive restarts.** Per-camera custom
  prompts set via the Camera Configurations section were only applied when saved
  and were lost on add-on restart.  They are now loaded from
  `camera_configs.json` on startup alongside descriptions and car-camera flags.

- **Single source of truth for per-camera settings.** `camera_configs.json`
  (editable via the AI tab web UI) is now the primary source for descriptions,
  custom prompts, and car-camera flags.  `ai_camera_descriptions` and
  `ai_camera_prompts` in `options.json` remain as fallbacks for cameras not
  yet configured in the web UI.

## 3.0.0

### New features — Smart Security Brain

- **Behavior memory baseline.** The add-on now records per-camera hourly event
  frequency and average clip duration in SQLite every time a clip is downloaded.
  This data is used to compute an *anomaly score* (0.0–1.0) for every clip that
  goes through AI analysis, answering: "Is this event unusual for this camera at
  this time of day?"

- **Anomaly-aware AI prompts.** When a clip scores ≥ 0.6 on the anomaly scale
  the prompt automatically includes a **BEHAVIOR ALERT** flag with the score,
  telling the model to apply heightened scrutiny.  After ~30 events per camera
  the system activates; before that it stays silent to avoid false positives on
  new installs.

- **Time-of-day context in every prompt.** Every AI call now includes the
  clip's local time label ("early morning", "evening", "night", etc.) derived
  from the clip timestamp, so the model can calibrate what constitutes
  suspicious behaviour for that time.

- **Smart frame selection (new default).** `ai_frame_strategy: "smart"` (new
  default) extracts 2× `ai_max_frames` candidates then uses PIL inter-frame
  motion-diff to select the *entry* frame, *peak-motion* frame, and *exit*
  frame.  This delivers better coverage of the full event with the same or
  fewer frames sent to the AI.

- **Sequential per-frame analysis mode.** `ai_frame_strategy: "sequential"`
  analyses each frame individually via separate AI calls and returns the most
  alarming result (suspicious > non-suspicious; higher confidence when tied).
  This mode works for **all six providers** and produces sharper results when
  the AI performs better on individual images than on batches.

- **`anomaly_score` stored on every analysis result.** The computed anomaly
  score is now persisted in `analysis_results.anomaly_score` and included in
  every `AnalysisResult` dict returned by the API, so you can query and filter
  by it.

- **Reduced frame size: 640 px width.** The ffmpeg extraction command now uses
  `scale=640:-1` (down from 1280) — the single biggest per-frame token cost
  reduction.  Frame selection via smart mode offsets any quality loss by
  ensuring only the most informative frames are sent.

- **`ai_frame_strategy` config option.** New `options` key with three choices:
  `"smart"` (default), `"sequential"`, or `"uniform"` (legacy behaviour).
  Documented in `config.yaml` and exposed in the schema.

- **Camera-scoped car-protection rules (`ai_car_cameras`).** New config key
  accepts a list of camera names.  When set, the PROTECTED VEHICLE distance
  rules are only injected into prompts for those cameras.  Cameras not in the
  list use only their own description, preventing false positives like
  "person near the vehicle" on cameras that can't see the car.  Leave empty
  (default) for backward-compatible all-camera behaviour.

- **Modal AI panel shown immediately on page load.** Previously the AI analysis
  header would not appear in the clip modal until the user visited the AI tab,
  because the enabled-state check was deferred.  AI status is now fetched at
  boot so the panel header shows up on the very first clip the user opens.

- **Moondream Cloud: reasoning mode enabled.** All `/query` requests now
  include `"reasoning": true`, enabling multi-step spatial analysis (proximity
  estimates, evasive behaviour detection).  Per Moondream docs this adds
  10-20 % latency with no extra cost.

- **Moondream Cloud: estimated token tracking.** The Moondream API does not
  return usage statistics.  The add-on now accumulates *estimates*
  (256 image tokens + prompt text tokens per frame, plus answer text tokens
  for completion) so the AI usage table shows approximate figures instead
  of N/A.  A note in the UI clarifies these are estimates.

- **OpenAI token counts now shown in usage table.** The UI was erroneously
  hiding token stats for the OpenAI provider even though the API returns
  exact counts.  Fixed.

## 2.9.0

### New features

- **Multi-frame analysis for Moondream Cloud and Local.** Previously only the
  middle frame of a clip was sent to Moondream. Now every extracted frame is
  analysed individually and the most alarming result (suspicious over
  not-suspicious; higher confidence when tied) is returned. The Moondream Cloud
  path respects the 2 req/s rate limit with a 0.55 s inter-frame delay.

- **Improved AI prompt with distance estimates.** The default `ai_prompt` and
  the car-proximity block now ask the model to explicitly estimate the distance
  between any person and a protected vehicle (e.g. "approximately 1.5 feet from
  the driver-side door"). Strict distance thresholds (1 ft, 2 ft, 5 ft) are
  enforced: `suspicious=true` is only set when the person is genuinely close.

- **Raised `ai_max_frames` cap to 100.** The default increased from 3 to 5 and
  the maximum allowed value increased from 10 to 100, enabling thorough analysis
  of longer clips.

- **Per-camera descriptions (`ai_camera_descriptions`).** Each camera can now
  have a plain-text description of its location and purpose that is included in
  the AI prompt. Descriptions can be set in `options.json` via
  `ai_camera_descriptions` or at runtime through the new Camera Configurations
  panel in the web UI.

- **Camera Configurations panel in the AI tab.** A new section in the web UI
  lists every known camera and lets you type a description per camera.
  Changes are saved to `/data/camera_configs.json` and take effect immediately
  without restarting the add-on.

- **Improved frame extraction quality.** Frames are now extracted at
  `scale=1280:-1` and JPEG quality `-q:v 2` (up from `-q:v 5`), providing
  sharper images for AI analysis.

- **Descriptive config comments.** Every AI-related setting in `config.yaml`
  now includes an explanatory comment describing what it does and its valid
  range.

## 2.8.8

### Bug fixes

- **Account lockout prevention.** When Blink rejects invalid credentials the
  add-on now stops retrying immediately and logs a clear "fix username/password
  and restart" message.  Previously it retried indefinitely with the same bad
  credentials, which could trigger Blink's fraud-detection lockout.  Transient
  network errors and 2FA timeouts are still retried as before.

- **Moondream Cloud: confidence always 0.0 in Discord.** Small models like
  Moondream often return `"confidence": 0.0` even when flagging suspicious
  activity because they don't calibrate confidence scores.  The response parser
  now detects this case and derives a non-zero confidence via keyword matching
  (defaulting to 0.5 when no keywords match), so Discord embeds and alerts show
  a meaningful value instead of "0%".

- **Moondream Cloud pricing corrected.** Fetch-models now reports the correct
  Moondream Cloud pricing: $0.30/$2.50 per 1M input/output tokens, sourced from
  https://docs.moondream.ai/pricing/.

### New features

- **Silent no-suspicious-activity logs.** Analysis results that are not
  suspicious are now logged at DEBUG level instead of INFO, reducing noise.
  Suspicious results continue to log at INFO with the confidence score and a
  summary snippet.

- **Minimum confidence threshold (`ai_min_confidence`).** Set this to e.g.
  `0.3` to suppress notifications for low-confidence detections.  Clips are
  still analysed and stored; only the alert dispatch is gated.  Default is
  `0.0` (no change in behaviour).

- **Per-camera AI prompts (`ai_camera_prompts`).** Cameras that do not point
  directly at the car can now use a different prompt from the one used for the
  driveway/car camera.  Each entry is `{camera: "Camera Name", prompt: "..."}`;
  cameras not listed fall back to `ai_prompt`.

- **Improved car-proximity detection.** When `ai_car_description` is set the
  prompt now explicitly instructs the AI to flag as suspicious anyone who comes
  within 1-2 feet of the vehicle, even when their intent is unclear.  Previously
  the instruction only asked to "pay special attention" to the car, which missed
  close-proximity events.

- **Updated default `ai_prompt`.** The built-in prompt now requests a minimum
  confidence of 0.1 (instead of 0.0) and adds the phrase "Respond ONLY in JSON"
  to reduce the chance of the model including extra text that breaks JSON parsing.

## 2.8.7

### New features

- **OpenAI AI provider.** A sixth AI provider is now available.
  Set `ai_provider: openai` and supply your `openai_api_key` from
  [platform.openai.com](https://platform.openai.com).  Any OpenAI vision model
  is supported (GPT-4o, GPT-4.1, GPT-4-Turbo, and variants) — use the **Fetch
  Models** button in the AI tab to browse models pulled live from the OpenAI API.
  `gpt-4o-mini` is selected by default as the most cost-effective option.

- **Model selector for OpenAI.** The model-picker dropdown is shown when the
  OpenAI provider is selected.  Clicking **Fetch Models** lists all available
  vision-capable GPT models with their pricing so you can pick the right balance
  of quality and cost.

- **Estimated API cost for OpenAI.** The AI Usage tab shows an **Estimated Cost**
  stat when the OpenAI provider is active and token data is available.  Cost is
  calculated from cumulative prompt and completion token counts multiplied by the
  model's per-token rate.

- **Clear error messages for invalid OpenAI credentials.** If an OpenAI API key
  is invalid or lacks permission, the add-on logs `AuthenticationError` and
  `PermissionDeniedError` messages that say exactly what went wrong and direct the
  user to check `openai_api_key` in the add-on settings.

- **OpenAI: client-side frame resizing.** JPEG frames are resized to a maximum of
  2048 px on the long side before being sent to the OpenAI API, matching OpenAI's
  server-side cap and reducing upload bandwidth for high-resolution cameras.

- **OpenAI: full error handling.** `RateLimitError`, `BadRequestError`,
  `APIConnectionError`, and `APIStatusError` are all caught and logged with
  clear messages, consistent with the Anthropic provider.

- **README: OpenAI setup guide.** Step-by-step setup instructions for the OpenAI
  provider have been added to the repository README alongside the existing guides
  for Ollama, Moondream, and Anthropic.

### Dependencies

- **openai** added (`>=1.0.0`) — required for the new OpenAI provider.

## 2.8.6

### New features

- **Anthropic (Claude) AI provider.** A fifth AI provider is now available.
  Set `ai_provider: anthropic` and supply your `anthropic_api_key` from
  [console.anthropic.com](https://console.anthropic.com).  Any Claude vision
  model is supported — use the **Fetch Models** button in the AI tab to browse
  models pulled live from the Anthropic API.  `claude-haiku-4-5` is selected by
  default as the most cost-effective option.

- **Model selector for Anthropic.** The model-picker dropdown (previously
  shown only for Ollama providers) is now also displayed when the Anthropic
  provider is selected.  Clicking **Fetch Models** lists all available Claude
  models with their pricing so you can pick the right balance of quality and cost.

- **Estimated API cost for Anthropic.** The AI Usage tab now shows an
  **Estimated Cost** stat when the Anthropic provider is active and token data
  is available.  Cost is calculated from cumulative prompt and completion token
  counts multiplied by the model's per-token rate, giving you a running total
  without needing to log into the Anthropic dashboard.

- **Clear error messages for invalid credentials.** If an Anthropic API key is
  invalid or lacks permission, the add-on now logs `AuthenticationError` and
  `PermissionDeniedError` messages that say exactly what went wrong and direct
  the user to check `anthropic_api_key` in the add-on settings.  Health-check
  failures for all providers already followed this pattern; Anthropic is now
  consistent with them.

- **All config options now have descriptions.** Every option in `config.yaml`
  now has an inline comment explaining what it does, including the previously
  undocumented `download_local_storage` setting (downloads clips stored on the
  USB drive attached to the Blink Sync Module — clips still transit via the
  Blink cloud even though they live on local hardware).

- **`ollama_cloud_api_key` exposed in config.yaml.** The Ollama Cloud API key
  was handled in code since v2.8.3 but was missing from the `options` and
  `schema` sections of `config.yaml`, making it invisible in the HA add-on UI.
  It is now correctly listed as a `password?` field.

### Improvements

- **Anthropic: client-side frame resizing.** JPEG frames are now resized to a
  maximum of 1568 px on the long side before being sent to the Anthropic API.
  This matches Anthropic's own server-side cap, reduces upload bandwidth for
  high-resolution cameras, and keeps image token counts predictable.

- **Anthropic: richer error handling.** `RateLimitError` (HTTP 429) now logs a
  clear "rate limit hit" warning instead of falling through to the generic
  handler.  `BadRequestError` (HTTP 400, e.g. unsupported model or image
  format) logs the API's own error message and hints to check the model setting.
  `APIConnectionError` (network failures reaching api.anthropic.com) is now
  caught and logged separately from generic exceptions.

- **yamllint configuration.** Added `.yamllint` at the repository root with a
  120-character line-length limit (up from the yamllint default of 80) so that
  `yamllint .` passes without reformatting `config.yaml`.

- **README: AI provider setup guides.** The repository README now includes
  step-by-step setup instructions for each AI provider (Ollama, Ollama Cloud,
  Moondream Cloud, Moondream Local, and Anthropic Claude), plus a Feature
  Requests section pointing to the GitHub issue tracker.

### Dependencies

- **anthropic** bumped from `>=0.50.0` to `>=0.100.0` — the 0.50 floor was
  approximately one year behind the current release.
- **aiohttp** bumped from `>=3.9.0` to `>=3.11.0`.
- **aiofiles** bumped from `>=23.2.1` to `>=24.1.0`.
- **aiosqlite** bumped from `>=0.20.0` to `>=0.21.0`.
- **python-slugify** bumped from `>=8.0.1` to `>=8.0.4`.
- **aiosmtplib** bumped from `>=2.0.0` to `>=3.0.0`.
- **Pillow** bumped from `>=10.0.0` to `>=11.0.0`.

## 2.8.5

### Bug fixes

- **Fixed spurious 2FA prompts after HA server restart with no SMS from Blink.**
  The `blinkpy_compat.py` compatibility patch replaced blinkpy's `oauth_signin`
  with a simplified version that treated *any* HTTP 202 response from Blink's
  OAuth signin endpoint as a 2FA challenge.  Blinkpy 0.25.6+ correctly inspects
  the JSON response body — only returning "2FA required" when the body contains
  `tsv_state`, `tsv_methods`, or `next_time_in_secs`.  On HA server restart,
  when the network is still stabilising, Blink's signin endpoint can return 202
  without those fields (a transient non-2FA response).  The old patch would
  immediately display the 2FA overlay even though Blink never sent a verification
  code, leaving the user with a prompt they could not complete.  After the 600 s
  timeout the add-on retried and showed the prompt again — repeating
  indefinitely.

  The patch now performs the same body inspection as blinkpy 0.25.7.  A 202
  without the 2FA indicator fields is treated as a login failure (not a 2FA
  challenge), so the add-on retries the connection and recovers once the network
  is fully up, rather than getting stuck in a 2FA loop.

- **Fixed broken info-page link in the HA add-on repository.**  The `url`
  field in `config.yaml` used a YAML block scalar (`>-`) split across two
  lines, which YAML joins with a space.  HA URL-encodes that space as `%20`,
  producing an invalid link
  (`…/tree/main/%20blink_clip_downloader`).  The field is now a plain
  quoted string pointing directly to the repository root:
  `https://github.com/brianbaggs35/ha-blink-clip-downloader`.

- **Fixed `ollama_cloud` missing from the HA add-on `ai_provider` schema.**
  The `ollama_cloud` provider was added in 2.8.3 but the `config.yaml` schema
  still listed only `ollama|moondream_cloud|moondream_local`.  Users who set
  `ai_provider: ollama_cloud` would see a configuration validation error when
  saving the add-on options.  The schema now reads
  `ollama|ollama_cloud|moondream_cloud|moondream_local`.

### Dependency updates

- **blinkpy 0.25.7** — minor upstream fix that initialises `response_text = ""`
  before the error-logging path in `oauth_signin`, preventing a potential
  `UnboundLocalError` when the signin endpoint returns an unexpected status code.
  Our compatibility patch already avoided this code path, so the change is a
  belt-and-suspenders improvement.  `requirements.txt` and `pyproject.toml` now
  pin `blinkpy>=0.25.7`.

## 2.8.4

### Fixes

- Correct version strings across all package files so the Docker image is
  tagged and published correctly.

## 2.8.3

### New features

- **Ollama Cloud provider (`ollama_cloud`).** A fourth AI provider is now
  available that targets the [Ollama Cloud API](https://api.ollama.com).
  Set `ai_provider: ollama_cloud` and supply your API key via
  `ollama_cloud_api_key`.  The cloud provider uses the identical Ollama API
  (same `/api/generate` and `/api/tags` endpoints) so model selection,
  token counting, and vision-model auto-ranking all work exactly as with the
  local provider.

- **Ollama local over LAN.** The `ollama` provider already supported any
  URL, but this is now explicitly documented: set `ollama_url` to
  `http://<device-ip>:11434` to route analysis to an Ollama instance running
  on another device on your local network.

- **Per-clip AI analysis panel.** Each clip modal now includes a collapsible
  🤖 **AI Analysis** section.  Click to expand and see the suspicion badge,
  confidence score, AI summary, and model/timestamp.  An **Analyze Now**
  button lets you trigger analysis for any clip on demand, and a
  **Re-analyze** button re-runs it.  The full raw AI response is available
  via a **Full response** toggle.  The panel is hidden when AI is disabled.

- **Test Analysis button.** The AI Connection card on the AI tab now has a
  🔬 **Test Analysis** button.  It picks the most recently downloaded clip,
  runs a full analysis, and displays the result inline — confirming the AI
  backend is reachable and working end-to-end.

### Improvements

- Provider labels in the UI now distinguish between
  **Ollama (Local/LAN)** and **Ollama Cloud** so it is always clear which
  backend is active.
- The AI Usage tab correctly shows token counts for both `ollama` and
  `ollama_cloud` and hides the token columns for providers that do not
  report them (`moondream_cloud`, `moondream_local`).
- Startup log now reports the AI provider name and model together, making
  it easier to confirm which backend was selected.

## 2.8.2

### New features

- **AI Usage tab.** A new **📊 AI Usage** tab sits between Status and Automations
  and shows per-provider token usage statistics:
  - **Ollama** — total prompt tokens, completion tokens, and a per-model breakdown
    (extracted from the Ollama API's `prompt_eval_count` / `eval_count` fields).
  - **Moondream Cloud** — clip analysis count with a note about billing on
    moondream.ai (the Cloud API does not expose token counts).
  - **Moondream Local** — inference count only (no token tracking for on-device
    inference).

- **Token usage persisted to the database.** `tokens_prompt` and `tokens_completion`
  columns are added to the `analysis_results` table.  Existing databases are
  migrated automatically on start-up (non-destructive `ALTER TABLE` with a
  safe-ignore guard for the already-migrated case).

- **`/api/ai/usage` REST endpoint.** Returns per-model token totals and the
  current provider/model — powers the new UI tab and is available for
  external dashboards.

### Improvements

- Verified **blinkpy 0.25.6** 2FA handling: `blinkpy_compat.py` is correctly
  retained as a belt-and-suspenders patch.  `requirements.txt` pins
  `blinkpy>=0.25.6` which includes the native HTTP 202 fix (PR #1231); the
  compat patch is idempotent and harmless when running on the fixed version.

- Confirmed AI analysis disabled mode works correctly: all UI tabs render
  without errors when `ai_analysis_enabled: false`, and the AI Usage tab
  shows a helpful "no data" message until the first analysis run.

## 2.8.1

### Bug fixes

- **Fixed `moondream_local` packages not surviving container restarts.** The
  web-UI installer now installs the `moondream` package into
  `/data/moondream_packages` (a persistent HA data volume) via
  `pip install --target`.  Both the startup path (`__main__.py`) and the
  install-check helper add that directory to `sys.path` at runtime, so the
  installed model is available across restarts without re-running the
  installer.

- **Fixed `moondream_local` install hanging on aarch64 (Raspberry Pi).** The
  `moondream` package has no pre-built wheels for `aarch64` musllinux and its
  TVM dependency compilation hangs indefinitely on that platform.  The install
  endpoint now returns HTTP 422 with a clear explanation on unsupported
  architectures, and the Dockerfile skips the build-time install on non-amd64
  targets.

- **Added architecture guard in the UI.** When `moondream_local` is selected
  on a non-x86_64 host the AI tab now shows an *"unsupported architecture"*
  notice with guidance to use `moondream_cloud` or `ollama` instead, rather
  than displaying the install button.

## 2.8.0

### New features

- **Three AI analysis providers.** `ai_provider` now controls which backend
  is used to analyse camera clips:

  - `ollama` *(default, existing behaviour)* — sends frames to a
    remote/local Ollama server.  The URL and model are set via `ollama_url`
    and `ollama_model`.  The model picker in the UI now shows **only
    vision-capable models** (llava, moondream, minicpm-v, bakllava, etc.);
    text-only models are filtered out.

  - `moondream_cloud` — sends the clip's middle frame to the
    [Moondream Cloud API](https://docs.moondream.ai/api).  Requires a free
    API key (`moondream_api_key`). Handles rate-limit (HTTP 429) and invalid-
    key (HTTP 401) errors with clear log messages.

  - `moondream_local` — runs the **Moondream 0.5B INT8** model directly on
    the Raspberry Pi 5 (or any host running the add-on) using the `moondream`
    Python package.  The model file (~430 MB) is downloaded automatically on
    first use; subsequent starts reuse the cached copy.  Inference runs in a
    thread executor so the asyncio loop is never blocked.

- **AI status on the Status page.** The Status tab now shows an *AI Analysis*
  card with provider name, online/offline status, model, pending queue count,
  and suspicious-clip count — no need to navigate to the AI tab for a quick
  health overview.

- **Errors from all AI providers appear in the add-on logs** with appropriate
  log levels (`WARNING` for transient failures, `ERROR` for configuration
  problems).

### Dependency updates

- **blinkpy 0.25.6** — PR #1231 natively fixes the HTTP 202 / 2FA issue that
  our `blinkpy_compat.py` patch worked around.  The patch is kept as
  belt-and-suspenders but is now redundant.
- Added `moondream>=0.0.5` and `Pillow>=10.0.0` (required by the local
  provider).
- Dockerfile: added `jpeg-dev zlib-dev` Alpine packages (Pillow build deps).

## 2.7.2

### Bug fixes

- **Fixed clip thumbnails not appearing in the Library tab.** With
  `download_thumbnails: true`, the add-on previously only saved a thumbnail
  if Blink's `/media/changed` API returned a `thumbnail` URL for the clip —
  but that field is `null`/absent for most clips on current Blink accounts,
  so no `.jpg` was ever written and every clip fell back to the generic 🎬
  placeholder.

  Thumbnails are now generated locally with `ffmpeg` (first frame of the
  downloaded `.mp4`) immediately after each clip is saved, independent of
  what Blink's API provides. `ffmpeg` has been added to the add-on image.

- **Added a thumbnail backfill for existing libraries and reinstalls.** On
  every poll cycle, a few clips (5 by default) that are missing a `.jpg`
  thumbnail are backfilled by extracting a frame from their already-downloaded
  `.mp4`. This fills in thumbnails for clips downloaded before
  `download_thumbnails` was enabled, and — because clip files in
  `/share/blink-clips` persist across uninstall/reinstall and are re-scanned
  into the database on startup — for clips re-imported after a reinstall too.

### Tests

- `test_downloader.py` — `_generate_thumbnail` (success via real ffmpeg,
  skips when the thumbnail already exists or the video is missing, handles a
  missing `ffmpeg` binary and a non-producing ffmpeg run) and
  `backfill_thumbnails` (disabled config, no database, respects the
  per-cycle limit, only generates for clips missing a thumbnail).
- `test_app.py` — `_poll_cycle` calls `backfill_thumbnails` with the
  configured per-cycle batch size.

## 2.7.1

### Bug fixes

- **Fixed "Login failed" with no 2FA prompt, even with correct credentials
  and a valid SMS code.** After the cookie-jar fix in 2.7.0, some Blink
  accounts still got an immediate `Login failed` on the very first login
  attempt, with no 2FA prompt ever shown — yet Blink still sent an SMS
  verification code.

  The cause is upstream: blinkpy 0.25's `oauth_signin()` only recognizes an
  HTTP `412` response as "2FA required". Blink's sign-in endpoint now
  returns HTTP `202 Accepted` (with a JSON body describing the available
  SMS/voice/WhatsApp verification methods) for these accounts. blinkpy
  doesn't recognize `202`, falls through to `return None`, and
  `Auth._oauth_login_flow()` logs `Login failed` and aborts *before* raising
  `BlinkTwoFARequiredError` — so the add-on never gets to prompt for the
  code Blink just texted
  (see [fronzbot/blinkpy#1233](https://github.com/fronzbot/blinkpy/issues/1233)
  and [fronzbot/blinkpy#1230](https://github.com/fronzbot/blinkpy/issues/1230),
  both open/unfixed as of blinkpy 0.25.5).

  The add-on now patches `blinkpy.api.oauth_signin` at startup
  (`blinkpy_compat.py`) so a `202` response is treated the same as `412`,
  letting the existing 2FA prompt/submission flow run as designed. This
  workaround can be removed once a fixed blinkpy release is adopted.

### Tests

- `test_blinkpy_compat.py` — `oauth_signin` returns `"2FA_REQUIRED"` for
  HTTP `202` (and still for `412`), `"SUCCESS"` for redirect statuses, and
  `None` otherwise; the patch is applied exactly once and is idempotent.

## 2.7.0

### Bug fixes

- **Fixed "Login failed" from blinkpy's OAuth v2 flow with correct
  credentials.** blinkpy 0.25's OAuth v2 / PKCE login chains several
  requests to `api.oauth.blink.com` — an authorization request, fetching the
  sign-in page (which sets session cookies and embeds a CSRF token), then
  POSTing the username/password/CSRF token — and relies on the cookies set
  by the earlier steps being sent back on that final POST.

  The add-on created its `aiohttp.ClientSession` with aiohttp's default
  ("safe") cookie jar, which can decline to store or return some of those
  cookies. Without them, Blink's sign-in endpoint doesn't recognize the
  request as part of the same flow and returns a response that's neither a
  success redirect nor a 2FA challenge, so blinkpy logs `Login failed` /
  `Cannot setup Blink platform` and the add-on reports "Blink rejected the
  configured username/password" — even when the credentials are correct
  (see [fronzbot/blinkpy#1229](https://github.com/fronzbot/blinkpy/pull/1229)).

  `_get_session()` now creates the session with
  `aiohttp.CookieJar(unsafe=True)`, matching how a real browser/app client
  handles cookies for this flow and letting the OAuth steps share state as
  intended.

### Tests

- `test_get_session_uses_unsafe_cookie_jar` — `_get_session()` returns a
  session whose cookie jar has `unsafe=True`.

## 2.6.9

### Bug fixes

- **Fixed Blink rejecting valid credentials (and 2FA codes) on retry.**
  blinkpy's OAuth v2 / PKCE login flow identifies this installation to Blink
  with a per-device `hardware_id`, and generates a brand new random one for
  every `Auth()` instance that isn't given one. Cached tokens (including
  `hardware_id`) are only written to `/data/auth_credentials.json` after a
  *successful* login, so on a fresh install — or after any failed login —
  every retry presented Blink with a completely new, never-seen "device"
  trying to sign in with the same username/password. Repeatedly
  "registering" new devices for the same account in a short window is a
  classic credential-stuffing signal, and could cause Blink to reject
  otherwise-correct credentials outright, or invalidate a 2FA challenge
  before the code entered in the web UI could be verified (producing
  "authentication failed" even with a correct, freshly received code).

  `connect()` now generates a `hardware_id` once and persists it to
  `/data/blink_hardware_id.txt`, reusing it for every login attempt —
  including retries after a failed/expired login and across add-on restarts
  — so this installation always presents the same device identity to Blink.

- **Verified passwords containing special characters are used as configured.**
  Added regression tests that drive `connect()` with a password containing
  symbols (`p@ss!w0rd#123$%^&*()`) and confirm it reaches blinkpy's
  `login_data` unchanged.

### Tests

- `test_connect_generates_and_persists_hardware_id`,
  `test_connect_reuses_persisted_hardware_id`,
  `test_connect_adopts_hardware_id_from_auth_cache` — cover the new stable
  `hardware_id` persistence across fresh logins, retries, and cached-token
  logins.
- `test_connect_passes_through_password_with_symbols` — a password with
  symbols reaches `Auth(login_data=...)` unchanged.
- Fixed a flaky `test_falls_back_to_mtime_when_no_timestamp_in_filename` —
  on some filesystems `stat().st_mtime` can be a few milliseconds ahead of
  `datetime.now()` due to clock-source skew between the filesystem and wall
  clock; the assertion now allows a 1 s tolerance on both bounds.

## 2.6.8

### Bug fixes

- **The 2FA prompt no longer disappears without explanation.** The web UI
  polls `/api/auth/status` and opens the "Two-Factor Authentication" overlay
  while `auth_state` is `"needs_2fa"`. However, if the code wasn't submitted
  in time (the 600 s `two_fa_timeout`) — or the account setup after a
  successful 2FA submission failed — `auth_state` becomes `"error"`. The
  overlay-closing logic ran *before* the error-message block, so the overlay
  silently closed with no indication of what happened, right as the add-on
  was about to retry (and request a fresh code). From the user's
  perspective, the 2FA prompt appeared to vanish entirely.

  `checkAuthStatus()` now treats `"needs_2fa"` and `"error"` as the two
  states that keep the overlay open: on `"error"` it shows
  `auth_message` (e.g. "Verification code not provided within 600s.") in
  the dialog and re-enables the "Verify" button, instead of closing the
  overlay. The "Signed in to Blink ✓" toast and library refresh now also
  fire when recovering from `"error"` (not just `"needs_2fa"`), so a
  successful retry is reflected in the UI.

### Maintenance

- **Full operational review of the add-on.** Every module (`__main__.py`,
  `config.py`, `app.py`, `downloader.py`, `media_server.py`, `digest.py`,
  `database.py`, `storage.py`, `archiver.py`, `tracker.py`, `manifest.py`,
  `notifier.py`, `event_watcher.py`, `library_scanner.py`) plus the Docker
  and Home Assistant add-on infrastructure were reviewed end-to-end.

- **Fixed stale version metadata.** `Dockerfile`'s `ARG BUILD_VERSION`
  default (used for local/CI builds that don't pass `--build-arg
  BUILD_VERSION`) was stuck at `2.5.5` since the 2.6.0 release; it now
  matches the add-on version. `blink_downloader/__init__.py`'s
  `__version__` was also stuck at the original `1.0.0` placeholder and now
  matches.

- **Fixed incorrect repository URLs.** `DOCS.md`'s installation
  instructions pointed at the placeholder
  `github.com/yourusername/ha-blink-clip-downloader`, and the Dockerfile's
  `org.opencontainers.image.source` label was missing the `35` suffix from
  the actual GitHub username. Both now point to
  `github.com/brianbaggs35/ha-blink-clip-downloader`.

## 2.6.7

### Dependencies

- **Upgraded `blinkpy` to `>=0.25.5`** (replacing the `>=0.23.0,<0.25.0` pin
  added in 2.6.2). blinkpy 0.25 rewrote login around an OAuth v2 / PKCE flow:

  - `Blink.start()` no longer raises `UnauthorizedError` for bad
    credentials or an expired refresh token — it now returns `False`.
  - `Blink.send_2fa_code(code)` now returns `True`/`False` to indicate
    whether the code was accepted (and performs the full post-2FA account
    setup itself), instead of always returning `None` and requiring a
    second call to `start()`.

  2.6.2 worked around this by pinning blinkpy below 0.25. This release
  instead updates `downloader.py` to handle the new return-value-based
  contract directly, so the add-on can use the current blinkpy release.

### Bug fixes

- **`connect()` now treats `start()` returning `False` the same as an
  authentication failure.** Previously this only checked for
  `UnauthorizedError` (which blinkpy >= 0.25 no longer raises for bad
  credentials), so a failed login with the new blinkpy could leave
  `self._blink.account_id` unset while `auth_state` stayed
  `"authenticating"` forever. `connect()` now checks
  `started and self._blink.account_id` after `start()` returns: if either is
  falsy and cached credentials were used, it deletes the stale cache and
  retries once with the configured username/password (as before); otherwise
  it raises `AuthenticationError` with the same actionable message as before.
  The `UnauthorizedError` handler is kept (and treated the same way) in case
  a future blinkpy version raises it again.

- **2FA submission no longer calls `start()` a second time.** With blinkpy >=
  0.25, `send_2fa_code()` already completes the full login/account setup and
  reports success or failure via its return value — a wrong or expired code
  returns `False` without raising. `_submit_2fa_code()` now returns that
  value directly instead of calling `start()` again afterwards, which with
  the new OAuth flow would re-run the whole login and could trigger another,
  unexpected 2FA prompt right after a successful submission.

### Tests

- `test_connect_start_returns_false_without_cache_raises_authentication_error`,
  `test_connect_start_returns_false_with_cache_retries_fresh` — `connect()`
  handles blinkpy >= 0.25's `start()` returning `False` for both fresh and
  cached logins.
- `test_submit_2fa_code_returns_false_when_send_2fa_code_returns_false`,
  `test_handle_2fa_wrong_code_returns_false_does_not_raise` — a wrong 2FA
  code rejected via blinkpy >= 0.25's `False` return (instead of a raised
  `BlinkTwoFARequiredError`) is handled the same as before.
- Fixed a flaky `test_falls_back_to_mtime_when_no_timestamp_in_filename` —
  it captured the `before` timestamp *after* creating the clip file, so the
  file's mtime could be a few microseconds earlier than `before` and fail
  the `before <= ts <= after` assertion. `before` is now captured before the
  file is created.

## 2.6.6

### New features

- **Re-import existing clips after a reinstall** — `/data` (and the clip
  library database within it) is wiped when the add-on is uninstalled, but
  `download_path` (typically `/share/blink-clips`) is not. Previously,
  reinstalling and pointing at a folder full of existing clips left the web
  UI empty until new clips were downloaded.

  On startup, if `enable_library_db` is set, the add-on now scans
  `download_path` for `.mp4` files that aren't yet indexed and adds them to
  the library database (`blink_downloader/library_scanner.py`,
  `ClipDatabase.get_all_file_paths()`). Camera name and recording timestamp
  are recovered from the `<camera>/<YYYY-MM-DD>/<camera>_<timestamp>.mp4`
  folder/file layout used by the add-on, falling back to the filename alone
  or the file's modification time when that information isn't available.
  Files already in the database and anything under an `archives/` directory
  are skipped, so this is safe to run on every startup.

### Bug fixes

- **Fixed the 2FA dialog getting stuck after an incorrect code** —
  `Blink.send_2fa_code()` discards its result and `Blink.start()` re-raises
  `BlinkTwoFARequiredError` when the submitted code is wrong. `_handle_2fa()`
  didn't catch this, so an incorrect code propagated out as a generic
  connection error: `auth_state` stayed stuck on `"needs_2fa"` while the web
  UI's "Verify" button remained disabled with no way to retry.

  `_handle_2fa()` now submits the code through a new `_submit_2fa_code()`
  helper that catches `BlinkTwoFARequiredError` (and other submission
  errors) and reports success/failure instead of raising. On a rejected
  code, the add-on stays in `_handle_2fa()` and waits for another
  submission (until `two_fa_timeout` elapses) rather than failing the whole
  connection attempt.

  `submit_two_fa_code()` now returns a sequence number, and
  `/api/auth/status` reports `two_fa_result_seq` / `two_fa_result_ok` for
  the most recently processed submission. The web UI tracks the sequence
  number of its in-flight submission and, if it comes back rejected,
  re-enables the "Verify" button with an "Incorrect verification code"
  message and lets the user try again — instead of leaving the dialog
  stuck on "Verifying…".

### Tests

- `test_get_all_file_paths_returns_paths`, `test_get_all_file_paths_empty` —
  `ClipDatabase.get_all_file_paths()`.
- `test_library_scanner.py` — covers importing clips from the standard
  `<camera>/<date>/` layout, skipping already-known files and `archives/`
  directories, deriving camera/timestamp from filenames when not organized
  into folders, falling back to file mtime, and idempotent re-scans.
- `test_run_imports_existing_clips_with_library_db_enabled`,
  `test_run_skips_import_when_library_db_disabled` — `app.run()` re-imports
  pre-existing clips on startup only when `enable_library_db` is set.
- `test_submit_two_fa_code_returns_incrementing_seq`,
  `test_submit_2fa_code_returns_false_on_two_fa_required`,
  `test_submit_2fa_code_returns_false_on_generic_exception`,
  `test_submit_2fa_code_returns_true_on_success`,
  `test_handle_2fa_wrong_code_does_not_raise_and_keeps_waiting`,
  `test_handle_2fa_wrong_code_then_correct_code_succeeds` — wrong-code
  handling in `_handle_2fa()` / `_submit_2fa_code()`.
- `test_auth_status_forwards_two_fa_result_fields`,
  `test_two_fa_submit_returns_seq_from_callback` — `two_fa_result_seq` /
  `two_fa_result_ok` are forwarded through `/api/auth/status` and
  `/api/auth/2fa`.

## 2.6.5

### Bug fixes

- **Fixed stale cached credentials overriding an updated username/password**
  — blinkpy persists `username` and `password` (alongside the auth tokens)
  to `/data/auth_credentials.json`. On the next start, `connect()` merged
  this cached data into `login_data` *after* setting it from the add-on
  configuration, so the stale cached username/password silently won
  out over newly-configured credentials.

  This is exactly the failure seen when Blink invalidates the cached
  refresh token (e.g. after a forced password reset): the add-on would
  keep retrying with the *old* password from the cache even though the
  user had already updated the configuration, producing an endless
  `blinkpy.auth.UnauthorizedError` ("Unable to refresh token. Invalid
  refresh token or invalid credentials.") every retry.

  **`downloader.py` `connect()`** now re-applies `self._config.username`
  and `self._config.password` after merging the cached auth data, so the
  configured credentials always take precedence while cached token/host
  data is still reused.

- **Fixed unhelpful empty authentication error messages** — blinkpy's
  `UnauthorizedError` carries no message, so `str(e)` is always `""`. This
  produced log lines with nothing after the colon, e.g.:

  ```
  ERROR  blink_downloader.downloader: Authentication failed with provided credentials:
  ERROR  blink_downloader.app: Failed to connect to Blink (attempt 1):  — retrying in 60 s
  ```

  When a fresh (non-cached) login is rejected with HTTP 401,
  `downloader.connect()` now raises a new `AuthenticationError` with an
  actionable message explaining that Blink rejected the configured
  username/password and how to fix it. `app._connect_with_retry()` catches
  `AuthenticationError` separately (like `TwoFARequired`), logs the
  descriptive message without a noisy stack trace, and sends a single HA
  persistent notification ("Blink Authentication Failed") on the first
  failed attempt instead of repeating every retry.

### Tests

- `test_connect_cached_credentials_do_not_override_config` — cached
  `username`/`password` in `auth_credentials.json` no longer override the
  add-on's configured credentials (cached token/host data is still merged).
- `test_connect_unauthorized_without_cache_raises_authentication_error` — a
  401 on a fresh login raises `AuthenticationError` with a non-empty,
  actionable message and sets `auth_state = "error"`.
- `test_connect_with_retry_notifies_on_authentication_error` —
  `_connect_with_retry()` sends one "Blink Authentication Failed"
  notification and keeps retrying after an `AuthenticationError`.

## 2.6.4

### Bug fixes

- **Fixed HTTP session reuse after failed auth** — When cached tokens fail with `UnauthorizedError`, the HTTP session was remaining in a bad state. Now we properly close the stale session before retrying with fresh credentials, ensuring a clean connection attempt.
- **Improved auth error logging** — Added distinction between "invalid cached tokens" (auto-retried) and "invalid credentials" (user error) with clearer log messages.

## 2.6.3

### Bug fixes

- **Fixed stale cached auth token handling** — When cached Blink auth tokens expire, the app now automatically deletes the cache and retries with fresh credentials instead of failing immediately.
- **Improved UnauthorizedError handling** — Added explicit catch for `UnauthorizedError` to distinguish between invalid credentials and stale tokens, with automatic retry logic for stale tokens.
- **Better error diagnostics** — Added more detailed logging to help identify whether auth failures are due to bad credentials or API issues.

## 2.6.2

### Bug fixes

- **Fixed blinkpy 0.25.5 authentication issues** — Pinned blinkpy to `>=0.23.0,<0.25.0` as v0.25.5 introduced a regression where `start()` fails silently without raising exceptions. Enhanced error detection to catch incomplete auth state and retry properly.
- **Improved 2FA flow after successful start()** — Changed 2FA handler to call `start()` again after code submission instead of just `refresh()`, ensuring full initialization of blink object.
- **Better auth error messages** — Added logging to distinguish between login failures and silent initialization failures to aid in debugging credential issues.

## 2.6.1

### Improvements

- **Updated Docker build workflow** — Migrated from deprecated `home-assistant/builder` action to modern `docker/build-push-action` with proper multi-arch manifest support.
- **Fixed YAML lint issues** — Ensured all workflow files comply with yamllint standards.

## 2.6.0

### Bug fixes

- **Fixed 2FA authentication flow** — Added `refresh()` call after 2FA submission to ensure the blink object is fully initialized with all sync modules and networks.
- **Fixed `'NoneType' object has no attribute 'base_url'` error** — Improved URL resolution with safer null checks to handle edge cases where the blink object might not be fully initialized.
- **Fixed incomplete authentication detection** — Added validation after Blink auth completes to detect incomplete initialization and force fresh login if needed.
- **Fixed cached auth handling** — Clears stale cached credentials when authentication fails or is incomplete, forcing a fresh login on retry.

## 2.5.9

### Bug fixes

- Fixed some more bugs.

## 2.5.6

### Bug fixes

- Fixed automatic library refresh while browsing clips so the page will no longer jump back to the top unexpectedly.

## 2.5.5

### New features

- **Sync Module USB local-storage download** (`download_local_storage: false`)
  — When a USB drive is plugged into a Blink Sync Module the module records
  clips to it as well as to the cloud.  Enabling this option instructs the
  add-on to also fetch those locally-stored clips each poll cycle.

  **How it works:**
  1. After every normal cloud download the add-on iterates `blink.sync` to
     find any Sync Module that reports `local_storage = True`.
  2. For each such module it calls `sync.update_local_storage_manifest()` to
     fetch the current USB clip list via the Blink cloud API (no direct LAN
     access is required).
  3. New clips (not already in the tracker) are downloaded using blinkpy's
     `LocalStorageMediaItem.prepare_download()` + `download_video()`.
  4. Downloaded clips are saved to the same `download_path` directory tree as
     cloud clips (respecting `organize_by_camera` / `organize_by_date`) and
     indexed in the SQLite clip library with `source = "local_storage"`.
  5. Clips skipped by `is_over_quota()` halt the batch for that poll cycle to
     prevent storage overruns.

  The clip IDs are prefixed with `local_` to avoid collisions with cloud
  clip IDs.  The feature is opt-in and disabled by default.

### Improvements

- **`web.FileResponse`-based video streaming** — The previous manual
  `aiofiles`-based chunked stream loop has been replaced with aiohttp's
  built-in `web.FileResponse`.  On Linux (including Raspberry Pi OS) aiohttp
  delegates the transfer to the kernel's `sendfile(2)` system call, which
  copies bytes directly from the filesystem page cache to the socket buffer
  without passing through the Python interpreter.  The result is:
  - **Lower CPU usage** — the Python GIL is not held during byte transfer;
    the asyncio event loop stays responsive for other requests.
  - **Automatic Range support** — `206 Partial Content` byte-range requests
    (used by the browser for seeking) are handled natively by aiohttp/the
    kernel, with no Python loop involved.
  - **Smoother seek performance on Raspberry Pi 5** — the Pi's kernel page
    cache warms quickly via `sendfile`, and seeks that land on cached pages
    resolve with essentially zero latency.
  - Removed the `aiofiles` and `re` dependencies from `media_server.py`.

- **Video.js `enableSmoothSeeking: true`** — When the user clicks or scrubs
  in the seek bar Video.js now plays forward at 2× speed to reach the target
  position rather than issuing an immediate jump.  The result is a fluid
  "glide" instead of a hard cut, eliminating the black-frame stall that
  previously appeared during seeks on the Pi 5.

### Tests

- `test_download_local_storage_no_blink_returns_empty` — returns `[]` when
  `_blink` is `None`.
- `test_download_local_storage_skips_no_usb` — skips sync modules whose
  `local_storage` attribute is falsy.
- `test_download_local_storage_handles_manifest_error` — logs a warning and
  continues when `update_local_storage_manifest()` raises.
- `test_download_local_storage_skips_already_tracked` — does not re-download
  clips that are already in the tracker.
- `test_download_local_storage_downloads_new_clip` — happy-path: clip is
  downloaded, written to disk, added to tracker, and added to the DB.
- `test_download_local_storage_download_failure_skipped` — when
  `download_video()` returns `False` the clip is excluded from results.
- `test_poll_cycle_calls_local_storage_when_enabled` — `_poll_cycle` calls
  `download_local_storage_clips()` when the option is enabled.
- `test_poll_cycle_skips_local_storage_when_disabled` — `_poll_cycle` does
  not call `download_local_storage_clips()` when the option is disabled.
- `test_poll_cycle_local_storage_clips_trigger_notification` — local-storage
  clips returned alongside cloud clips produce a combined HA notification.
- `test_download_local_storage_defaults_to_false` — `AppConfig` defaults to
  `download_local_storage = False`.
- `test_download_local_storage_can_be_enabled` — `_parse_config` honours
  `download_local_storage: True`.

Total: **285 tests** (up from 274 in v2.5.4); coverage 91 %.

## 2.5.4

### Bug fixes

- **Fixed Storage section showing nothing in the sidebar and Status page** —
  `_handle_stats` was reading `request.app.get("disk_stats")` which queries
  aiohttp's internal Application data store — a completely separate dict that
  is never populated with disk information.  The actual disk data lives in
  `self.extra_status` (the `MediaServer` instance dict set by `app.py`).

  **Fixes applied:**
  1. **`media_server.py` `_handle_stats`** — changed the lookup from
     `request.app.get("disk_stats")` → `self.extra_status.get("disk")`.
  2. **`app.py` connection point** — `extra_status` now includes
     `"disk": self._storage.disk_stats()` immediately after a successful Blink
     login, so storage is visible even before the first clip download.
  3. **`app.py` `_on_clips_downloaded`** — refreshes `extra_status["disk"]`
     after every successful download batch.
  4. **`app.py` `_poll_cycle`** — refreshes `extra_status["disk"]` at the end
     of every poll cycle (even when no new clips were downloaded) so the web UI
     always reflects current disk usage.

- **Fixed 2FA Verify button re-enabling after successful submission** — The
  `finally` block in `submitTwoFA()` was unconditionally re-enabling the button
  and resetting its label to "Verify", making it trivial to accidentally submit
  the same code twice (which Blink rejects).

  The `finally` block has been removed.  The button is now re-enabled (with
  "Verify" text) **only on error** (HTTP failure or network exception).  On
  success it stays disabled and shows "✓ Submitted", relying on the 3-second
  `checkAuthStatus` poll to automatically close the overlay once the add-on
  confirms sign-in.

### Improvements

- **Smoother video playback** — Three complementary changes reduce the
  micro-stalls that caused choppy playback:

  1. **Larger I/O chunks** — `_handle_stream` now reads 256 KiB at a time
     (up from 64 KiB) for both full-file and range-request streaming.  Fewer
     round-trips between the server and browser means the browser can fill its
     decode buffer faster.

  2. **`Cache-Control: public, max-age=3600`** — both streaming paths now send
     this header so the browser can cache video segments locally.  Seeking to an
     already-watched position no longer triggers a new server request.

  3. **Video.js `preload: 'auto'` and native HTML5 video** — The embedded
     player now pre-loads video content immediately instead of waiting until the
     user clicks play (`preload: 'metadata'` → `preload: 'auto'`).  The VHS
     override (`overrideNative`) has been disabled for plain MP4 progressive
     downloads so the browser's own highly-optimised video decoder handles
     buffering directly without going through the VHS (HLS) layer.

### Tests

- `test_stats_returns_disk_from_extra_status` — asserts that `/api/stats`
  returns the `disk` object when `extra_status["disk"]` is set.
- `test_stats_no_disk_when_extra_status_empty` — asserts the `disk` key is
  absent when `extra_status` is empty (server just started).
- `test_stream_full_has_cache_control` — full-file stream response includes a
  `Cache-Control` header.
- `test_stream_range_has_cache_control` — partial-content (206) response also
  includes `Cache-Control`.
- `test_poll_cycle_updates_disk_stats_in_extra_status` — `_poll_cycle` always
  refreshes `extra_status["disk"]`, even when no new clips were downloaded.
- `test_on_clips_downloaded_updates_disk_stats_in_extra_status` — download
  callback also updates `extra_status["disk"]`.

## 2.5.3

### Bug fixes

- **Fixed `int() argument must be … not 'NoneType'` — clips failing to
  download** — The Blink API returns `null` (→ Python `None`) for `duration`,
  `network_id`, and sometimes `source` on live-view clips and certain camera
  types.  `dict.get(key, default)` only uses its default when the key is
  **absent** — when the key is present with a `None` value the default is
  ignored and `None` is returned.  Calling `int(None)` then raises `TypeError`.

  **Root cause locations and fixes:**

  1. **`database.py` `add_clip`** — Changed `int(clip.get("duration", 0))`,
     `int(clip.get("network_id", 0))`, and `int(clip.get("size_bytes", 0))`
     to use `or 0` (`int(clip.get("duration") or 0)`, etc.) so a present-but-
     null value is coerced to `0` before the `int()` call.  Same treatment for
     the `str()` fields.

  2. **`downloader.py` `_download_clip` result dict** — The `result` dict
     passed to `add_clip` now normalises nullable fields at the source:
     `"duration": int(clip.get("duration") or 0)`,
     `"network_id": int(clip.get("network_id") or 0)`,
     `"source": str(clip.get("source") or "")`.
     This also protects the HA event payload and webhook call which consume
     the same dict.

  3. **`downloader.py` stale warning** — Updated the `"Clip has no address"`
     warning (leftover from before the `address`→`media` fix in 2.5.2) to
     `"Clip has no media URL"`.

- **Regression tests added**:
  - `test_add_clip_with_null_fields` in `test_database.py` — inserts a clip
    where all nullable integer fields are explicitly `None`; asserts they land
    as `0` in the database.
  - `test_download_clip_null_api_fields` in `test_downloader.py` — exercises
    `_download_clip` end-to-end with a clip whose `duration`, `network_id`, and
    `source` are all `None`; asserts the returned result dict has safe defaults.

## 2.5.2

### Bug fixes

- **Fixed "Clip has no address, skipping" — no clips downloading** — The Blink
  API returns the video URL in a field named `"media"`, not `"address"`.  Our
  `_download_clip` was calling `clip.get("address", "")` which always returned
  an empty string, causing every clip to be skipped with the "has no address"
  warning.

  **Changes in `downloader.py`:**
  - `clip.get("address", "")` → `clip.get("media", "")` (the correct Blink API
    field name, as used in blinkpy's own `_parse_downloaded_items`).
  - Added a `deleted` filter in `_apply_filters`: clips where
    `clip.get("deleted", False)` is truthy are now silently skipped before the
    download stage, matching blinkpy's own behaviour.

  **Test fixture updated** (`conftest.py`): `sample_clip` now uses `"media"`
  instead of `"address"` to reflect the real API response shape.

### Improvements

- **Web UI now follows the HA theme** — The Blink Clips panel defaults to a
  **light theme** that matches Home Assistant's default UI.  The theme
  automatically switches to dark when the operating system or browser prefers
  dark mode (`prefers-color-scheme: dark`) — the same signal HA uses for its
  own default theme.

  A **☀ / 🌙 toggle button** in the top-right of the nav bar lets users
  override the automatic choice.  The preference is stored in `localStorage`
  and persists across page loads.

  All previously hardcoded dark-mode colours (`#0d2818`, `#1a3055`, `#a9d1f7`,
  etc.) are now CSS custom properties (`--badge-ok-bg`, `--tag-bg`,
  `--code-color`, etc.) so both themes render correctly.

## 2.5.1

### Bug fixes

- **Fixed `AttributeError: 'dict' object has no attribute 'status'` — clips not
  downloading** — Our `_fetch_clip_list` was treating the return value of
  `blinkpy.api.request_videos()` as an aiohttp response object (checking
  `.status` and calling `.json()`).  In blinkpy ≥ 0.22 the library returns
  the **parsed JSON dict directly** (via `auth.query → validate_response` with
  `json_resp=True`).  Non-200 responses raise exceptions rather than returning
  an error response object.

  **Changes in `downloader.py`:**
  - Removed `response.status` and `await response.json()` calls from
    `_fetch_clip_list`.
  - Now treats the `request_videos()` return value as a dict and reads
    `data.get("media") or []` directly.
  - Wrapped the `request_videos()` call in a `try/except` so any blinkpy
    exception (`UnauthorizedError`, `BlinkBadResponse`, etc.) is caught,
    logged, and results in an empty list rather than an unhandled crash.
  - Added a `isinstance(data, dict)` guard for unexpected return types.

  **Tests updated** to mock `request_videos` returning dicts (not mock
  response objects), and the error-path test now uses `side_effect=Exception`
  to reflect how blinkpy actually signals failures.

## 2.5.0

### Bug fixes

- **Fixed `s6-svscan: fatal: another instance of s6-svscan is already running`
  — definitive fix** — Root cause was the AppArmor profile missing the `k`
  (file-lock) permission flag on `/run/`.  Without `k`, AppArmor silently
  blocks `fcntl(F_SETLK)` calls.  s6-svscan uses `fcntl`-based locking to
  acquire an exclusive lock on `/run/service/.s6-svscan/lock` at startup;
  when that call is blocked it reports "another instance already running"
  even when no competing process exists.  This was the true root cause in
  every prior version — the service-structure and ENTRYPOINT changes in
  2.2.x–2.4.0 were all red herrings.

  **Changes modelled on the official `home-assistant/apps-example` repo:**

  1. **`apparmor.txt` completely rewritten** — replaced the hand-rolled
     per-path rules with the canonical HA add-on AppArmor pattern:
     - `file,` (blanket file access — supersedes all individual `r`/`w`/`x`
       rules and implicitly includes the `k` lock flag)
     - `/run/{,**} rwk,` — explicit `rwk` so `fcntl(F_SETLK)` is permitted
       on every path under `/run/`, which is exactly what s6-svscan needs.

  2. **Switched from `s6-rc.d/` to `services.d/`** — the official example
     uses the S6-overlay v3 *legacy services* path
     (`/etc/services.d/<name>/run` + `finish`), not `s6-rc.d/`.  Removed
     `rootfs/etc/s6-overlay/s6-rc.d/` entirely; created
     `rootfs/etc/services.d/blink-downloader/run` and `finish`.

  3. **Service script shebangs corrected** — `run` uses
     `#!/usr/bin/with-contenv bashio`; `finish` uses `#!/usr/bin/env bashio`,
     matching the official example exactly.

  4. **`Dockerfile` chmod targets updated** — now points at
     `/etc/services.d/blink-downloader/{run,finish}`.

## 2.4.0

### Bug fixes

- **Fixed `s6-svscan: fatal: another instance of s6-svscan is already running`
  — for real this time** — The root cause was identified with the help of
  concrete diagnostic guidance: the previous fix (`ENTRYPOINT ["/run.sh"]`
  with `exec /init "$@"` inside `run.sh`) was itself **the bug**.

  The HA base image's `ENTRYPOINT ["/init"]` already starts s6-overlay
  exactly once.  Our wrapper called `/init` a second time (even via `exec`),
  which triggered a second s6-svscan — producing the "another instance"
  crash.  The correct pattern for HA OS add-ons is to **never override
  ENTRYPOINT and never call `/init` or `s6-svscan` from any script**.

  **Changes:**
  - Removed `ENTRYPOINT ["/run.sh"]` from `Dockerfile` — the base image's
    own `ENTRYPOINT ["/init"]` is used unchanged.
  - `rootfs/run.sh` no longer calls `/init`; it is a reference-only file
    and is not invoked by any startup mechanism.
  - The `rootfs/etc/s6-overlay/s6-rc.d/blink-downloader/run` script
    (the actual s6 service entry point) remains `exec python3 -m blink_downloader`
    with no s6 or init commands.

- **Fixed maintainer name not appearing in HA add-on repository** —
  `repository.yaml` at the repo root was still using the placeholder
  `Your Name <your@email.com>`.  Updated to `Brian Baggs <brianbaggs@hotmail.com>`.
  Also updated the placeholder GitHub URL in `config.yaml`, `Dockerfile`, and
  `repository.yaml` from `yourusername` to `brianbaggs`.

### Internal

- `rootfs/run.sh` updated with a clear comment explaining that the HA base
  image manages s6-overlay startup and that no script should call `/init`.

## 2.2.0

### Bug fixes

- **Fixed `s6-svscan: fatal: another instance of s6-svscan is already running`**
  — The `s6-rc.d/user/contents.d` bundle registration approach used in v2.1.x
  conflicts with the supervision tree the HA base image already owns.  Switched
  to the **`/etc/services.d/`** legacy service format, which S6-overlay v3
  supports via its backward-compatibility layer and does not touch the user
  bundle or start a second svscan.  Also added a `finish` script to the service
  directory that prevents rapid crash-restart loops (10 s back-off on unexpected
  exits).

- **Fixed "App not running — Start?" ingress loop** — The Python process was
  calling `sys.exit(1)` on configuration errors and returning immediately on
  Blink authentication failures.  Both killed the aiohttp web server, leaving
  port 8099 silent and causing HA ingress to report the add-on as not running.
  Three code-path changes fix this:

  1. **`__main__.py`** — removed `sys.exit(1)`.  On any `load_config()` error
     the process now creates a minimal `AppConfig` with `startup_error` set and
     continues into the normal app lifecycle.

  2. **`app.py` — startup-error mode** — when `startup_error` is set the web
     server starts as normal, the auth state is set to `"error"` (visible on
     the Status tab), and the process sleeps in a loop until SIGTERM rather than
     exiting.  HA ingress sees port 8099 up and the sidebar panel loads.

  3. **`app.py` — `_connect_with_retry()`** — replaces the bare `try/except`
     that returned on auth failure.  On `TwoFARequired` or any other Blink
     exception the add-on sends the HA notification, logs the error, waits
     `_reconnect_interval` seconds (default 60), and retries indefinitely.
     The process never exits between retries; the web server stays up the whole
     time.  SIGTERM is responded to promptly because the wait loop checks
     `_running` every second.

### Improvements

- Added `startup_error: str = ""` field to `AppConfig`; set by `__main__` when
  `load_config()` raises, consumed by `app.run()` to enter web-only mode.
- `_reconnect_interval` and `_startup_poll_interval` instance attributes on
  `BlinkClipDownloaderApp` (default 60 s and 1 s respectively) can be overridden
  in tests to keep the suite fast without patching `asyncio.sleep`.
- `services.d` `finish` script: logs exit code and adds a 10 s sleep before S6
  restarts the service on unexpected crashes.

## 2.1.2

### Bug fixes

- **Fixed `/init: exec: line 45: s6-overlay-suexec: Permission Denied`** —
  Root cause identified through tarball inspection of the HA base image:

  **Why this error occurs:**  `s6-overlay-suexec` is a *setuid-root* ELF
  binary whose real path inside the container is
  `/package/admin/s6-overlay-helpers-<version>/command/s6-overlay-suexec`.
  It is exposed via a two-hop symlink chain:
  `/command/s6-overlay-suexec` →
  `/package/admin/s6-overlay-helpers/command/s6-overlay-suexec` →
  real binary.  AppArmor resolves symlinks to their real path when checking
  `execve` permissions — so the `/command/** mrix,` rule that was already
  in the profile covered only the *symlink name*, not the *binary the kernel
  actually loads*.  The `Permission Denied` was AppArmor denying exec on
  `/package/admin/s6-overlay-helpers-*/command/s6-overlay-suexec`.

  **Fixes applied to `apparmor.txt`:**

  1. Added `/package/** mrix,` — covers all S6-overlay real binary paths
     (`s6-overlay-helpers`, `s6`, `s6-rc`, `s6-linux-init`, `execline`,
     `s6-portable-utils`, etc.) regardless of version number.

  2. Added Linux capabilities block:
     `capability setuid, setgid, chown, dac_override, fowner,
     net_bind_service` — `s6-overlay-suexec` is setuid root and calls
     `setresuid()`/`setresgid()` to switch UIDs; without `capability setuid`
     and `capability setgid` the kernel refuses the UID-switch even after
     the `execve` succeeds.

  3. Expanded runtime path coverage: `/run/service/** rwix,`,
     `/etc/services.d/**`, `/etc/cont-init.d/**`, `/etc/cont-finish.d/**`,
     `/etc/fix-attrs.d/**` — all paths the S6 startup sequence reads and
     executes from.

  4. Added broad `/bin/** mrix,`, `/usr/bin/** mrix,`, `/sbin/** mrix,`,
     `/lib/** mr,`, `/usr/lib/** mr,` — S6 supervision scripts invoke many
     Alpine utilities; without these the shell inside S6 service scripts
     could not execute basic commands.

  5. Removed over-specific `deny /etc/** w,` / `deny /bin/** wl,` /
     `deny /sbin/** wl,` deny rules that conflicted with the new broad
     execute rules.  The profile relies on AppArmor's default-deny posture
     for anything not explicitly allowed; the only retained `deny` is
     `deny /root/** rw,` to protect the root home directory.

## 2.1.1

### Bug fixes

- **Fixed `/bin/sh: can't open /init: Permission denied` — root cause found and
  eliminated** — Thorough research against HA OS 17.3 / Supervisor 2026.x revealed
  three compounding issues that together produced the error:

  1. **AppArmor profile was blocking S6's own init binary.**  HA Supervisor 2026.x
     enforces AppArmor more strictly than earlier versions.  The profile was missing
     explicit allow rules for `/init` (the S6-overlay ELF binary), the `/command/`
     directory (where S6v3 stores `with-contenv` and all supervision binaries),
     `/bin/sh`, `/bin/bash`, and the full S6 runtime state paths
     (`/run/s6/**`, `/run/s6-rc*/**`, `/run/service/**`,
     `/run/container_environment/**`).  Without `/init mrix,`, the kernel denied
     `open()` on the init binary and the error surfaced exactly as seen.
     All missing rules have been added to `apparmor.txt`.

  2. **Wrong `with-contenv` shebang path.**  The service `run` script used
     `#!/usr/bin/with-contenv bashio`.  The canonical, forward-compatible path in
     S6-overlay v3 HA base images is `#!/command/with-contenv bashio` — this is
     what every official HA add-on uses and what the base image's own AppArmor
     baseline expects.  Updated in both
     `rootfs/etc/s6-overlay/s6-rc.d/blink-downloader/run` and `rootfs/run.sh`.

  3. **Missing `dependencies.d/base` declaration.**  S6-overlay v3 requires each
     longrun service to contain an empty file at
     `s6-rc.d/<service>/dependencies.d/base` to declare that it must not start
     until the base bundle has fully initialised.  Without it the service could
     be launched before the container environment (including `SUPERVISOR_TOKEN`)
     was ready.  The file has been added.

- **Git execute bit set on service `run` script** — `git update-index
  --chmod=+x` is now applied to
  `rootfs/etc/s6-overlay/s6-rc.d/blink-downloader/run` and `rootfs/run.sh`
  so the execute permission is embedded in the repository (`100755`) and
  survives a clean clone without relying solely on the Dockerfile `chmod`.

## 2.1.0

### Bug fixes

- **Fixed `/bin/sh: can't open /init: Permission denied` crash on HA OS** —
  Switched from the S6-overlay v3 `CMD`-based one-shot mechanism to a proper
  S6v3 **longrun service definition** at
  `/etc/s6-overlay/s6-rc.d/blink-downloader/`.  The old `CMD ["/run.sh"]`
  approach triggered an S6v3 internal shutdown path that calls `/init` via
  `/bin/sh`; `/init` is mode 711 in the base image so the shell read fails.
  Using a named longrun service bypasses that shutdown path entirely.
- **AppArmor updated** — added `/etc/s6-overlay/**` read and
  `/run/s6*/**` read-write rules so the S6v3 runtime state directories are
  accessible within the add-on's AppArmor sandbox.
- **Fixed `webhook_url` schema** — changed from `"url?"` to `"str?"` so
  leaving the field blank no longer causes `expected a URL` validation errors
  when saving add-on configuration.
- **Fixed base image tag** — corrected `build.yaml` and `Dockerfile` to use
  the full arch-prefixed Alpine tag
  (`ghcr.io/home-assistant/{arch}-base-python:3.12-alpine3.20`), resolving
  the `image not found` build error.
- **Fixed UTC date mismatch in stats** — `get_stats()` and `get_camera_stats()`
  now use `datetime.now(timezone.utc).date()` instead of `date.today()`,
  preventing incorrect "today" counts in US timezones after 5 pm UTC−5/−8.

### Improvements

- **Web 2FA UI** — a sanitised 6-digit input overlay appears automatically in
  the Blink Clips web panel whenever Blink requires a verification code; no
  more manual `/data/two_fa_code.txt` file editing.
- **HA Blink integration coexistence** — the add-on and the built-in HA Blink
  integration can run side-by-side without conflict.  They use independent API
  sessions and separate credential storage (`/data/auth_credentials.json` vs.
  HA's own storage); the add-on does not touch any Blink-integration entities.

## 2.0.0

### New features

- **Web library UI** — built-in Video.js media server (port 8099 / HA ingress sidebar panel)
  with clip grid, thumbnails, search, camera/date/source/tag filters, sort, starred filter,
  and a camera sidebar.
- **SQLite clip library** — all downloaded clips are indexed in `/data/clip_library.db`,
  enabling fast filtering, tag management, and starred clips.
- **Video.js player** — in-browser streaming with seek, fullscreen, PiP, loop,
  theater mode, autoplay-next, and configurable playback rates.
- **Bulk ZIP export** — select multiple clips and download them as a single ZIP archive.
- **Tag support** — add/remove freeform tags per clip; filter the library by tag.
- **Keyboard shortcuts** — Space/F/M/L/Esc/↑↓/←→ with a `?` help overlay.
- **Browser notifications** — opt-in desktop notifications when new clips arrive.
- **Activity heatmap** — 7-day clip count chart on the Status tab.
- **Event-driven instant download** — subscribe to HA `state_changed` events and
  trigger a fast-poll immediately when a Blink motion sensor fires.
- **Fast-poll mode** — configurable burst polling after motion events
  (`fast_poll_interval`, `fast_poll_duration`, `post_motion_delay`).
- **Daily digest** — scheduled HA notification summarising downloads and storage.
- **ZIP archiving** — compress clips older than a threshold into monthly ZIPs.
- **Minimum clip duration filter** — skip clips shorter than N seconds.
- **HA ingress panel** — automatic sidebar entry "Blink Clips" via `ingress: true`;
  all web UI API calls use the `X-Ingress-Path` prefix so ingress and direct access
  both work correctly.
- **Retry delay** — configurable `retry_delay` (base seconds, multiplied per attempt).

### Improvements

- `config.yaml`: added ingress, panel icon/title, `retry_delay` option, corrected
  `max_storage_gb` type to `float`, removed placeholder `image` field.
- `Dockerfile`: added `io.hass.*` OCI labels and `BUILD_ARCH` / `BUILD_VERSION` ARGs
  for multi-arch HA OS builds.
- `apparmor.txt`: added `/tmp/`, `/run/s6-linux-init-container-results/exitcode`,
  and `site-packages` paths required for Python and S6-overlay operation.
- `translations/en.yaml`: added `retry_delay` translation.
- Test coverage raised to 88 % across 245 tests; event_watcher coverage 98 %.

## 1.0.0 — Initial release

- Continuous polling for new Blink camera clips
- Organise by camera name and date
- Configurable filename format with `{camera}`, `{timestamp}`, `{date}`, `{time}`, `{id}` tokens
- Storage quota management and auto-retention policy
- Camera whitelist filtering
- Motion-only clip filter
- Time-window filter (e.g. nighttime only)
- Download JPEG thumbnails alongside clips (optional)
- Configurable concurrent downloads with retry/back-off
- Home Assistant persistent notifications
- HA custom event `blink_clip_downloaded` per clip
- Virtual sensor `sensor.blink_downloader_status`
- Webhook URL support
- Newline-delimited JSON clip manifest at `/data/clip_manifest.json`
- Statistics snapshot at `/data/stats.json`
- File-based 2FA code entry via `/data/two_fa_code.txt`
- Manual trigger via `/data/trigger_download`
- Cached auth tokens for restart-free operation
- Graceful shutdown on SIGTERM / SIGINT
