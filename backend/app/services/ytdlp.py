"""Everything that talks to yt-dlp.

yt-dlp is always run as a subprocess: a hanging extractor cannot block the
server, downloads can be cancelled by killing the process, and a yt-dlp
update takes effect without restarting Tubesy.
"""
import asyncio
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .. import config
from .cookies import temporary as temporary_cookies
from .proc import GROUP, kill_tree

SPONSORBLOCK_CATEGORIES = {
    "sponsor", "intro", "outro", "selfpromo", "preview", "filler", "interaction", "music_offtopic",
}
DEFAULT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"

PROGRESS_PREFIX = "TSPROG:"
POST_PREFIX = "TSPOST:"
FILE_PREFIX = "TSFILE:"
META_PREFIX = "TSMETA:"
# Printed once per video before the download starts (JSON object).
META_FIELDS = "id,title,uploader,channel,duration,thumbnail,age_limit,filesize,filesize_approx,webpage_url,description,upload_date,extractor_key"


class PresetOptions(BaseModel):
    """Curated subset of yt-dlp options. Raw yt-dlp flags are deliberately not
    accepted, because options such as --exec would allow running commands."""

    mode: Literal["video", "audio"] = "video"
    quality: Literal["best", "2160", "1440", "1080", "720", "480", "360"] = "best"
    container: Literal["any", "mp4", "mkv", "webm"] = "mp4"
    audio_format: Literal["best", "mp3", "m4a", "opus", "flac", "wav"] = "mp3"
    audio_quality: Literal["best", "320", "256", "192", "128"] = "best"
    subtitles: bool = False
    auto_subtitles: bool = False
    sub_langs: str = "de,en"
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    embed_chapters: bool = True
    # .nfo file and picture next to the video, for Jellyfin, Kodi and Plex
    media_server: bool = False
    # Only for a single download, never part of a preset (see routers/downloads.py).
    section_start: float | None = Field(None, ge=0, le=360_000)
    section_end: float | None = Field(None, gt=0, le=360_000)
    format_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_.\-]{1,60}$")

    @model_validator(mode="after")
    def _section(self):
        if self.section_end is not None and self.section_end <= (self.section_start or 0):
            raise ValueError("Das Ende muss nach dem Anfang liegen")
        return self

    @property
    def cut(self) -> bool:
        return self.section_start is not None or self.section_end is not None
    sponsorblock_remove: list[str] = Field(default_factory=list)
    output_template: str = DEFAULT_TEMPLATE

    @field_validator("sub_langs")
    @classmethod
    def _langs(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.*,\-]{1,100}", v or "x"):
            raise ValueError("Ungültige Untertitel-Sprachen")
        return v or "de,en"

    @field_validator("sponsorblock_remove")
    @classmethod
    def _sponsor(cls, v: list[str]) -> list[str]:
        unknown = set(v) - SPONSORBLOCK_CATEGORIES
        if unknown:
            raise ValueError(f"Unbekannte SponsorBlock-Kategorien: {', '.join(sorted(unknown))}")
        return sorted(set(v))

    @field_validator("output_template")
    @classmethod
    def _template(cls, v: str) -> str:
        v = v.strip() or DEFAULT_TEMPLATE
        if len(v) > 200 or v.startswith(("/", "\\", "~")) or ".." in v or "\n" in v:
            raise ValueError("Ungültige Dateinamen-Vorlage")
        if "%(ext)s" not in v:
            raise ValueError("Die Vorlage muss %(ext)s enthalten")
        return v


BUILTIN_PRESETS: list[tuple[str, dict]] = [
    ("Beste Qualität (MP4)", PresetOptions().model_dump()),
    ("1080p (MP4)", PresetOptions(quality="1080").model_dump()),
    ("720p (MP4)", PresetOptions(quality="720").model_dump()),
    ("Beste Qualität (MKV, Untertitel)", PresetOptions(container="mkv", subtitles=True).model_dump()),
    ("Audio (MP3)", PresetOptions(mode="audio", audio_format="mp3", audio_quality="320").model_dump()),
    ("Audio (Original)", PresetOptions(mode="audio", audio_format="best").model_dump()),
]

# English names for the built-in presets, used when English is picked during setup.
BUILTIN_NAMES_EN = {
    "Beste Qualität (MP4)": "Best quality (MP4)",
    "Beste Qualität (MKV, Untertitel)": "Best quality (MKV, subtitles)",
}


def clock(seconds: float) -> str:
    """A time that may be part of a file name: 1h02m03s."""
    h, rest = divmod(round(seconds), 3600)
    return (f"{h}h" if h else "") + f"{rest // 60:02d}m{rest % 60:02d}s"


def build_args(
    opts: PresetOptions, home: Path, temp: Path, url: str, prefix: str = "",
    referer: str | None = None, title: str | None = None, impersonate: bool = False,
    user_agent: str | None = None, cookies: Path | None = None,
    headers: dict[str, str] | None = None, as_browser: bool = False,
) -> list[str]:
    """The yt-dlp command for one download.

    referer/title are for media Tubesy found on a page itself (the page is sent
    as referer, its title names the file); impersonate makes the generic
    extractor fetch pages like a browser. headers are what the player sent along;
    as_browser makes every request look like Chrome's."""
    args = [
        config.YTDLP_PYTHON, "-m", "yt_dlp",
        "--newline", "--progress", "--no-colors", "--no-simulate", "--no-playlist",
        "--no-mtime", "--windows-filenames", "--ignore-config",
        "--cache-dir", str(config.CACHE_DIR / "yt-dlp"),
        "-P", f"home:{home}", "-P", f"temp:{temp}",
        "--progress-template",
        f"download:{PROGRESS_PREFIX}%(progress.status)s|%(progress.downloaded_bytes)s|"
        "%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|"
        "%(info.format_id)s",
        "--progress-template", f"postprocess:{POST_PREFIX}%(progress.status)s|%(progress.postprocessor)s",
        "--print", f"after_move:{FILE_PREFIX}%(filepath)s",
        "--print", f"video:{META_PREFIX}%(.{{{META_FIELDS}}})j",
    ]

    if opts.mode == "audio":
        args += ["-f", "ba/b", "-x"]
        if opts.audio_format != "best":
            args += ["--audio-format", opts.audio_format]
        args += ["--audio-quality", "0" if opts.audio_quality == "best" else f"{opts.audio_quality}K"]
    else:
        # A picked format; if the site no longer has it, the best one is better than nothing.
        picked = f"{opts.format_id}[acodec=none]+ba/{opts.format_id}/" if opts.format_id else ""
        args += ["-f", f"{picked}bv*+ba/b"]
        sort = [] if opts.quality == "best" else [f"res:{opts.quality}"]
        if opts.container == "mp4":
            sort += ["vcodec:h264", "ext:mp4:m4a"]
        elif opts.container == "webm":
            sort += ["ext:webm:webm"]
        if sort:
            args += ["-S", ",".join(sort)]
        if opts.container != "any":
            args += ["--merge-output-format", opts.container, "--remux-video", opts.container]
        if opts.subtitles or opts.auto_subtitles:
            args += ["--sub-langs", opts.sub_langs, "--embed-subs"]
            args += ["--write-subs"] if opts.subtitles else []
            args += ["--write-auto-subs"] if opts.auto_subtitles else []
        if opts.media_server:
            args += ["--write-thumbnail", "--convert-thumbnails", "jpg"]
        if opts.embed_chapters:
            args += ["--embed-chapters"]
        if opts.sponsorblock_remove and not opts.cut:
            args += ["--sponsorblock-remove", ",".join(opts.sponsorblock_remove)]

    if opts.cut:
        # Cutting exactly there means encoding the clip anew; without it, it would
        # start at the previous key frame, often seconds too early.
        end = "inf" if opts.section_end is None else f"{opts.section_end:g}"
        args += ["--download-sections", f"*{opts.section_start or 0:g}-{end}", "--force-keyframes-at-cuts"]
    if opts.embed_thumbnail:
        args += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]
    if opts.embed_metadata:
        args += ["--embed-metadata"]

    # The prefix is literal text, so '%' has to be escaped for yt-dlp's template engine.
    # It goes in front of the file name, not in front of any sub-folders in the template.
    if referer:
        args += ["--referer", referer]
    if user_agent:
        args += ["--user-agent", user_agent]
    if cookies:
        args += ["--cookies", str(cookies)]
    for name, value in (headers or {}).items():
        args += ["--add-headers", f"{name}:{value}"]
    if as_browser:
        args += ["--impersonate", "chrome"]
    if impersonate:
        args += ["--extractor-args", "generic:impersonate"]
    template = opts.output_template
    if title:
        # Literal text for yt-dlp's template engine, and a valid file name.
        literal = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")[:150] or "video"
        template = template.replace("%(title)s", literal.replace("%", "%%"))
    if opts.cut:
        end = clock(opts.section_end) if opts.section_end is not None else "Ende"
        template = template.replace(".%(ext)s", f" ({clock(opts.section_start or 0)}-{end}).%(ext)s")
    folder, _, name = template.rpartition("/")
    template = f"{folder}/" if folder else ""
    args += ["-o", template + prefix.replace("%", "%%") + name]
    args += ["--", url]
    return args


def normalize_url(url: str) -> str:
    url = url.strip()
    # A bare YouTube channel URL lists its tabs; the "videos" tab is what people mean.
    m = re.fullmatch(r"(https?://(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+))/?", url)
    return f"{m.group(1)}/videos" if m else url


class ProbeError(Exception):
    pass


def _formats(info: dict) -> list[dict]:
    """The pictures a video comes in, best first; doubles (the same as HLS, say) once."""
    best: dict[tuple, dict] = {}
    for f in info.get("formats") or []:
        codec = (f.get("vcodec") or "").split(".")[0]
        codec = {"avc1": "H.264", "h264": "H.264", "hev1": "H.265", "hvc1": "H.265", "vp09": "VP9", "vp9": "VP9", "av01": "AV1"}.get(codec, codec)
        if not f.get("format_id") or codec in ("none", "") or not f.get("height") or f.get("has_drm"):
            continue
        key = (f["height"], round(f.get("fps") or 0), codec)
        size = f.get("filesize") or f.get("filesize_approx")
        if key not in best or (size and not best[key]["size"]) or not str(f.get("protocol", "")).startswith("m3u8"):
            best[key] = {"id": f["format_id"], "height": f["height"], "fps": key[1] or None, "codec": codec, "ext": f.get("ext"),
                         "size": int(size) if size else None}
    return sorted(best.values(), key=lambda f: (-f["height"], -(f["fps"] or 0), f["codec"]))[:40]


def _thumb(info: dict) -> str | None:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = info.get("thumbnails") or []
    return thumbs[-1].get("url") if thumbs else None


async def probe(url: str, max_items: int, timeout: float = 120, cookies: str | None = None) -> dict:
    """Fetches metadata for a URL without downloading. Playlists are listed flat."""
    url = normalize_url(url)
    with temporary_cookies(cookies) as jar:
        proc = await asyncio.create_subprocess_exec(
            config.YTDLP_PYTHON, "-m", "yt_dlp", "-J", "--flat-playlist", "--no-warnings", "--ignore-config",
            "--playlist-end", str(max_items), "--cache-dir", str(config.CACHE_DIR / "yt-dlp"),
            *(["--cookies", str(jar)] if jar else []), "--", url,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **GROUP,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            raise ProbeError("Zeitüberschreitung beim Abrufen der Informationen")
        finally:
            if proc.returncode is None:
                kill_tree(proc)
                await proc.wait()
    if proc.returncode != 0:
        lines = [l for l in err.decode(errors="replace").splitlines() if l.strip()]
        msg = next((l for l in reversed(lines) if l.startswith("ERROR:")), lines[-1] if lines else "Unbekannter Fehler")
        raise ProbeError(msg.removeprefix("ERROR: "))
    info = json.loads(out)

    base = {
        "url": url,
        "title": info.get("title"),
        "uploader": info.get("uploader") or info.get("channel"),
        "thumbnail": _thumb(info),
        "extractor": info.get("extractor_key") or info.get("extractor"),
    }
    if info.get("_type") == "playlist":
        entries = []
        for i, entry in enumerate(info.get("entries") or [], start=1):
            if not entry:
                continue
            entry_url = entry.get("url") or entry.get("webpage_url")
            if not entry_url:
                continue
            if entry.get("_type") == "url" and entry.get("ie_key", "").endswith("Tab"):
                continue  # nested tab listing, not a video
            entries.append({
                "index": entry.get("playlist_index") or i,
                "url": entry_url,
                "video_id": entry.get("id"),
                "title": entry.get("title") or entry_url,
                "duration": entry.get("duration"),
                "thumbnail": _thumb(entry),
                "uploader": entry.get("uploader") or entry.get("channel") or base["uploader"],
                "age_limit": entry.get("age_limit"),
                "live_status": entry.get("live_status"),
            })
        return {**base, "type": "playlist", "count": len(entries), "entries": entries}

    return {
        **base,
        "type": "video",
        "url": info.get("webpage_url") or url,
        "video_id": info.get("id"),
        "duration": info.get("duration"),
        "age_limit": info.get("age_limit"),
        "formats": _formats(info),
    }


_KNOWN = """import sys
from yt_dlp.extractor import gen_extractor_classes
known = [e for e in gen_extractor_classes() if e.ie_key() != "Generic" and e.working()]
for url in sys.argv[1:]:
    if any(e.suitable(url) for e in known):
        print(url)"""


async def known_pages(urls: list[str]) -> list[str]:
    """Those of the addresses that yt-dlp has an extractor of its own for."""
    if not urls:
        return []
    proc = await asyncio.create_subprocess_exec(
        config.YTDLP_PYTHON, "-c", _KNOWN, *urls,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **GROUP,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    except asyncio.TimeoutError:
        return []
    finally:
        if proc.returncode is None:
            kill_tree(proc)
    return [u for u in out.decode().split() if u in urls]


async def version() -> str:
    proc = await asyncio.create_subprocess_exec(
        config.YTDLP_PYTHON, "-m", "yt_dlp", "--version",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    return out.decode().strip() or "unbekannt"


async def self_update() -> str:
    """Upgrades yt-dlp inside the running interpreter's environment."""
    proc = await asyncio.create_subprocess_exec(
        config.YTDLP_PYTHON, "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
        "-q", "-U", "yt-dlp[default,curl-cffi]",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **GROUP,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 600)
    except asyncio.TimeoutError:
        raise RuntimeError("Zeitüberschreitung")
    finally:
        if proc.returncode is None:
            kill_tree(proc)
    if proc.returncode != 0:
        raise RuntimeError(out.decode(errors="replace")[-500:])
    return await version()


_sites_cache: tuple[str, list[str]] | None = None


async def supported_sites() -> list[str]:
    """Site names yt-dlp can handle, deduplicated (e.g. 'youtube:tab' -> 'youtube')."""
    global _sites_cache
    current = await version()
    if _sites_cache and _sites_cache[0] == current:
        return _sites_cache[1]
    proc = await asyncio.create_subprocess_exec(
        config.YTDLP_PYTHON, "-m", "yt_dlp", "--list-extractors", "--ignore-config",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    names: dict[str, str] = {}
    for line in out.decode(errors="replace").splitlines():
        name = line.split(":", 1)[0].split(" (CURRENTLY BROKEN)")[0].strip()
        if not name or name.lower() in {"generic", "generic:quoted-html"} or "BROKEN" in line:
            continue
        names.setdefault(name.lower(), name)
    sites = sorted(names.values(), key=str.lower)
    _sites_cache = (current, sites)
    return sites
