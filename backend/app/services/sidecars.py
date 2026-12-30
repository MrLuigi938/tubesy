"""Files that belong to a video: the .nfo and picture for media servers, subtitles.

They share the video's name ("Clip [id].mp4", "Clip [id].nfo", "Clip [id].jpg",
"Clip [id].de.srt"), which is how Jellyfin, Kodi and Plex find them.
"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

SUFFIXES = {".nfo", ".jpg", ".srt", ".vtt", ".ass", ".lrc"}
# Not allowed in XML 1.0, but seen in video descriptions.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


def clean(text: object) -> str:
    return _CONTROL.sub("", str(text))


def belongs_to(path: Path, main: Path) -> bool:
    return path.suffix.lower() in SUFFIXES and path.name.startswith(f"{main.stem}.")


def delete_with_sidecars(main: Path) -> None:
    """Deletes a file and what belongs to it, unless another version (the MP3 of
    the same video, say) still uses it."""
    main.unlink(missing_ok=True)
    others = [p for p in main.parent.iterdir() if p.is_file() and p.name.startswith(f"{main.stem}.")]
    if all(belongs_to(p, main) for p in others):
        for p in others:
            p.unlink(missing_ok=True)


def write_nfo(main: Path, title: str, meta: dict, show: str | None = None) -> None:
    """A Kodi-style .nfo: an episode if the name says so ("S2026E0529"), else a movie."""
    episode = re.search(r"\bS(\d{1,4})E(\d{1,6})\b", main.stem)
    root = ET.Element("episodedetails" if episode else "movie")

    def add(tag: str, value: object, **attributes: str) -> None:
        if value not in (None, ""):
            ET.SubElement(root, tag, attributes).text = clean(value)

    add("title", title)
    add("plot", meta.get("description"))
    channel = meta.get("channel") or meta.get("uploader")
    if episode:
        add("showtitle", show or channel)
        add("season", int(episode[1]))
        add("episode", int(episode[2]))
    add("studio", channel)
    add("director", channel)
    try:
        day = datetime.strptime(str(meta.get("upload_date")), "%Y%m%d")
    except ValueError:
        pass
    else:
        add("aired" if episode else "premiered", day.strftime("%Y-%m-%d"))
        add("year", day.year)
    if meta.get("duration"):
        add("runtime", max(1, round(meta["duration"] / 60)))
    add("uniqueid", meta.get("id"), type=str(meta.get("extractor_key") or "tubesy").lower(), default="true")
    ET.indent(root)
    ET.ElementTree(root).write(main.with_suffix(".nfo"), encoding="utf-8", xml_declaration=True)
