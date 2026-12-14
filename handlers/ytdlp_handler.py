import os

from handlers.base_handler import BaseHandler
from utils.ytdlp_utils import (
    _is_live_stream,
    _is_unavailable_stream,
    download_video,
    probe_video,
    trace,
    trace_stage,
)


STREAM_CLIP_SECONDS = 60
DEFAULT_SIGNAL_ATTACHMENT_MB = 60


def _signal_attachment_max_filesize_mb():
    raw_limit = os.environ.get("YTDLP_SIGNAL_ATTACHMENT_MB")
    if raw_limit is None:
        return DEFAULT_SIGNAL_ATTACHMENT_MB

    try:
        limit = int(raw_limit)
    except ValueError:
        return DEFAULT_SIGNAL_ATTACHMENT_MB

    return limit if limit > 0 else DEFAULT_SIGNAL_ATTACHMENT_MB


class YtDlpHandler(BaseHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._probe_url = None
        self._probe_info = None

    def _probe_download_info(self, url):
        if self._probe_url == url and self._probe_info is not None:
            return self._probe_info

        info = probe_video(url)
        self._probe_url = url
        self._probe_info = info
        return info

    def can_handle(self) -> bool:
        url = self.extract_url(self.input_str)
        if not url:
            return False

        try:
            self._probe_download_info(url)
            return True
        except Exception:
            trace(url, "Probe rejected, can_handle=False")
            self._probe_url = None
            self._probe_info = None
            return False

    def process_message(self, msg, attachments):
        url = self.extract_url(self.input_str)
        info = self._probe_download_info(url)

        if _is_unavailable_stream(info):
            trace(url, "Stream unavailable, skipping download")
            return {
                "message": "This looks like a stream, but it is not currently available to download.",
                "attachments": [],
            }

        is_stream = _is_live_stream(info)
        if is_stream:
            trace(url, f"Clipping live stream to {STREAM_CLIP_SECONDS}s")
        video_content = download_video(
            url,
            max_filesize_mb=_signal_attachment_max_filesize_mb(),
            info=None if is_stream else info,
            stream_clip_seconds=STREAM_CLIP_SECONDS if is_stream else None,
        )
        if video_content:
            with trace_stage(url, "Attachment encoding"):
                encoded = BaseHandler.file_to_base64(video_content)
            trace(url, f"Attachment ready, base64 size={len(encoded) / 1024**2:.2f} MiB")
            if is_stream:
                message = "Downloaded up to 1 minute from this stream using yt_dlp."
            else:
                message = "Downloaded video content using yt_dlp."
            return {
                "message": message,
                "attachments": [encoded],
            }
        return []

    @staticmethod
    def get_name() -> str:
        return "yt_dlp Handler"
