"""Bounded Signal video downloads for the local vLLM chat API."""
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile

import httpx

MAX_VIDEO_BYTES = 50 * 1024 * 1024
MAX_VIDEO_SECONDS = 120
VIDEO_FORMATS = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}


class VideoError(ValueError):
    """A user-facing attachment error; never includes server paths or responses."""


def fetch_message_videos(message, api_url):
    attachments = message.get("attachments") or []
    videos = [a for a in attachments if str(a.get("contentType", "")).startswith("video/")]
    if not videos:
        # A still thumbnail cannot answer questions about movement in a quoted clip.
        quote = message.get("quote") or {}
        if not attachments and any(str(a.get("contentType", "")).startswith("video/")
                                   for a in quote.get("attachments") or []):
            raise VideoError("Please attach the video again so I can analyze the clip, rather than its thumbnail.")
        return []
    if len(videos) != 1:
        raise VideoError("Please send one video at a time.")
    attachment = videos[0]
    fmt = VIDEO_FORMATS.get(attachment.get("contentType"))
    if fmt is None:
        raise VideoError("Please send an MP4, MOV, or WebM video.")
    attachment_id = attachment.get("id", "")
    if not isinstance(attachment_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,256}", attachment_id):
        raise VideoError("This video attachment is unavailable. Please send it again.")
    try:
        with tempfile.TemporaryDirectory(prefix="signal-video-") as directory:
            path = Path(directory) / f"clip.{fmt}"
            size = 0
            with httpx.stream("GET", f"{api_url.rstrip('/')}/v1/attachments/{attachment_id}",
                              timeout=60, follow_redirects=False) as response:
                response.raise_for_status()
                with path.open("wb") as output:
                    for chunk in response.iter_bytes(64 * 1024):
                        size += len(chunk)
                        if size > MAX_VIDEO_BYTES:
                            raise VideoError("Please send a video smaller than 50 MiB.")
                        output.write(chunk)
            probe = subprocess.run([
                "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-format_whitelist", "mov,matroska,webm", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                "-of", "json", str(path),
            ], capture_output=True, timeout=15, check=True)
            metadata = json.loads(probe.stdout)
            duration = float(metadata.get("format", {}).get("duration", 0))
            streams = metadata.get("streams", [])
            if not streams or not math.isfinite(duration) or duration <= 0:
                raise VideoError("I couldn't read this video. Please send a valid MP4, MOV, or WebM clip.")
            if duration > MAX_VIDEO_SECONDS:
                raise VideoError("Please trim the video to two minutes or less.")
            width, height = streams[0].get("width", 0), streams[0].get("height", 0)
            if width <= 0 or height <= 0 or width * height > 3840 * 2160:
                raise VideoError("Please send a video with a resolution of 4K or lower.")
            return [{"video": {"format": fmt, "source": {"bytes": path.read_bytes()}}}]
    except VideoError:
        raise
    except (httpx.HTTPError, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        raise VideoError("I couldn't download or read this video. Please try sending it again.") from error
