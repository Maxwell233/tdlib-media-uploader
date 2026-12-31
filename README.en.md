# TDLib Media Uploader

[简体中文](README.md) · **English**

Upload videos and photos from a local folder, NAS or SMB share to a Telegram channel or forum topic. Preview albums, edit captions and schedule the queue before sending. The app uses TDLib directly and works without Telegram Desktop.

[Download the latest release](https://github.com/Maxwell233/tdlib-media-uploader/releases/latest) · [All releases](https://github.com/Maxwell233/tdlib-media-uploader/releases) · [Changelog (简体中文)](CHANGELOG.md)

[Quick start](#quick-start) · [Albums](#albums-and-captions) · [Scheduling](#scheduling-and-background-uploads) · [Recovery](#recovery-and-duplicate-prevention) · [Messages](#message-indexes-and-caption-edits) · [Backups](#data-and-backups) · [Development](#development)

## Quick start

| Platform | Installation |
| --- | --- |
| Windows x64 | Extract the entire ZIP into a writable folder and run `TDLib Media Uploader.exe`. |
| macOS 14+ on Apple silicon | Open the arm64 DMG and drag the app into Applications. The build is unsigned and has no Apple notarization. Gatekeeper may prompt on first launch. |
| Debian 12 or 13 desktop, amd64 | Install the DEB with APT and start the app from the desktop menu. |

Packages include Python, TDLib, LGPL FFmpeg and FFprobe. Download the package and `SHA256SUMS` from the same release. Compare the digest using `Get-FileHash <file> -Algorithm SHA256` in PowerShell or `shasum -a 256 <file>` on macOS. On Debian, run the following in a folder containing just the downloaded package and checksum file. Verify that your DEB is marked `OK` before installing.

```bash
sha256sum --ignore-missing -c SHA256SUMS
sudo apt install ./TDLib.Media.Uploader-v*-linux-amd64.deb
tdlib-media-uploader --self-test
tdlib-media-uploader
```

All packages support `--self-test` without signing in. On minimal Debian desktops, install `fonts-noto-cjk` to display Chinese. Optional ExifTool support is available through `libimage-exiftool-perl`. Removing the app with `sudo apt remove tdlib-media-uploader` keeps your personal data.

### Working with 2.2.3

- Sign in by phone or scan a locally generated QR code in Telegram Settings → Devices. Switch between channels, supergroups, topics and chats in the message picker.
- Pick or drop multiple files from one folder. **Filter files** lets you exclude and restore individual files before queueing. Exclusion leaves files and prior receipts intact.
- Enable **Find matches automatically** on the review page for read-only suggestions. Verify matches manually. A missing match never triggers a resend.
- Interrupted download and forwarding scans resume from local SQLite pages for the same account, chat, topic and filters. Completed scans clear their checkpoints. Scans discard checkpoints older than seven days. Use **Fresh scan** to include messages received since the interruption.
- Include all scanned members of selected albums, or regroup photos and videos by destination in Copy or Auto mode. Choose a maximum group size from 2 to 10. A single remaining item is sent separately. Partially delivered groups pause while independent messages continue. On resume, you can retry undelivered members individually. Unknown deliveries still require review. Forwarding cooldowns are saved per account across restarts.
- Custom pacing adjusts batch size and delay. Albums stay together by default. Auto fallback and edited standalone messages run individually. **Prepend** preserves the original video caption and its formatting.

### Queue recovery in 2.2.3

Exit and back up the entire `data` folder before upgrading. Startup checks existing receipts and checkpoints for tasks awaiting review. Resume or skip verified tasks in Task Center. Use **Isolate task** to keep an uncertain delivery protected while other independent tasks run. Check the destination before confirming delivery.

### Downloads and forwarding

In Message management, select a source and switch to Download or Forward before scanning. Paste one Telegram link per line to fetch specific messages from that source. Scan by album and select the whole group to include all members.

- **Download** supports photos, videos, animations, documents, audio, voice and video notes. Set an absolute folder and 1–8 concurrent workers. Verified files are matched by identity and checksum. Pause and resume from the queue. Partial downloads depend on TDLib retaining its file database and cache.
- **Download recovery** retries a file at most twice per run, after 1 and 3 seconds, for temporary network failures or 120 seconds without progress. You can pause while waiting. Slow transfers continue while bytes increase. A changed file ID requires a fresh check of the source, stable identity and size. Only a complete file reported for the message by TDLib is eligible for cache reuse. TDLib tracks partial ranges. File events drive progress with polling as a fallback.
- **Details** shows file names, captions, sizes and member status for a message or album. Adjust the selection there or hover over a failed row for the error. The source label shows the chat protection state.
- **Protected chats** and protected messages are detected automatically for downloads and auto fallback. Only save or share material you have permission to use. The current account must be able to read the message and TDLib must supply a downloadable file. Inaccessible, ephemeral, expired and paid media are excluded.
- **Auto fallback** tries direct forwarding, copies, then a new text message or local media re-upload when supported. Copies and uploads can lose attribution, formatting or media attributes. After a rate limit, the app honors the server delay and increases the interval between batches. Three successful batches in a row reduce the interval towards your selected pace. A send timeout or ambiguous result requires review in the destination. Never mark a message unsent without checking first.
- **Routing and edits** stores rules by account, source and topic. Add rules in priority order for type, original text, filename, size in MiB, sender or topic. The first matching rule routes the entire selected album. Unmatched messages go to the default destination unless skipped.
- Replace text and apply a template using `{text}`, `{id}`, `{sender}`, `{filename}` or `{date}`. Double-click for an individual override. Edits affect only outgoing copies. Check the original and outgoing text and the destination counts before confirming. The queue retains those decisions when rules change.
- Back up the entire `data/` folder. Protect `transfers.sqlite3`, `messages.sqlite3` and cached media. Clearing upload history resets completed checkpoints for re-upload and pauses watch rules. It preserves unresolved sends, Telegram messages and transfer records. Expiration preserves completed checkpoints.

### Changes in 2.2.1

The first import preserves nonempty history in `history.pre-2.2.1.json`. This backup survives clearing the archive. A manual pause also survives restarts, even with automatic recovery enabled.

The queue confirmation estimates temporary space and transfer size. With previous runs of the same media type, it also estimates throughput and duration. The scheduling dialog estimates the finish time and number of windows, excluding queue delays, rate limits and outages.

Exit the app and back up the entire `data/` directory before upgrading. Existing queues and checkpoints remain readable. The app adds SQLite tables and imports the legacy history. Restore the original backup before downgrading. **Archive / CSV** searches all runs, attempts and file receipts. The overview keeps the most recent 100 runs.

Open **Overview → Automation** after signing in and configuring the source and destination on the upload page. Confirm the account, chat and topic before adding a rule. The first complete scan establishes a baseline by default. To include existing files, clear that option before activation. A file must be stable across two scans for at least the specified interval. Keep the matching account connected, the computer awake and the queue running. Restart recovery and external notifications are opt-in. Overnight windows belong to the day they start. Disk reservations use the greater of 5 GiB or 5% per volume by default.

Set `TDLIB_UPLOADER_WEBHOOK` to a private HTTPS endpoint for JSON, Synology Chat, Bark or the Telegram Bot sendMessage method. For Telegram also set `TDLIB_UPLOADER_NOTIFY_CHAT`. Notifications contain summary counts and omit paths, credentials and source chat IDs. Protect endpoint tokens. Online review lists candidates only. Missing results cannot authorize a resend.

### Language in 2.2.0

The interface defaults to Simplified Chinese on Chinese-language systems and English elsewhere. Use the language menu at the bottom right to choose **English**, **简体中文** or the system default. Select **Exit app** and reopen the app to apply your choice. Hiding the window to the tray keeps the current session running.

### Send your first album

1. Get an API ID and API hash from [my.telegram.org](https://my.telegram.org/). Enter them in **Settings → Telegram** and click **Save changes**.
2. Open **Upload**, choose Videos, Photos or Mixed media, then browse to your folder. Each mode can use a separate target.
3. Click **Change target**. Find a channel or a group with topics enabled. Sign in when prompted using your phone number, login code and any additional verification Telegram requests. Double-click a group to view its topics, then double-click a topic to select it. Check the name and ID before saving.
4. Click **Scan**. Review the file order and captions. Double-click an album to edit its caption. Skip any albums you want to leave out.
5. Click **Upload now** or **Add to queue**. Verify the destination and sending account in the confirmation dialog. **Queue** shows progress, speed, estimated time remaining and logs.

You can filter recent targets and pinned groups locally. Use **Search online** to query Telegram or enter the full negative chat ID for an exact match. If you have permission, **New topic** creates a real Telegram topic immediately after confirmation. Changing targets requires a new scan. Existing queued tasks keep their original destinations.

## Albums and captions

| Mode | Folder layout | Grouping |
| --- | --- | --- |
| Videos | Scan the folder and its descendants | By month or fixed count |
| Photos | Scan the folder and its descendants | By count, day or month |
| Mixed media | Place files inside first-level subfolders | One series per subfolder, preserving photo and video order |

An album holds 1–10 files. A single remaining item is sent as one message. In mixed mode, files directly in the root are ignored. Natural sorting places `Day2/clip9.mp4` before `Day2/clip10.mp4`. For capture-time sorting, photos use EXIF capture time, then digitization time, then file modification time.

The first item actually sent carries the caption. You can append a numbered list of filenames without their last extension. New 2.2.0 tasks regenerate that list on partial retries. Custom text supports plain text, basic Markdown and MarkdownV2. Use **Escape** for literal reserved characters. The preview uses a static placeholder for custom emoji. Telegram account limits are checked before sending.

Under **Settings → Upload**, save named profiles for each media mode. Select a profile, save changes and rescan. Profiles affect processing, sorting and grouping. They leave the target, shared preparation settings and queued tasks unchanged.

### Video and photo processing

- **Video** accepts MP4, MOV, M4V, MKV, AVI, TS, MTS and M2TS by default. FFprobe checks the actual media. Compatible H.264 and HEVC files in native containers can upload directly. The default `remux` policy tries to copy compatible streams into a temporary MP4 without re-encoding. Choose `original` for direct uploads only. Playback support depends on the receiving client.
- **Video size** is checked against the file being sent. The app uses limits of 2,097,152,000 bytes for standard accounts and 4,194,304,000 bytes for Premium. Sign in to verify eligibility for larger files.
- **Dates and thumbnails** use optional [ExifTool](https://exiftool.org/), media creation dates and modification times. Disable video date lookup for filename ordering and fixed-size groups. The default thumbnail time is 1.00 seconds. Video and mixed modes have separate settings.
- **Photos** support JPEG, PNG, static WebP, BMP and TIFF. The app checks a 10 MiB size limit, a combined width and height of 10,000 pixels and a maximum aspect ratio of 20. When needed, it creates compatible copies targeting a 2,560-pixel long edge and 9.5 MiB. Transparent areas default to white. Very wide or tall images are padded unless you set `extreme_aspect_policy = "skip"`. Animated images are not flattened automatically.

Original files are preserved. Older configurations retain their extension lists. Compare them with the [configuration template](resources/default_config.toml) and avoid overlapping photo and video extensions.

## Scheduling and background uploads

Choose **Schedule…** when adding a task or **Queue → More → Schedule & priority** for a waiting task. Set an earliest start, a daily window and a priority. Times use the computer’s local clock. A window can cross midnight, and equal start and end times mean all day.

The highest-priority eligible task runs first. Ties follow queue order. At the end of a window the app requests a safe stop and resumes in the next window if delivery is confirmed. A schedule applies to the queued files. It does not rescan the folder or wake a sleeping computer.

- **Hide to tray** keeps uploads and timers running. Click the tray icon to restore the window. Right-click for queue controls and **Exit app**.
- **Queue → More → Close to tray** saves your preference. With this enabled, closing the window minimizes it if no tray is available. Sign-in and first-time account confirmation bring the window back.
- Keep the computer awake and the queue running. On Windows you can prevent sleep during uploads. **Exit on success** applies only to the current session.
- A task created offline requires manual confirmation of the account on first run. For unattended uploads, sign in before queuing. Use `--account-id=123456789` with your own numeric Telegram ID to isolate settings, sessions and tasks under `data/accounts/<id>/`. Existing data is not moved.

## Recovery and duplicate prevention

**After restarting, review the queue and click Resume queue.** The app checks local checkpoints and Telegram delivery records before resuming.

| Action | Effect |
| --- | --- |
| Pause queue | Prevents the next task from starting. The active task continues. |
| Stop safely | Finishes the current send and saves the checkpoint before stopping. |
| Interrupt | Requests immediate cancellation. Submitted messages may require manual review. |
| Verify & resume | Rechecks the original task and outstanding files while preserving album order, captions and target. |
| Retry album | Retries eligible failures. For partial delivery, retry only files known to have failed once their protection is cleared. |
| Skip task | Verifies the saved manifest and delivery records before skipping unsent files. |
| Clear finished | Removes completed and skipped tasks from the queue. |

**If delivery is uncertain, check the actual Telegram chat and every file in the album first.** Open **Unconfirmed**. Choose **Mark sent** only when the album arrived, or **Allow retry** when it is safe to send the remaining items. Confirmed files keep their checkpoints. Older records with ambiguous file mappings remain protected.

In **History**, search by filename, folder or target ID. Double-click a record, select a file and open the Telegram message or copy its link. This requires an idle session on the original account, access to the chat and a confirmed message ID. Older records without receipts cannot provide links.

## Message indexes and caption edits

Open **Messages → Choose source** and select a channel, supergroup or forum topic. Scan the last N groups, a date range or all history. The scan reads metadata. Links are requested when you preview selected entries. Lists show 300 rows per page and selections span filtered pages.

### Publish an index

1. Filter media and captions. The default title comes from the first line of the first nonempty caption. Choose a filename, date and ID, or skip entries without titles. Double-click to edit an index title without changing the source message.
2. Choose **Per message** before scanning if every album member needs its own link. Templates support `{index}`, `{title}`, `{date}`, `{filename}`, `{video_count}`, `{photo_count}`, `{duration}`, `{topic}` and `{link}`.
3. Review the destination, titles and links before sending. Private links still require access to the source. Titles will be visible in the destination. Pages split at entry boundaries to respect length limits and the 100-link limit.
4. Use **Activity → Update** for new media or rescan and replace the index when old titles change. Automatic updates work within the original chat and topic and can include matching media from other people. Approve new pages manually.

If publishing stops, use **Activity → Review & resume**. For an uncertain page, check Telegram and paste its message link or TDLib message ID. Type `UNSENT` in the English interface only after confirming that the page never arrived.

### Edit video captions

Scan complete albums. **Video captions** supports standalone videos and video-only albums. It skips documents, mixed albums and groups with missing filenames, multiple captions or excessive caption length. Fill empty captions, append text or replace existing captions. Templates also accept `{first_filename}`, `{filenames}`, `{numbered_filenames}` and `\n`.

Preview each change before applying it. Original captions and index operations are saved locally in `data/messages.sqlite3`. Use **Activity → Restore caption** to undo a change. The app checks for conflicting edits before overwriting a message.

## Performance and network settings

- **General** controls local staging. Use `off` for direct reads, `network` for network drives or `always` for all files. Staging copies files locally after stability checks. Checkpoints use original paths. Keep originals unchanged during direct uploads.
- **Telegram** supports direct connections, SOCKS5, HTTP and MTProto proxies. Experimental remote pre-upload is optional.
- **Upload** controls album preparation. Defaults allow three albums and an 8 GiB source-size budget including the active prepared album. Larger albums are prepared when their turn arrives.
- **Advanced** controls file stability checks, local and network I/O, ExifTool batches, timeouts and retry behavior. The scanner skips symbolic links and Windows junctions.
- Whole-album retries default to off. Telegram rate limits have a separate retry allowance. The default `pause_on_error` policy preserves order. With `skip_and_retry`, eligible failures can be retried after later albums. Uncertain sends retain duplicate protection.

## Data and backups

| Platform | Default location |
| --- | --- |
| Windows | `data/` beside the executable |
| macOS | `~/Library/Application Support/TDLib Media Uploader/data/` |
| Debian | `~/.local/share/tdlib-media-uploader/data/` or `$XDG_DATA_HOME/tdlib-media-uploader/data/` with an absolute XDG data path |

**Exit the app completely before copying the entire data folder.** Keep a backup before upgrading. Restore it to the equivalent location without nesting another `data/` inside. Only one instance can use a given folder. Do not open a migrated queue with an older release.

The app stores queue state, receipts and checkpoints in SQLite. Clearing checkpoints can make previously sent files appear pending again. Review the destination before resending. Use **Settings → Storage** for cache limits and targeted cleanup.

Keep `config.toml`, `telegram/` and backups private. The API hash and proxy credentials are stored in plain text, and the Telegram folder contains your login session. Redact credentials, local paths and target IDs before sharing logs or screenshots.

## Development

Use Python 3.13, the locked tdjson 1.8.72 dependency and FFmpeg and FFprobe on your PATH. Run the offline suite from the repository root in a virtual environment using Bash.

```bash
python -m pip install -r requirements-build-lock.txt -r requirements-test.txt
python -m compileall -q src tests
PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest -q -s tests
```

The desktop entry point is designed for packaged builds. Tests use simulated Telegram delivery and local media fixtures. See the [build workflow](.github/workflows/build-platforms.yml), [PyInstaller spec](tdlib_media_uploader.spec), [Debian builder](packaging/debian/build.sh) and [Debian smoke test](packaging/debian/smoke.sh). The app reads its version from [VERSION](VERSION).

## License

This independent community project is unaffiliated with Telegram. Original code, documentation and interface assets are licensed under [GPL-3.0-only](LICENSE). See [attribution](ATTRIBUTION) and [third-party licenses](THIRD_PARTY_LICENSES.md).
