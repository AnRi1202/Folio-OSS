import os
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import ai

class IsolatedCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'HOME': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for relative in ('.local/bin/claude', '.local/bin/agent', '.config/cursor/auth.json'):
            f = Path(tmp.name, relative)
            f.parent.mkdir(exist_ok=True, parents=True)
            f.touch()


class ClaudeCLITest(IsolatedCLI):
    def test_isolated_invocation_and_no_api_key(self):
        calls = []
        def run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, 'answer\n', '')
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'secret', 'CLAUDECODE': '1'}), patch('ai.subprocess.run', side_effect=run):
            self.assertEqual(ai.claude_complete([{'role': 'user', 'content': 'question'}]), 'answer')
        cmd, opts = calls[0]
        self.assertEqual(cmd[cmd.index('--tools') + 1], '')
        self.assertIn('--strict-mcp-config', cmd)
        self.assertIn('--safe-mode', cmd)
        self.assertNotIn('ANTHROPIC_API_KEY', opts['env'])
        self.assertNotIn('CLAUDECODE', opts['env'])
        self.assertEqual(opts['env']['CLAUDE_CONFIG_DIR'], opts['cwd'])
        self.assertIn('question', opts['input'])

    def test_failure_does_not_expose_stderr(self):
        with patch('ai.subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'secret')):
            with self.assertRaises(ValueError) as error:
                ai.claude_complete([{'role': 'user', 'content': 'question'}])
        self.assertNotIn('secret', str(error.exception))

class CursorCLITest(IsolatedCLI):
    def test_cursor_uses_separate_home_and_denies_tools(self):
        import json
        from pathlib import Path
        def run(cmd, **kwargs):
            self.assertIn('--mode', cmd)
            self.assertEqual(cmd[cmd.index('--mode') + 1], 'ask')
            self.assertNotIn('CURSOR_API_KEY', kwargs['env'])
            self.assertNotIn('CURSOR_API_ENDPOINT', kwargs['env'])
            self.assertEqual(kwargs['input'], '[user]\nquestion')
            config = json.loads(Path(kwargs['env']['CURSOR_CONFIG_DIR'], 'cli-config.json').read_text())
            self.assertIn('Mcp(*:*)', config['permissions']['deny'])
            self.assertIn('Read(/**)', config['permissions']['deny'])
            self.assertTrue(Path(kwargs['env']['XDG_CONFIG_HOME'], 'cursor', 'auth.json').is_file())
            return subprocess.CompletedProcess(cmd, 0, 'answer\n', '')
        with patch.dict(os.environ, {'CURSOR_API_KEY': 'secret', 'CURSOR_API_ENDPOINT': 'https://invalid.example'}), patch('ai.subprocess.run', side_effect=run):
            self.assertEqual(ai.cursor_complete([{'role': 'user', 'content': 'question'}]), 'answer')


class StreamingTest(unittest.TestCase):
    def run_events(self, provider, events):
        import json, sys
        script = 'import sys,time; sys.stdin.read(); ' + '; '.join('print(' + repr(json.dumps(e)) + ',flush=True)' for e in events)
        return list(ai._stream_cli(provider, [sys.executable, '-c', script], 'hello', dict(os.environ), None))

    def test_claude_partial_and_result_are_not_duplicated(self):
        event = lambda text: {'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': text}}}
        self.assertEqual(self.run_events('claude', [event('a'), event('b'), {'type':'result','result':'ab'}]), [('text','a'),('text','b')])

    def test_cursor_ignores_buffered_copy(self):
        msg = lambda text, **kw: {'type':'assistant','message':{'content':[{'type':'text','text':text}]}, **kw}
        self.assertEqual(self.run_events('cursor', [msg('a', timestamp_ms=1), msg('b', timestamp_ms=2), msg('ab'), {'type':'result','subtype':'success','result':'ab'}]), [('text','a'),('text','b')])

    def test_codex_completed_item(self):
        self.assertEqual(self.run_events('codex', [{'type':'item.completed','item':{'type':'agent_message','text':'answer'}}]), [('text','answer')])

    def test_failed_process_surfaces_error(self):
        import sys
        with self.assertRaises(ValueError):
            list(ai._stream_cli('claude', [sys.executable, '-c', 'import sys; sys.exit(1)'], '', dict(os.environ), None))


PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 16


def data_url(raw=PNG, kind='image/png'):
    import base64
    return f'data:{kind};base64,' + base64.b64encode(raw).decode()


class ImageTest(unittest.TestCase):
    def test_only_png_and_jpeg_within_limits(self):
        self.assertEqual(ai.chat_images([data_url()])[0]['type'], 'image/png')
        self.assertEqual(ai.chat_images([data_url(b'\xff\xd8\xff\xe0', 'image/jpeg')])[0]['type'], 'image/jpeg')
        for bad in ([data_url(b'GIF89a', 'image/gif')], [data_url(b'<svg/>', 'image/png')], ['data:image/png;base64,***'],
                    [data_url()] * 5, [data_url(PNG + b'\0' * ai.IMAGE_BYTES)], 'not a list'):
            with self.assertRaises(ValueError): ai.chat_images(bad)

    def test_newest_images_kept_older_named_in_text(self):
        img = {'type': 'image/png', 'data': 'x'}
        history = [{'role': 'user', 'content': 'old', 'images': [img] * 3}, {'role': 'assistant', 'content': 'a'},
                   {'role': 'user', 'content': 'mid', 'images': [img] * 2}, {'role': 'user', 'content': 'new', 'images': [img] * 4}]
        ai.limit_images(history)
        self.assertNotIn('images', history[0]); self.assertIn('画像 3 枚', history[0]['content'])
        self.assertEqual(len(history[2]['images']), 2); self.assertEqual(len(history[3]['images']), 4)

    def test_openai_format_has_image_parts(self):
        [m] = ai._openai_messages([{'role': 'user', 'content': 'q', 'images': [{'type': 'image/png', 'data': 'QUJD'}]}])
        self.assertEqual(m['content'][0], {'type': 'text', 'text': 'q'})
        self.assertEqual(m['content'][1]['image_url']['url'], 'data:image/png;base64,QUJD')
        self.assertEqual(ai._openai_messages([{'role': 'user', 'content': 'q'}]), [{'role': 'user', 'content': 'q'}])

    def captured(self, fn, messages):
        """Run a CLI stream with _stream_cli replaced; returns (cmd, prompt, image files read while it ran)."""
        import sys, tempfile
        from pathlib import Path
        seen = {}
        def fake(provider, cmd, prompt, env, cwd):
            seen.update(cmd=cmd, prompt=prompt, files=[Path(cmd[i + 1]).read_bytes() for i, a in enumerate(cmd) if a == '-i'])
            yield ('text', 'ok')
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, '.codex')); open(os.path.join(home, '.codex', 'auth.json'), 'w').close()
            with patch.dict(os.environ, {'HOME': home}), patch('ai.shutil.which', return_value=sys.executable), patch('ai._stream_cli', fake):
                self.assertEqual(list(fn(messages)), [('text', 'ok')])
        return seen

    def test_codex_attaches_files_before_flags(self):
        import base64
        seen = self.captured(ai._codex_stream, [{'role': 'user', 'content': 'q', 'images': ai.chat_images([data_url()])}])
        self.assertEqual(seen['files'], [PNG])
        self.assertEqual(seen['cmd'][2], '-i'); self.assertEqual(seen['cmd'][-1], '-')
        self.assertIn('[画像1]', seen['prompt'])

    def test_claude_sends_image_blocks_as_stream_json(self):
        import json
        seen = self.captured(ai._claude_stream, [{'role': 'user', 'content': 'q', 'images': ai.chat_images([data_url()])}])
        self.assertEqual(seen['cmd'][seen['cmd'].index('--input-format') + 1], 'stream-json')
        content = json.loads(seen['prompt'])['message']['content']
        self.assertEqual(content[0]['type'], 'image'); self.assertEqual(content[0]['source']['media_type'], 'image/png')
        self.assertIn('[画像1]', content[1]['text'])
        self.assertNotIn('--input-format', self.captured(ai._claude_stream, [{'role': 'user', 'content': 'q'}])['cmd'])

    def test_cursor_refuses_images(self):
        with self.assertRaises(ValueError):
            ai.provider_stream('cursor', [{'role': 'user', 'content': 'q', 'images': [{'type': 'image/png', 'data': 'x'}]}])

    def test_conversation_keeps_only_the_image_count(self):
        import json, tempfile, library
        with tempfile.TemporaryDirectory() as root:
            lib = library.Library(root)
            cid = lib.save_conversation([{'role': 'user', 'content': 'q', 'image_count': 2, 'images': [data_url()]},
                                         {'role': 'user', 'content': 'r', 'image_count': 'x'}])
            saved = lib.conversation(cid)['messages']
            saved = json.loads(saved) if isinstance(saved, str) else saved
            self.assertEqual(saved[0].get('image_count'), 2); self.assertNotIn('images', saved[0]); self.assertNotIn('image_count', saved[1])
