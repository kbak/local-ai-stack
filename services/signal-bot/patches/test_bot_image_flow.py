"""Run the patched upstream receive loop with a fake transport and no model calls."""
import ast
from collections import deque
import logging
import os
from pathlib import Path
import queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
from document_tools import document_context
import image_tools as it
from video_tools import fetch_message_videos, remember_video_message, VideoError


class BotFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(os.environ.get('SIGNAL_BOT_TEST_SOURCE', '/app/bot.py'))
        if not source.is_file():
            raise unittest.SkipTest('Run against the built bot or set SIGNAL_BOT_TEST_SOURCE to the patched upstream bot.')
        tree = ast.parse(source.read_text())
        cls.functions = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef)
                               and node.name in ('extract_messages', 'main', '_fetch_image_b64', 'handle_direct_skill')],
                               type_ignores=[])

    def namespace(self, transport):
        import re
        namespace = {
            'config': SimpleNamespace(signal=SimpleNamespace(number='+10000000000', api_url='http://signal.test',
                       allowed_numbers=[], group_prefix='bot'), llm=SimpleNamespace(model_id='test', base_url='http://model.test'),
                       tts=SimpleNamespace(enabled=False)),
            'SignalClient': Mock(return_value=transport), 'logger': logging.getLogger('bot-flow-test'),
            'create_agent': Mock(), 'get_agent': Mock(), 'get_registry': Mock(return_value=SimpleNamespace(skills=[], tools=[])),
            'threading': SimpleNamespace(Thread=Mock()), '_worker': Mock(), 'start_scheduler': Mock(),
            'time': SimpleNamespace(sleep=Mock()),
            'POLL_INTERVAL': 1, '_GROUP_HISTORY_MAX': 30, 'deque': deque, 're': re, 'httpx': httpx,
            '_group_history': {}, '_group_history_count': {}, '_group_last_seen': {}, '_work_queue': queue.Queue(),
            'AUDIO_CONTENT_TYPES': {'audio/ogg'}, 'PDF_CONTENT_TYPES': {'application/pdf'},
            'MAX_IMAGE_BYTES': 20 * 1024 * 1024, '_IMAGE_FORMAT': {'image/jpeg': 'jpeg'},
            'remember_image_message': it.remember_image_message, 'select_message_images': it.select_message_images,
            'fetch_message_images': it.fetch_message_images, 'reply_context': it.reply_context,
            'remember_video_message': remember_video_message,
            'fetch_message_videos': fetch_message_videos, 'VideoError': VideoError,
            'document_context': document_context,
            'handle_slash_command': Mock(return_value=False),
        }
        exec(compile(self.functions, '<patched-bot>', 'exec'), namespace)
        return namespace

    def test_html_document_reaches_agent_with_caption_or_without_one(self):
        import asyncio
        from unittest.mock import AsyncMock
        for caption in ('this one?', ''):
            for mime in ('text/html', 'application/octet-stream'):
                with self.subTest(caption=caption, mime=mime):
                    transport = Mock()
                    transport.is_healthy.return_value = True
                    transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
                        'dataMessage': {'message': caption, 'attachments': [
                            {'id': 'setup', 'filename': 'dallarair01kacper.htm', 'contentType': mime}]}}}], KeyboardInterrupt]
                    namespace = self.namespace(transport)
                    namespace['handle_direct_skill'] = Mock(return_value=False)
                    response = httpx.Response(200, content=b'<h1>Dallara setup</h1><p>Fuel: 12 L</p>',
                                             request=httpx.Request('GET', 'http://signal.test'))
                    agent = AsyncMock()
                    with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)), \
                            patch.object(httpx, 'stream') as stream:
                        stream.return_value.__enter__.return_value = response
                        namespace['main']()
                        item = namespace['_work_queue'].get_nowait()
                        asyncio.run(it.invoke_with_images(agent, item[3], item[4], transport, item[2]))
                    prompt = agent.invoke_async.call_args.args[0]
                    self.assertIn(caption or 'The user sent files.', prompt)
                    self.assertIn('dallarair01kacper.htm', prompt)
                    self.assertIn('Fuel: 12 L', prompt)
                    self.assertIn('<signal_attachments>', prompt)
                    self.assertTrue(namespace['_work_queue'].empty())

    def test_unreadable_document_still_reaches_agent(self):
        for mime, status in (('application/octet-stream', 200), ('text/plain', 404)):
            transport = Mock()
            transport.is_healthy.return_value = True
            transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
                'dataMessage': {'attachments': [{'id': 'file', 'filename': 'setup.sto', 'contentType': mime}]}}}], KeyboardInterrupt]
            namespace = self.namespace(transport)
            response = httpx.Response(status, request=httpx.Request('GET', 'http://signal.test'))
            with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)), \
                    patch.object(httpx, 'stream') as stream:
                stream.return_value.__enter__.return_value = response
                namespace['main']()
            item = namespace['_work_queue'].get_nowait()
            self.assertIn('setup.sto', item[3])
            self.assertIn('not supported' if status == 200 else 'could not be downloaded', item[3])

    def test_document_downloads_obey_sender_and_group_activation(self):
        for authorized, group, caption, mentions, expected in (
                (False, None, 'read this', [], False),
                (True, 'group-a', '', [], False),
                (True, 'group-a', 'bot read this', [], True),
                (True, 'group-a', '\ufffc read this', [{'number': '+10000000000'}], True)):
            with self.subTest(authorized=authorized, group=group, caption=caption):
                transport = Mock()
                transport.is_healthy.return_value = True
                transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
                    'dataMessage': {'message': caption, 'mentions': mentions, 'groupInfo': {'groupId': group},
                        'attachments': [{'id': 'setup', 'filename': 'setup.htm', 'contentType': 'text/html'}]}}}], KeyboardInterrupt]
                namespace = self.namespace(transport)
                namespace['config'].signal.allowed_numbers = ['sender-a' if authorized else 'someone-else']
                response = httpx.Response(200, content=b'<p>Fuel: 12 L</p>',
                                         request=httpx.Request('GET', 'http://signal.test'))
                with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)), \
                        patch.object(httpx, 'stream') as stream:
                    stream.return_value.__enter__.return_value = response
                    namespace['main']()
                self.assertEqual(stream.called, expected)
                self.assertEqual(not namespace['_work_queue'].empty(), expected)

    def test_ignored_group_upload_is_resolved_by_a_later_prefix_reply(self):
        transport = Mock()
        transport.is_healthy.return_value = True
        def envelope(message, timestamp, **data):
            return {'envelope': {'source': 'sender-a', 'sourceNumber': '+10000000001', 'sourceUuid': 'uuid-a',
                    'timestamp': timestamp, 'dataMessage': {'message': message, 'groupInfo': {'groupId': 'group-a'}, **data}}}
        transport.receive.side_effect = [[
            envelope('original caption', 100, attachments=[{'id': 'original', 'contentType': 'image/jpeg'}]),
            envelope('bot what is this?', 200, quote={'id': 100, 'authorUuid': 'uuid-a', 'text': 'original caption'}),
        ], KeyboardInterrupt]
        namespace = self.namespace(transport)
        namespace['handle_direct_skill'] = Mock(return_value=False)
        namespace['_fetch_image_b64'] = Mock(return_value={'image': {'format': 'jpeg', 'source': {'bytes': b'image'}}})
        with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)):
            namespace['main']()
        self.assertEqual(namespace['_work_queue'].qsize(), 1)
        item = namespace['_work_queue'].get_nowait()
        namespace['_fetch_image_b64'].assert_called_once_with('http://signal.test', 'original', 'image/jpeg')
        self.assertTrue(item[4].selection.is_reply)
        self.assertIn('[replying to: original caption]', item[3])
        self.assertIn('what is this?', item[3])

    def test_video_upload_queues_with_default_prompt_and_mixed_images(self):
        for caption in ('', 'What changed?'):
            transport = Mock()
            transport.is_healthy.return_value = True
            transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
                'dataMessage': {'message': caption, 'attachments': [
                    {'id': 'clip', 'contentType': 'video/mp4'},
                    *([{'id': 'photo', 'contentType': 'image/jpeg'}] if caption else [])]}}}], KeyboardInterrupt]
            namespace = self.namespace(transport)
            namespace['handle_direct_skill'] = Mock(return_value=False)
            video = {'video': {'format': 'mp4', 'source': {'bytes': b'clip'}}}
            namespace['fetch_message_videos'] = Mock(return_value=[video])
            namespace['_fetch_image_b64'] = Mock(return_value={'image': {'source': {'bytes': b'photo'}}})
            with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)):
                namespace['main']()
            item = namespace['_work_queue'].get_nowait()
            self.assertIn(caption or 'What happens in this video?', item[3])
            self.assertIn('audio has not been transcribed', item[3])
            self.assertEqual(item[4][-1], video)
            self.assertEqual(len(item[4]), 2 if caption else 1)
            if caption:
                self.assertIn('image', item[4][0])

    def test_failed_video_is_not_silently_queued_as_text(self):
        transport = Mock()
        transport.is_healthy.return_value = True
        transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
            'dataMessage': {'message': 'Describe', 'attachments': [{'id': 'clip', 'contentType': 'video/mp4'}]}}}], KeyboardInterrupt]
        namespace = self.namespace(transport)
        namespace['fetch_message_videos'] = Mock(side_effect=VideoError('Please send a shorter video.'))
        with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)):
            namespace['main']()
        self.assertTrue(namespace['_work_queue'].empty())
        transport.send.assert_called_with('sender-a', 'Please send a shorter video.')

    def test_group_uploads_activate_with_prefix_or_mention(self):
        for kind in ('image/jpeg', 'video/mp4'):
            for text, mentions in (('bot describe this', []), ('\ufffc describe this', [{'number': '+10000000000'}])):
                with self.subTest(kind=kind, text=text):
                    transport = Mock()
                    transport.is_healthy.return_value = True
                    transport.receive.side_effect = [[{'envelope': {'source': 'sender-a', 'timestamp': 1,
                        'dataMessage': {'message': text, 'mentions': mentions, 'groupInfo': {'groupId': 'group-a'},
                                        'attachments': [{'id': 'upload', 'contentType': kind}]}}}], KeyboardInterrupt]
                    namespace = self.namespace(transport)
                    namespace['handle_direct_skill'] = Mock(return_value=False)
                    namespace['_fetch_image_b64'] = Mock(return_value={'image': {'source': {'bytes': b'photo'}}})
                    video = {'video': {'format': 'mp4', 'source': {'bytes': b'clip'}}}
                    namespace['fetch_message_videos'] = Mock(return_value=[video] if kind.startswith('video') else [])
                    with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)):
                        namespace['main']()
                    item = namespace['_work_queue'].get_nowait()
                    self.assertEqual(item[2], 'group-a')
                    self.assertIn('describe this', item[3])
                    self.assertIn('video' if kind.startswith('video') else 'image', item[4][0])
                    self.assertTrue(namespace['_work_queue'].empty())

    def test_group_reply_downloads_original_video_only_after_activation(self):
        import video_tools as vt
        for activation, mentions in (('bot describe this', []), ('\ufffc describe this', [{'number': '+10000000000'}])):
            transport = Mock()
            transport.is_healthy.return_value = True
            def envelope(text, timestamp, **data):
                return {'envelope': {'source': 'sender-a', 'sourceUuid': 'uuid-a', 'timestamp': timestamp,
                    'dataMessage': {'message': text, 'groupInfo': {'groupId': 'group-a'}, **data}}}
            transport.receive.side_effect = [[
                envelope('', 100, attachments=[{'id': 'original', 'contentType': 'video/mp4'}]),
                envelope(activation, 200, mentions=mentions, quote={'id': 100, 'authorUuid': 'uuid-a',
                    'attachments': [{'contentType': 'video/mp4', 'thumbnail': {'id': 'thumb', 'contentType': 'image/jpeg'}}]}),
            ], KeyboardInterrupt]
            namespace = self.namespace(transport)
            namespace['handle_direct_skill'] = Mock(return_value=False)
            namespace['_fetch_image_b64'] = Mock()
            response = httpx.Response(200, content=b'clip', request=httpx.Request('GET', 'http://signal.test'))
            with tempfile.TemporaryDirectory() as folder, patch.object(it, 'ROOT', Path(folder)), \
                    patch.object(vt.httpx, 'stream') as stream, patch.object(vt.subprocess, 'run') as probe:
                stream.return_value.__enter__.return_value = response
                probe.return_value.stdout = b'{"format":{"duration":"1"},"streams":[{"width":64,"height":64}]}'
                namespace['main']()
            stream.assert_called_once()
            self.assertEqual(stream.call_args.args[1], 'http://signal.test/v1/attachments/original')
            namespace['_fetch_image_b64'].assert_not_called()
            item = namespace['_work_queue'].get_nowait()
            self.assertEqual(item[2], 'group-a')
            self.assertEqual(item[4][0]['video']['source']['bytes'], b'clip')
            self.assertTrue(namespace['_work_queue'].empty())

    def test_fetch_accepts_twenty_mib_and_rejects_larger_image(self):
        namespace = self.namespace(Mock())
        for size, accepted in ((20 * 1024 * 1024, True), (20 * 1024 * 1024 + 1, False)):
            response = httpx.Response(200, content=b'x' * size, request=httpx.Request('GET', 'http://signal.test/image'))
            with patch.object(httpx, 'get', return_value=response):
                result = namespace['_fetch_image_b64']('http://signal.test', 'image', 'image/jpeg')
            self.assertEqual(result is not None, accepted)

    def test_direct_queue_keeps_missing_quote_selection(self):
        namespace = self.namespace(Mock())
        registry = SimpleNamespace(commands={'/identify': SimpleNamespace(arg_name='source', usage='identify')})
        namespace['get_registry'] = Mock(return_value=registry)
        images = it.ImageBlocks(it.ImageSelection([], is_reply=True))
        self.assertTrue(namespace['handle_direct_skill']('/identify', 'latest', Mock(), 'group-a', images))
        self.assertIs(namespace['_work_queue'].get_nowait()[6], images)


if __name__ == '__main__':
    unittest.main()
