import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from handlers.ytdlp_handler import YtDlpHandler
from utils.ytdlp_utils import download_video


class YtDlpTraceTest(unittest.TestCase):
    url = "https://user:secret@example.com/private-path?token=secret#fragment"

    @patch("utils.ytdlp_utils.yt_dlp.YoutubeDL")
    def test_rejected_probe_logs_safe_reason(self, factory):
        factory.return_value.extract_info.side_effect = RuntimeError(
            f"Login required for {self.url} Cookie: session=secret"
        )
        with redirect_stdout(io.StringIO()) as output:
            self.assertFalse(YtDlpHandler(self.url).can_handle())
        log = output.getvalue()
        self.assertIn("[YTDLP]", log)
        self.assertIn("example.com", log)
        self.assertIn("RuntimeError (login required)", log)
        self.assertIn("can_handle=False", log)
        for private in ("secret", "private-path", "fragment", "user:", "Cookie"):
            self.assertNotIn(private, log)

    @patch("utils.ytdlp_utils.os.listdir", return_value=[])
    @patch("utils.ytdlp_utils.yt_dlp.YoutubeDL")
    def test_download_failure_still_raises(self, factory, _):
        factory.return_value.__enter__.return_value.extract_info.side_effect = RuntimeError(
            "HTTP Error 403: secret"
        )
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(ValueError):
            download_video(self.url, info={"formats": []})
        self.assertIn("Download failed after", output.getvalue())
        self.assertIn("HTTP 403", output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    @patch("handlers.ytdlp_handler.BaseHandler.file_to_base64", return_value="secret")
    @patch("handlers.ytdlp_handler.download_video", return_value="video.mp4")
    @patch("utils.ytdlp_utils.yt_dlp.YoutubeDL")
    def test_success_logs_one_probe_and_attachment_size(self, factory, download, encode):
        factory.return_value.extract_info.return_value = {
            "extractor_key": "Instagram", "formats": [{}]
        }
        handler = YtDlpHandler(self.url)
        with redirect_stdout(io.StringIO()) as output:
            self.assertTrue(handler.can_handle())
            handler.process_message(None, [])
        log = output.getvalue()
        self.assertEqual(log.count("Probe started"), 1)
        self.assertIn("Extractor=Instagram formats=1", log)
        self.assertIn("Attachment ready", log)
        self.assertNotIn("secret", log)
