"""Bounded Signal video downloads for the local vLLM chat API."""
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import time

from image_tools import _directory, RETENTION_SECONDS, KEEP_MESSAGES

import httpx

MAX_VIDEO_BYTES = 50 * 1024 * 1024
MAX_VIDEO_SECONDS = 120
VIDEO_FORMATS = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}


class VideoError(ValueError):
    """A user-facing attachment error; never includes server paths or responses."""


def _video_attachments(message):
    return [a for a in message.get("attachments") or []
            if str(a.get("contentType", "")).startswith("video/")]


def _video_index(recipient):
    try:
        entries = json.loads((_directory(recipient) / "video-messages.json").read_text())
        return [entry for entry in entries if time.time() - entry["saved_at"] <= RETENTION_SECONDS]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def remember_video_message(message, recipient):
    """Index authorized uploads before group activation; download only when requested."""
    attachments = [{"id": a.get("id"), "contentType": a.get("contentType")} for a in _video_attachments(message)]
    timestamp = message.get("timestamp")
    authors = [a for a in message.get("sender_aliases") or [message.get("sender")] if isinstance(a, str) and a]
    if not attachments or not timestamp or not authors:
        return
    directory = _directory(recipient)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    entries = [e for e in _video_index(recipient)
               if not (e["timestamp"] == str(timestamp) and set(e["authors"]) & set(authors))]
    entries.append({"timestamp": str(timestamp), "authors": authors, "attachments": attachments,
                    "saved_at": time.time()})
    temp = directory / "video-messages.tmp"
    temp.write_text(json.dumps(entries[-KEEP_MESSAGES:]))
    temp.replace(directory / "video-messages.json")


def select_message_videos(message, recipient=None):
    if message.get("attachments"):
        return _video_attachments(message)
    quote = message.get("quote") or {}
    authors = {quote.get(k) for k in ("author", "authorNumber", "authorUuid") if quote.get(k)}
    if recipient:
        for entry in reversed(_video_index(recipient)):
            if entry["timestamp"] == str(quote.get("id")) and authors.intersection(entry["authors"]):
                return entry["attachments"]
    if _video_attachments(quote):
        raise VideoError("The original video is unavailable. Please attach it again so I can analyze the clip.")
    return []


def fetch_message_videos(message, api_url, recipient=None):
    videos = select_message_videos(message, recipient)
    if not videos:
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
