"""Video download bounds and compatibility with the pinned chat adapter."""
import asyncio
import base64
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import image_tools as it
import video_tools as vt


def message(content_type='video/mp4', attachment_id='clip'):
    return {'attachments': [{'id': attachment_id, 'contentType': content_type}]}


class VideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'clip.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=red:s=64x64:d=1', '-c:v', 'libx264', str(path)], check=True)
            cls.clip = path.read_bytes()

    def fetch(self, payload=None, data=None, status=200):
        response = httpx.Response(status, content=self.clip if data is None else data,
                                  request=httpx.Request('GET', 'http://signal.test/v1/attachments/clip'))
        with patch.object(vt.httpx, 'stream') as stream:
            stream.return_value.__enter__.return_value = response
            return vt.fetch_message_videos(payload or message(), 'http://signal.test')

    def test_actual_clip_serializes_to_vllm(self):
        from strands.models.openai import OpenAIModel
        blocks = self.fetch()
        wire = OpenAIModel.format_request_messages([{'role': 'user', 'content': [{'text': 'describe'}, *blocks]}])
        video = wire[0]['content'][1]
        self.assertEqual(video['type'], 'video_url')
        prefix, encoded = video['video_url']['url'].split(',', 1)
        self.assertEqual(prefix, 'data:video/mp4;base64')
        self.assertEqual(base64.b64decode(encoded), self.clip)

    def test_limits_and_invalid_media(self):
        with patch.object(vt, 'MAX_VIDEO_BYTES', len(self.clip)):
            self.assertEqual(len(self.fetch()), 1)
        with patch.object(vt, 'MAX_VIDEO_BYTES', len(self.clip) - 1):
            with self.assertRaisesRegex(vt.VideoError, '50 MiB'):
                self.fetch()
        with patch.object(vt, 'MAX_VIDEO_SECONDS', 0.5):
            with self.assertRaisesRegex(vt.VideoError, 'two minutes'):
                self.fetch()
        for data, status in ((b'not a video', 200), (b'', 404)):
            with self.assertRaises(vt.VideoError):
                self.fetch(data=data, status=status)

    def test_reject_before_download(self):
        for payload in (message('video/avi'), message(attachment_id='../secret'),
                        {'attachments': message()['attachments'] * 2},
                        {'quote': {'attachments': [{'contentType': 'video/mp4'}]}}):
            with patch.object(vt.httpx, 'stream') as stream:
                with self.assertRaises(vt.VideoError):
                    vt.fetch_message_videos(payload, 'http://signal.test')
                stream.assert_not_called()
        self.assertEqual(vt.fetch_message_videos(message('image/jpeg'), 'http://signal.test'), [])

    def test_video_is_forwarded_without_becoming_an_image_reference(self):
        blocks = self.fetch()
        agent = AsyncMock()
        with tempfile.TemporaryDirectory() as directory, patch.object(it, 'ROOT', Path(directory)), patch.object(it, 'current_time_context', return_value='[Current date and time: now]'):
            asyncio.run(it.invoke_with_images(agent, 'describe', blocks, None, 'chat'))
            content = agent.invoke_async.call_args.args[0]
            self.assertEqual(content, [{'text': 'describe\n[Current date and time: now]'}, *blocks])
            self.assertEqual(list(Path(directory).rglob('*.png')), [])

    def test_video_cannot_accidentally_select_an_old_image(self):
        blocks = self.fetch()
        async def invocation(content):
            with self.assertRaisesRegex(ValueError, 'No image is available'):
                it.read_conversation_image('latest')
        agent = AsyncMock()
        agent.invoke_async.side_effect = invocation
        with tempfile.TemporaryDirectory() as directory, patch.object(it, 'ROOT', Path(directory)):
            asyncio.run(it.invoke_with_images(agent, 'edit this', blocks, None, 'chat'))
            with self.assertRaisesRegex(ValueError, 'attach an image'):
                it.identify_direct(lambda **kw: None, 'latest', blocks, None, 'chat')

    def test_quoted_video_index_is_scoped_persistent_and_expires(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(it, 'ROOT', Path(directory)):
            original = {**message(), 'timestamp': 100, 'sender_aliases': ['sender-a', 'uuid-a']}
            vt.remember_video_message(original, 'group-a')
            quote = {'quote': {'id': 100, 'authorUuid': 'uuid-a'}}
            self.assertEqual(vt.select_message_videos(quote, 'group-a'), original['attachments'])
            self.assertEqual(vt.select_message_videos(quote, 'group-b'), [])
            self.assertEqual(vt.select_message_videos({'quote': {'id': 100, 'authorUuid': 'wrong'}}, 'group-a'), [])
            self.assertEqual(vt.select_message_videos({**message(attachment_id='new'), **quote}, 'group-a')[0]['id'], 'new')
            self.assertEqual(vt.select_message_videos({**message('image/jpeg'), **quote}, 'group-a'), [])
            with patch.object(vt.time, 'time', return_value=vt.time.time() + vt.RETENTION_SECONDS + 1):
                self.assertEqual(vt.select_message_videos(quote, 'group-a'), [])
            with patch.object(vt, 'KEEP_MESSAGES', 2):
                for timestamp in (200, 300):
                    vt.remember_video_message({**original, 'timestamp': timestamp}, 'group-a')
                self.assertEqual(vt.select_message_videos(quote, 'group-a'), [])


if __name__ == '__main__':
    unittest.main()
