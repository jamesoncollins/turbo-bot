import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit

import yt_dlp

from utils.misc_utils import convert_to_mp4


class FilenameCollectorPP(yt_dlp.postprocessor.common.PostProcessor):
    def __init__(self):
        super(FilenameCollectorPP, self).__init__(None)
        self.filenames = []

    def run(self, information):
        self.filenames.append(information["filepath"])
        return [], information


def trace(url, message):
    # Paths, credentials, query strings and fragments can all contain secrets.
    try:
        host = urlsplit(url).hostname or "unknown"
    except ValueError:
        host = "invalid"
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    print(f"{timestamp} [YTDLP] {host!a} {message}", flush=True)


def _label(value):
    # Format IDs and codec labels come from the remote extractor.
    text = str(value)
    return text if re.fullmatch(r"[a-zA-Z0-9_.:+-]{1,80}", text) else "unknown"


def _failure_reason(exc):
    # Extractor exceptions can embed signed URLs, cookies and request headers.
    text = str(exc).lower()
    status = re.search(r"http (?:error )?([1-5][0-9]{2})", text)
    if status:
        return f"HTTP {status[1]}"
    for reason in ("login required", "sign in", "unsupported url", "private video",
                   "video unavailable", "timed out", "rate limit", "proxy error"):
        if reason in text:
            return reason
    return "no safe detail available"


@contextmanager
def trace_stage(url, stage):
    start = time.monotonic()
    trace(url, f"{stage} started")
    try:
        yield
    except Exception as exc:
        trace(url, f"{stage} failed after {time.monotonic() - start:.2f}s: "
                   f"{type(exc).__name__} ({_failure_reason(exc)})")
        raise
    trace(url, f"{stage} complete in {time.monotonic() - start:.2f}s")


def probe_video(url, opts=None):
    with trace_stage(url, "Probe"):
        ydl = yt_dlp.YoutubeDL(opts or _base_ydl_opts())
        info = ydl.extract_info(url, download=False)
        extractor = info.get("extractor_key") or info.get("extractor") or "unknown"
        trace(url, f"Extractor={_label(extractor)} formats={len(info.get('formats') or [])}")
        return info


def _file_size(path):
    try:
        return f"{os.path.getsize(path) / 1024**2:.2f} MiB"
    except OSError:
        return "size unknown"


def _format_filesize_bytes(fmt, duration=None):
    size = fmt.get("filesize")
    if size is None:
        size = fmt.get("filesize_approx")
    if size is None and duration and fmt.get("tbr"):
        size = float(fmt["tbr"]) * 1000 * float(duration) / 8
    return int(size or 0)


def _format_quality_score(fmt):
    tbr = float(fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr") or 0)
    width = int(fmt.get("width") or 0)
    height = int(fmt.get("height") or 0)
    return int(tbr * 1000) + width * height


def _format_has_video(fmt):
    vcodec = fmt.get("vcodec")
    if vcodec is not None:
        return vcodec != "none"

    video_ext = fmt.get("video_ext")
    if video_ext is not None:
        return video_ext != "none"

    return bool(fmt.get("width") or fmt.get("height"))


def _format_has_audio(fmt):
    acodec = fmt.get("acodec")
    if acodec is not None:
        return acodec != "none"

    audio_ext = fmt.get("audio_ext")
    if audio_ext is not None:
        return audio_ext != "none"

    return bool(fmt.get("asr") or fmt.get("audio_channels"))


def _is_h264_codec(codec):
    return (codec or "").lower().split(".", 1)[0] in {"avc1", "avc3", "h264"}


def _is_aac_codec(codec):
    return (codec or "").lower().split(".", 1)[0] in {"mp4a", "aac"}


def _is_iphone_compatible_format(fmt):
    if fmt.get("ext") != "mp4":
        return False

    vcodec = fmt.get("vcodec")
    acodec = fmt.get("acodec")
    has_video = _format_has_video(fmt)
    has_audio = _format_has_audio(fmt)

    if has_video and not _is_h264_codec(vcodec):
        return False
    if has_audio and not _is_aac_codec(acodec):
        return False
    return has_video or has_audio


def _pick_largest_format_id(formats, max_bytes, compatible_only=False, duration=None):
    best_format = None
    best_score = -1
    for fmt in formats:
        size = _format_filesize_bytes(fmt, duration)
        if size > max_bytes:
            continue
        if compatible_only and not _is_iphone_compatible_format(fmt):
            continue
        score = size or _format_quality_score(fmt)
        if not score:
            continue
        if score > best_score:
            best_format = fmt["format_id"]
            best_score = score
    return best_format


def _pick_best_format_pair(video_formats, audio_formats, max_bytes, compatible_only=False, duration=None):
    best_pair = None
    best_pair_score = -1
    for video_fmt in video_formats:
        if video_fmt.get("ext") != "mp4":
            continue
        if compatible_only and not _is_h264_codec(video_fmt.get("vcodec")):
            continue
        for audio_fmt in audio_formats:
            if audio_fmt.get("ext") != "m4a":
                continue
            if compatible_only and not _is_aac_codec(audio_fmt.get("acodec")):
                continue
            video_size = _format_filesize_bytes(video_fmt, duration)
            audio_size = _format_filesize_bytes(audio_fmt, duration)
            total_size = video_size + audio_size
            if total_size and total_size > max_bytes:
                continue
            score = total_size or (_format_quality_score(video_fmt) + _format_quality_score(audio_fmt))
            if not score:
                continue
            if score > best_pair_score:
                best_pair = f'{video_fmt["format_id"]}+{audio_fmt["format_id"]}'
                best_pair_score = score
    return best_pair


def _pick_best_download_format(formats, max_filesize_mb, duration=None):
    max_bytes = max_filesize_mb * 1024 * 1024

    muxed_formats = []
    video_formats = []
    audio_formats = []
    for fmt in formats:
        size = _format_filesize_bytes(fmt, duration)
        if not size and not _format_quality_score(fmt):
            continue
        has_video = _format_has_video(fmt)
        has_audio = _format_has_audio(fmt)
        if has_video and has_audio:
            muxed_formats.append(fmt)
        elif has_video:
            video_formats.append(fmt)
        elif has_audio:
            audio_formats.append(fmt)

    return (
        _pick_largest_format_id(muxed_formats, max_bytes, compatible_only=True, duration=duration)
        or _pick_best_format_pair(video_formats, audio_formats, max_bytes, compatible_only=True, duration=duration)
        or _pick_largest_format_id(muxed_formats, max_bytes, duration=duration)
        or _pick_best_format_pair(video_formats, audio_formats, max_bytes, duration=duration)
    )


def _live_status(info):
    return (info or {}).get("live_status")


def _is_live_stream(info):
    live_status = _live_status(info)
    return bool((info or {}).get("is_live")) or live_status == "is_live"


def _is_unavailable_stream(info):
    live_status = _live_status(info)
    return live_status in {"is_upcoming", "post_live"}


def _stream_tail_download_ranges(seconds):
    def download_ranges(info_dict, ydl):
        duration = info_dict.get("duration")
        if not duration:
            live_start = (
                info_dict.get("live_start_time")
                or info_dict.get("release_timestamp")
                or info_dict.get("timestamp")
            )
            if live_start:
                duration = max(time.time() - live_start, 0)

        if duration:
            end_time = max(float(duration), 0)
            start_time = max(end_time - seconds, 0)
        else:
            start_time = 0
            end_time = seconds

        yield {
            "start_time": start_time,
            "end_time": min(end_time, start_time + seconds),
            "title": f"Last {seconds} seconds of stream",
        }

    return download_ranges


def _base_ydl_opts():
    return {
        'quiet': True,
        'playlistend': 1,
        'js_runtimes': {'node': {}},
        'extractor_args': {'youtube': {'player_client': ['android', 'android_vr']}},
    }


def download_video(url, max_filesize_mb=90, suggested_filename="downloaded_video", info=None, stream_clip_seconds=None):
    """
    Downloads the best quality video below the specified file size limit.

    :param url: URL of the video to download
    :param max_filesize_mb: Maximum file size in megabytes
    :param suggested_filename: Suggested filename for the downloaded video (without extension)
    :return: Actual filename of the downloaded video
    """

    class FilesizeLimitError(Exception):
        pass

    ytdlp_max_filesize_bytes = int(1.25 * 1024 * 1024 * 1024)

    def progress_hook(d):
        if d['status'] == 'finished':
            trace(url, "Media transfer finished")

    def filesize_limiter(info_dict, *args, **kwargs):
        max_max_filesize_mb = 1500
        filesize = info_dict.get('filesize') or info_dict.get('filesize_approx') or 0
        filesize = int(filesize)
        if filesize > max_max_filesize_mb * 1024 * 1024:
            raise FilesizeLimitError("File size exceeds limit!")

    # try and delete the filename we're gonna use
    test = os.listdir("./")
    for item in test:
        if item.startswith(suggested_filename):
            os.remove(os.path.join("./", item))


    # Get available formats
    base_ydl_opts = _base_ydl_opts()
    if stream_clip_seconds:
        base_ydl_opts['live_from_start'] = True
    if info is None:
        info = probe_video(url, base_ydl_opts)

    formats = info.get("formats", [])
    selected_format = _pick_best_download_format(
        formats,
        max_filesize_mb,
        duration=info.get("duration"),
    )

    stream_range_opts = {}
    if stream_clip_seconds:
        stream_range_opts = {
            'download_ranges': _stream_tail_download_ranges(stream_clip_seconds),
            'force_keyframes_at_cuts': False,
            'live_from_start': True,
        }

    if selected_format:
        trace(url, f"Selected format={_label(selected_format)} limit={max_filesize_mb} MiB")
        for fmt in formats:
            if str(fmt.get("format_id")) in str(selected_format).split("+"):
                size = _format_filesize_bytes(fmt, info.get("duration"))
                estimate = f"{size / 1024**2:.2f} MiB" if size else "unknown"
                trace(url, f"Track height={_label(fmt.get('height'))} video={_label(fmt.get('vcodec'))} "
                           f"audio={_label(fmt.get('acodec'))} estimated size={estimate}")
        ydl_opts = {
            'format': selected_format,
            'progress_hooks': [progress_hook],
            'outtmpl': f'{suggested_filename}.%(ext)s',
            'postprocessors': [{
                'key': 'FFmpegVideoConvertor',
                'preferedformat': 'mp4',
            }],
            'match_filter': filesize_limiter,
            'max_filesize': ytdlp_max_filesize_bytes,
            'playlistend': 1,                    # helps with twitter/dsky posts that have video in the comments
            'js_runtimes': base_ydl_opts['js_runtimes'],
            'extractor_args': base_ydl_opts['extractor_args'],
            **stream_range_opts,
        }
    else:
        trace(url, f"Using fallback format, target={max_filesize_mb} MiB")
        ydl_opts = {
            'format': 'bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a][acodec^=mp4a]/best[ext=mp4][vcodec^=avc1][acodec^=mp4a]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
            'progress_hooks': [progress_hook],
            'outtmpl': f'{suggested_filename}.%(ext)s',
            'postprocessors': [{
                'key': 'FFmpegVideoConvertor',
                'preferedformat': 'mp4',
            }],
            'playlistend': 1,                    # helps with twitter/dsky posts that have video in the comments
            'js_runtimes': base_ydl_opts['js_runtimes'],
            'extractor_args': base_ydl_opts['extractor_args'],
            **stream_range_opts,
        }


    try:
        filename_collector = FilenameCollectorPP()
        with trace_stage(url, "Download"), yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.add_post_processor(filename_collector)
            meta = ydl.extract_info(url, download=True)

            actual_filename = None
            if filename_collector.filenames:
                actual_filename = filename_collector.filenames[-1]
            elif meta.get("requested_downloads"):
                actual_filename = meta["requested_downloads"][-1].get("filepath")
            elif meta.get("filepath"):
                actual_filename = meta["filepath"]

            if not actual_filename:
                try:
                    ext = meta['ext']
                    actual_filename = f"{suggested_filename}.{ext}"
                except Exception:
                    try:
                        ext = meta['entries'][0]['ext']
                        actual_filename = f"{suggested_filename}.{ext}"
                    except Exception:
                        raise ValueError("cant get filename")
    except FilesizeLimitError as e:
        raise ValueError(f"error: {e}")
    except Exception as e:
        raise ValueError(f"error: {e}")

    with trace_stage(url, "MP4 preparation"):
        temp_input = actual_filename + ".in"
        os.rename(actual_filename, temp_input)
        output_fname = convert_to_mp4(
            temp_input, actual_filename, max_size_mb=max_filesize_mb, max_resolution=(2000, 2000)
        )
        os.rename(output_fname, actual_filename)
        action = "No transcoding needed" if output_fname == temp_input else "Transcoded"
        trace(url, f"{action}, output={_file_size(actual_filename)}")

    return actual_filename
