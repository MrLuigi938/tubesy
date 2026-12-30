# Usage

[← Back to the README](../../README.md) · [Deutsch](../de/usage.md)

- [Downloading](#downloading)
- [Playlists and channels](#playlists-and-channels)
- [Presets](#presets)
- [Library](#library)
- [Hidden videos](#hidden-videos)
- [Selecting several videos](#selecting-several-videos)
- [Clean up](#clean-up)
- [Subscriptions](#subscriptions)
- [Notifications](#notifications)
- [Sharing from the phone](#sharing-from-the-phone)
- [Users, invitations and quotas](#users-invitations-and-quotas)
- [Account and sessions](#account-and-sessions)
- [API keys and dashboards](#api-keys-and-dashboards)
- [Forgot your password?](#forgot-your-password)

## Downloading

Paste a link on **Downloads** and click **Check**. Tubesy shows title, channel and length first; then pick a preset and click **Download**. The queue shows progress, speed and remaining time live; downloads can be canceled and failed ones retried.

YouTube, YouTube Music and more than 1000 other sites work – **Which sites are supported?** below the field lists all of them. Direct links to video or audio files always work.

**Download anyway:** if the check fails (e.g. *Unsupported URL* or a timeout), the error box offers to queue the link anyway. Tubesy then goes step by step:

1. **yt-dlp** once more, fetching the page like a browser.
2. **A real browser:** Tubesy opens the page in a headless Chromium, starts the player (muted) and watches which streams (`.m3u8`, `.mpd`) or video files it loads – also in embedded players. The best one is downloaded with the browser's cookies and the page as referer. This finds videos that are only put together by JavaScript.
3. **The page source:** `<video>` tags, `og:video` metadata and stream or file addresses in the page and its scripts – the fallback where no browser is available.

Meanwhile the browser clears away cookie banners, fast-forwards adverts, starts nested players and recognizes streams by their content. If the page needs a login, add a `cookies.txt` under **Account**.

Before downloading, Tubesy **measures every video it found** and takes the longest – ad clips before the film and decoy videos in the page source lose out.

The file is named after the page. The queue shows each step; if nothing is found, it says so. **DRM-protected streams** (Netflix, Disney+, Prime Video …) are encrypted and cannot be downloaded. Some hosters also lock out any download that does not come from a real person's browser (bot protection); Tubesy does not get around that.

### When the page asks whether you are human

Some pages put a check in front of the video (Cloudflare, hCaptcha, reCAPTCHA). Tubesy then opens a window showing exactly that page. **You answer the check yourself**, then the download goes on. Tubesy never clicks it. If nobody opens the window, Tubesy gives up after a minute. Some checks still turn away a browser that runs on a server; then only another link helps.

### Parts and formats

After checking a single video, **Choose a part or a format** lets you enter start and end (`1:30`, `1:02:03`) or take a certain format instead of the preset's.

## Playlists and channels

A playlist or channel link lists all videos (up to the limit under *Admin → Settings*). Select single videos or all of them; with **Own folder** they are saved in a folder named after the playlist and numbered (`001 - …`). A channel link without a tab downloads the channel's videos.

## Presets

Presets decide quality and format: maximum resolution, container (MP4 plays everywhere, MKV, WebM), audio only (MP3, M4A, Opus, FLAC, WAV), subtitles, embedded thumbnail, metadata and chapters, SponsorBlock (cut out sponsor segments, intros …) and the file name template.

Global presets are set up by administrators and visible to everyone; each user can create their own and choose a default with **Make default**. Raw yt-dlp arguments are deliberately not possible, because options like `--exec` could run commands on the server.

### Jellyfin, Kodi, Emby and Plex

- **Files for Jellyfin, Kodi and Plex** (in the preset) puts an `.nfo` and the thumbnail next to the video. They are deleted along with it.
- **Folders → As a series** stores channels as series and years as seasons. The episode number is month and day, so two videos of the same day share a number (in a [media folder](#media-folders) each gets its own). Turn off *Own folder* for subscriptions that use it.
- **Admin → Settings → Media server:** after finished downloads the media server looks for new videos on its own.

### Media folders

Enter the folders of your media server under **Admin → Settings → Media folders**. When downloading, in subscriptions and later in the library (*Select → Move*) you then choose where a video belongs:

| Kind | Result |
|---|---|
| Series | `Series/Season 2026/Series - S2026E529 - Title [id].mp4`; from a playlist `Season 01`, `S01E007` by position |
| Movies | `Title (2026)/Title (2026).mp4` |
| Videos, music | `Channel/Title [id].mp4` |

For series and movies Tubesy adds the `.nfo` and the thumbnail. Automatic clean-up never touches what is in a media folder. If you delete it in Tubesy *with its file*, it is gone from the media server as well.

**Docker:** mount the folder first, for example `- /volume1/media:/media`, then enter `/media/series`. The user from PUID/PGID needs write access. The folder must not be inside the download folder.

**Without Docker:** the service may only write to its own folders. Allow the media folder once, see [Debian](debian.md#allowing-media-folders).

If you choose nothing, a video goes to *My downloads* as always. Normal users only see a media folder if an administrator opens it to them.

## Library

All finished downloads – search, play in the browser, download to your device or delete (optionally with the file). Under **Playlists** every playlist is one collection that can be downloaded as a ZIP file in one go.

Not every browser plays every format (e.g. MKV in Safari); downloading always works.

## Hidden videos

A privacy mode for 18+ content or anything that should stay private.

- **Hide** a video with the eye icon – in the queue, in the library or for a whole playlist (playlist page → eye icon) – or tick **Hide** before downloading.
- **Automatically for 18+:** when a site reports an age rating of 18 or more (e.g. YouTube), the video is hidden while downloading. Turn this off under **Account → Privacy**.
- Hidden videos are **covered** everywhere: no thumbnail, *Hidden video* instead of title, channel and file name. **Tap to show** reveals one for the current view; leaving the page covers it again. The server only sends the details when you reveal a video.
- They are **not mixed into the library**: the tab **Hidden** lists them all (also from playlists).
- **Dashboards and the API never see them:** in the queue of [Heimdeck](https://github.com/MrLuigi938/heimdeck) a hidden download is shown as *Hidden video* without image, and it never appears in searches. Show it again with the eye icon.

## Selecting several videos

**Select** in the library (videos, playlists and hidden) turns on checkboxes. Pick videos one by one or with **Select all**, then:

- **As ZIP** – downloads the finished files in one archive (playlists as folders)
- **Hide** / **Show again**
- **Delete** – with or without the files; running downloads are skipped

On the phone the actions stay at the bottom of the screen.

## Clean up

**Library → Clean up…** deletes all your single videos, all playlists or everything in one go:

1. Choose what to delete and whether the files go too.
2. Tubesy shows what that means – *Really delete 42 videos and 3 playlists (61 GB)?* – and only then the red button deletes.

Running and waiting downloads are kept. Hidden videos are included; downloads of other users never are. Videos **protected** with the lock are not deleted by any clean-up.

**Automatically:** under **Account → Clean up automatically** you can have your finished downloads deleted after a number of days (with their files, checked once an hour). Administrators can also set *Clean up when less than this is free* under *Admin → Settings*: Tubesy then deletes the oldest finished downloads of all users until there is enough room again.

## Subscriptions

**Subscriptions** downloads the new videos of channels and playlists by itself.

1. Paste a channel or playlist link (or click **Subscribe** after checking a playlist on the download page).
2. Choose the preset, how often Tubesy looks for new videos (hourly to weekly) and whether the newest 3–25 videos or everything that is there already should be downloaded right away – otherwise only videos that come out from now on. If there are [media folders](#media-folders), you choose here as well where the videos belong.
3. With **Own folder** the videos go into a folder named after the channel and show up as a playlist in the library; **Hide** hides every new video.

Tubesy remembers every video a subscription has seen, so deleted downloads are never fetched again. Subscriptions can be checked right away, paused, edited and ended – downloaded videos stay.

**Only certain videos** filters by words in the title and by length and leaves out Shorts or live streams. Videos that were sorted out count as known and do not follow after a change of the filter. Tubesy decides about running streams and premieres once they are over.

## Notifications

**Account → Notifications** sends a message when a download is finished or has failed – for a playlist or a subscription one message for all its videos. Hidden videos are never named.

- **In the browser:** while Tubesy is open in the background (the browser asks for permission once).
- **ntfy:** the topic address, e.g. `https://ntfy.sh/my-secret-topic` or your own ntfy server, optionally with an access token.
- **Telegram:** the token of your bot (from @BotFather) and your chat ID.

**Send a test** checks the settings right away.

## Sharing from the phone

Tubesy can be installed as an app (browser menu → *Install app* / *Add to Home Screen*, or **Account → App**). Browsers only install web apps over **HTTPS** – open Tubesy through your [reverse proxy](reverse-proxy.md) with `https://`; over `http://<ip>:8080` in the home network they offer a plain shortcut at most. On Android it then appears in the share menu: share a video from the YouTube app to **Tubesy** and the check starts right away.

On the desktop, a bookmark works too: `https://<your-tubesy>/?url=` followed by the link opens Tubesy with it.

**On a PC:** drag the button under **Account → Send to Tubesy from the browser** to the bookmarks bar. A click on it opens the current page in Tubesy.

## Podcast feed

**Account → Podcast feed** gives you an address where any podcast app finds your audio downloads. Anybody who knows the address can listen; *New address* makes the old one invalid. If a protection such as Authelia sits in front of Tubesy, exempt `/api/feeds/`.

## Users, invitations and quotas

**Admin → Users:** create users, make them administrators, set a password, lock them or set a storage quota. Every user has their own folder and only sees their own downloads; administrators see everything under **Admin → All downloads**.

**Admin → Invitations:** create invitation links (for one or more people, valid 1/7/30 days or unlimited, optionally as administrator). The link is shown only once. Registration can also be *open* or *closed*.

## Account and sessions

Under **Account** everyone sees their storage use, changes their password and the language, and sees all devices they are signed in on – unknown sessions can be ended there.

## API keys and dashboards

**Account → API keys** creates a key for dashboards (e.g. [Heimdeck](https://github.com/MrLuigi938/heimdeck)), scripts or shortcuts – *read only* or *read & downloads*. Details: [API](api.md).

## Forgot your password?

An administrator can set a new password under **Admin → Users**. If no administrator can sign in any more, reset it on the server:

```sh
# Docker
docker exec -it tubesy python -m app.cli reset-password <user> <new-password>
# without Docker
sudo -u tubesy sh -c 'set -a; . /etc/default/tubesy; cd /opt/tubesy && venv/bin/python -m app.cli reset-password <user> <new-password>'
```

This also unlocks the account and signs out all of its sessions.
