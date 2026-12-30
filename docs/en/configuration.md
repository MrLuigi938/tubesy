# Configuration

[← Installation](installation.md) · [Deutsch](../de/configuration.md)

Most settings are made in the web interface under **Admin → Settings**. Only what is needed before the start is set with environment variables (Docker: `environment:` / `.env`, without Docker: `/etc/default/tubesy`).

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `PUID` / `PGID` | `1000` | Docker only: user/group Tubesy runs as and writes files with |
| `TZ` | `Etc/UTC` | time zone, e.g. `Europe/London` |
| `PORT` | `8080` | port inside the container / of the service |
| `YTDLP_AUTO_UPDATE` | `true` | update yt-dlp on every start and once a day (sites change often) |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | address/network of your reverse proxy; only from there `X-Forwarded-*` is trusted. The Compose file sets `172.16.0.0/12` (all Docker networks) |
| `COOKIE_SECURE` | `auto` | `auto` sets the Secure cookie flag for HTTPS requests, `true` always |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | – | create the administrator without the setup wizard (only while there is no user) |
| `CONFIG_DIR` | `/config` | database, cache, temporary files |
| `DOWNLOAD_DIR` | `/downloads` | where the videos are saved |

## Settings in the web interface

**Admin → Settings**

| Setting | Default | |
|---|---|---|
| Concurrent downloads (total) | 3 | how many downloads run at the same time |
| Concurrent downloads per user | 2 | keeps one big playlist from blocking everyone else |
| Max. items per playlist | 500 | longer playlists and channels are cut off when checked; subscriptions read YouTube playlists to the end regardless (5000 videos at most) |
| Default quota for new users | unlimited | in GB, can be changed per user |
| Sign-in valid for | 30 days | with "Stay signed in"; otherwise one day |
| Minimum password length (users) | 6 | administrators always need at least 6 |
| Tell me about new versions | on | asks GitHub twice a day, see [Updating](updating.md) |
| Clean up when less than this is free | off | in GB; hourly the oldest finished downloads of all users are deleted until there is room again. Protected videos and media folders are left alone |
| Users may download links to local addresses | off | links like `http://192.168.1.10/…` or `http://nas.local/…`. Keep it off on public instances, otherwise invited people can reach devices in your home network through Tubesy. Administrators always may |

On the same page: [media folders](usage.md#media-folders), media server, backup and yt-dlp. [Sign-in with Authentik & co.](sso.md) has a tab of its own.

**Admin → Invitations:** registration *closed*, *invitation only* (default) or *open*.

The language is chosen per browser – during setup, on the sign-in page or under **Account**.

**Per user under Account:** *Hide videos rated 18+ automatically* (on by default, see [Hidden videos](usage.md#hidden-videos)), [notifications](usage.md#notifications) via ntfy, Telegram or the browser, and *Clean up automatically* after a number of days.

## Data and backup

**In the browser:** *Admin → Settings → Backup* downloads accounts, settings, presets, subscriptions and library entries as a ZIP and restores them, on another instance as well. Videos are not included. If the media folders are somewhere else on the other instance, change their paths there afterwards.

Cookies, client secrets and the media server's key are encrypted in the database. The key to them is `secret.key` in the same folder: **back up both together**, without it these entries are lost. The ZIP contains it, so keep it like a password.

Everything except the videos is in **one folder**: `/config` (Docker) or `/var/lib/tubesy/config`. To back up, stop Tubesy and copy that folder (`tubesy.db` is the database). The videos are ordinary files in the download folder: `<download folder>/<username>/…`.
