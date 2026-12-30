# Changelog

All notable changes to Tubesy. Versions follow [semantic versioning](https://semver.org/).

## [1.2.1]

Every page and dialog was checked at twelve widths in both languages.

- The download button was cut off after checking a playlist, on every screen size
- Settings: one long folder path squeezed the whole form to a narrow strip
- The server stood still when many tabs or devices asked at the same time: all workers waited for a database connection
- Tablets: the menu no longer pushes *Sign out* out of the picture; narrow windows get the menu button
- Phones: titles in the queue are readable (two lines, buttons below), invitations, playlists, users and the administration tabs fit the screen
- Long titles without spaces, long names and paths wrap instead of running out of their box
- Buttons next to each other are equally high, better contrast in both themes: placeholders, frames of input fields, paused subscriptions, locked users
- Screen readers: errors are read out, buttons name their video, selections and tabs tell their state; the library tabs work with the arrow keys
- Queue: long errors can be unfolded, percentages follow the language, long names stay inside the card, titles from right to left read correctly
- Every page has its own title in the browser tab
- Touch: larger buttons, the play sign is visible, and the *Are you human?* window understands tapping, scrolling and dragging
- Error messages stay longer, can be closed, and appear inside an open dialog instead of behind it
- The interface is sent compressed: about a third of the data
- The API documentation follows the dark theme
- Videos without a date got yesterday's date in media folders when they finished shortly after midnight

## [1.2.0]

Media folders, single sign-on and a much better *Download anyway*. The [release notes](docs/releases/1.2.0.md) explain it in detail.

**New**

- Single sign-on with OpenID Connect: Authentik, Authelia, Keycloak, Pocket ID, Zitadel, Google, Microsoft and others, with automatic accounts, allowed groups and an administrator group; existing accounts are linked by their owner under Account. Signing in with a password can be switched off for users.
- Download anyway finds far more: adverts before the film are fast-forwarded instead of downloaded, cookie banners declined, streams without a telling name or type recognized by content, nested and late players started, and the headers the player sent are passed on. Embedded players of sites yt-dlp knows are used, too. DRM, human checks and logins are named as the reason instead of "no video found".
- Own cookies (cookies.txt) per user for sites that need a login (#2).
- Failed downloads are tried again on their own when it makes sense; premieres are waited for.
- yt-dlp updates itself daily, not only on start.
- Videos can be protected from every clean-up.
- The check tells which videos you already have.
- When a page asks whether you are human, Tubesy shows it to you in a window; after you have answered the check yourself, the download goes on. Tubesy never clicks such a check.
- Download only a part of a video (start and end), and pick a format per video (#5).
- Subscriptions can be filtered by title and length and leave out Shorts and live streams.
- Media servers: .nfo and thumbnail next to the video, folder layouts per channel or as a series, and Jellyfin, Emby or Plex look for new videos after a download (#4).
- Media folders: finished downloads are moved to the series, movie, video or music folder of your media server and named the way it expects. Chosen per download or subscription, or later in the library.
- Subscriptions can start with everything that is in a playlist already.
- Podcast feed with your audio downloads.
- Bookmark button that sends the current page to Tubesy.
- Backup and restore under Admin → Settings (#6).
- Cookies, client secrets and media server keys are encrypted in the database (#2).

**Fixed**

- Broken connections are tried again with pauses, and an unreachable page is no longer called a page without a video.
- Subscribed YouTube playlists with more than 50 videos: new ones at the end of the list were never noticed.
- A new subscription counted the videos of a deleted one as its own.
- All times were shown one or two hours off outside of UTC.
- Subtitles next to a video are deleted along with it.
- Users who were online could not be blocked or deleted, nor get a new password (error 500).
- Canceling a live stream left ffmpeg running, which kept downloading and held the slot.
- The same video in another quality was not downloaded, and deleting one entry removed the file of both.
- Files kept on disk after removing the entry no longer escape the quota; they can be deleted under Account.
- Blocked users no longer download anything, neither from the queue nor through subscriptions.
- A ZIP goes on when one file is missing and names it; other errors break the transfer off visibly.
- Administrators no longer see the downloads of others in their own queue and library.
- The API documentation was a blank page; it now comes from Tubesy itself.
- Error messages of hidden videos no longer give away the video.
- Lists are refreshed after the live connection was interrupted.
- Redirects and frames are checked for local addresses as well.
- Better contrast of buttons and labels, larger touch targets.

## [1.1.1]

- Download anyway really forces it: if yt-dlp does not know the page, a headless Chromium (part of the image) opens it, starts the player and catches the stream it loads – also for videos put together by JavaScript; the page source (video tags, og:video, stream addresses, iframes) is searched as well; the file is named after the page
- Download anyway no longer grabs ad clips or decoy videos: every video found is measured first and the longest one wins (a 30-minute episode no longer turns into a 39-second clip); the browser clicks into the player like a person, closes ad pop-ups and sends the player's own address as referer
- Browser impersonation for yt-dlp (curl_cffi): sites that block plain requests, e.g. Vimeo or pages behind Cloudflare, work again
- Account → App → *Check what is missing*: shows on the device itself whether HTTPS, manifest, icons and service worker are in place and whether the browser offers to install
- Installing as an app behind a bot protection or login (Anubis, Authelia …): the manifest is requested with cookies, the check list detects a protection that redirects the app files, and the reverse-proxy guide has the rules to let them through

## [1.1.0]

Subscriptions, hidden videos and order.

- Subscriptions: channels and playlists are checked hourly to weekly and their new videos downloaded – with preset, own folder, hiding and optionally the newest videos right away; seen videos are never fetched twice
- Hidden videos: covered in Tubesy (no thumbnail, title or file name until tapped), a library tab of their own, never shown to dashboards like Heimdeck or the API; videos rated 18+ are hidden automatically (per user, can be turned off)
- Notifications when downloads are finished or failed: ntfy (with token), Telegram and the browser; one message per playlist or subscription round, hidden videos never named
- Select several videos or playlists: download as one ZIP, hide or show, delete
- Clean up: delete all single videos, playlists or everything, with a second confirmation that shows the numbers; automatic rules by age (per user) and free space (per instance)
- Download anyway when the check fails; the real title is filled in by yt-dlp
- Installable as an app in every Chromium browser (PNG icons, service worker); Account → App explains when HTTPS is missing
- The storage quota is checked before and during a download, not only at its start
- Links to local addresses (home network) need an administrator's permission for normal users
- Database migrations: existing installations get new fields on start

## [1.0.0]

The first public release.

- Downloads from YouTube (videos, playlists, channels) and more than 1000 other sites with yt-dlp, with preview, live progress, cancel and retry
- Playlists with selection of single videos, numbered folders and ZIP download
- Presets for resolution, container, audio only, subtitles, thumbnail, metadata, chapters, SponsorBlock and file names; global and per user
- Library with search, playback in the browser and download
- User accounts with roles, invitation links, open/invite-only/closed registration, a folder per user, storage quotas and fair queueing
- Security for public instances: Argon2, HttpOnly cookies, CSRF protection, sign-in rate limit, session overview, security headers
- English and German interface, chosen during setup and changeable at any time
- Version in the footer and a hint when a new release is out (can be turned off)
- API with keys for dashboards and automations
- Docker image for amd64 and arm64, install script for Debian/Ubuntu and a script for a Proxmox LXC container
- `reset-password` command for locked-out administrators
