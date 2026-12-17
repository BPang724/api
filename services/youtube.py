"""Helpers for validating YouTube URLs and retrieving public video metadata."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

YOUTUBE_VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


class YouTubeVideoUnavailableError(Exception):
    """Raised when YouTube cannot provide metadata for a video."""


class YouTubeMetadataError(Exception):
    """Raised when the YouTube metadata service cannot be reached."""


def normalize_youtube_url(source_url: str) -> tuple[str, str]:
    """Return a validated YouTube video ID and its canonical watch URL."""

    try:
        parsed_url = urlsplit(source_url.strip())
        hostname = parsed_url.hostname
        port = parsed_url.port
    except ValueError as exc:
        raise ValueError("請輸入有效的 YouTube 影片網址。") from exc

    if (
        parsed_url.scheme.lower() not in {"http", "https"}
        or hostname is None
        or hostname.lower() not in YOUTUBE_HOSTS
        or parsed_url.username is not None
        or parsed_url.password is not None
        or port is not None
    ):
        raise ValueError("請輸入有效的 YouTube 影片網址。")

    video_id = ""
    hostname = hostname.lower()
    path_parts = [part for part in parsed_url.path.split("/") if part]
    if hostname in {"youtu.be", "www.youtu.be"}:
        video_id = path_parts[0] if path_parts else ""
    elif parsed_url.path.rstrip("/") == "/watch":
        video_id = parse_qs(parsed_url.query).get("v", [""])[0]
    elif (
        hostname in {
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "music.youtube.com",
        }
        and len(path_parts) == 2
        and path_parts[0] in {"embed", "shorts", "live", "v"}
    ):
        video_id = path_parts[1]
    elif (
        hostname in {"youtube-nocookie.com", "www.youtube-nocookie.com"}
        and len(path_parts) == 2
        and path_parts[0] == "embed"
    ):
        video_id = path_parts[1]

    if not YOUTUBE_VIDEO_ID_PATTERN.fullmatch(video_id):
        raise ValueError("網址中找不到有效的 YouTube 影片 ID。")

    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def fetch_youtube_title(video_id: str) -> str:
    """Fetch a public video's title from YouTube's keyless oEmbed endpoint."""

    if not YOUTUBE_VIDEO_ID_PATTERN.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID.")

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    endpoint = "https://www.youtube.com/oembed?" + urlencode(
        {"url": canonical_url, "format": "json"}
    )
    request = Request(endpoint, headers={"User-Agent": "AutOutline/1.0"})
    try:
        with urlopen(request, timeout=5) as response:
            metadata = json.loads(response.read(65536))
    except HTTPError as exc:
        if exc.code in {400, 401, 403, 404}:
            raise YouTubeVideoUnavailableError from exc
        raise YouTubeMetadataError from exc
    except (
        URLError,
        TimeoutError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        raise YouTubeMetadataError from exc

    title = metadata.get("title") if isinstance(metadata, dict) else None
    if not isinstance(title, str) or not title.strip():
        raise YouTubeMetadataError("YouTube returned no video title.")
    return title.strip()