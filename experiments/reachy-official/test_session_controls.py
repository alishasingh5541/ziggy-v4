"""Test the local sleep page and model handoffs without a robot or model weights."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import session_controls as session


class ControlsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.multiple(session, VLM=self.root, LOCAL=self.root))
        specs = {}
        for name in ('gemma12', 'balanced', 'cosmos', 'deep'):
            specs[name] = dict(repo='org/'+name, revision='v1', local_path=name)
            directory = self.root / name
            directory.mkdir()
            (directory/'config.json').touch()
            if name != 'deep':
                (directory/'model.safetensors').touch()
        (self.root/'deep/model-00001-of-00002.safetensors').touch()
        (self.root/'models.json').write_text(json.dumps(specs))

    def test_incomplete_weights_and_wrong_role_are_not_options(self):
        choices = session.choices()
        self.assertNotIn('deep', choices['vision'])
        self.assertNotIn('cosmos', choices['conversation'])
        for bad in (None, {}, dict(vision='deep', conversation='balanced'),
                    dict(vision='gemma12', conversation='cosmos')):
            with self.assertRaises(ValueError):
                session.validate(bad)

    def test_missing_weights_restore_default_and_request_is_single_use(self):
        models = dict(vision='cosmos', conversation='balanced')
        session.notify('apply_models', models, True, False)
        self.assertIsNone(session.collect(os.getpid()+1))
        item = session.collect(os.getpid())
        self.assertTrue(item['muted'])
        self.assertFalse(item['paused'])
        self.assertIsNone(session.collect(os.getpid()))
        session.save('model-choice.json', item['models'])
        self.assertEqual(session.saved(), models)
        (self.root/'balanced/model.safetensors').unlink()
        self.assertEqual(session.saved(), session.DEFAULT)

    def test_standby_only_wakes_on_local_explicit_post(self):
        stop, ready = threading.Event(), threading.Event()
        bound = []
        server = session.ThreadingHTTPServer
        def bind(address, handler):
            instance = server(address, handler)
            bound.append(instance.server_port)
            return instance
        with patch.object(session, 'ThreadingHTTPServer', bind):
            worker = threading.Thread(target=session.standby, args=(stop, True, 0, ready), daemon=True)
            worker.start()
            try:
                self.assertTrue(ready.wait(60))
                port = bound[0]
                def request(method, path, origin=''):
                    connection = HTTPConnection('127.0.0.1', port, timeout=10)
                    try:
                        connection.request(method, path, headers={'Content-Type':'application/json', 'Origin':origin})
                        response = connection.getresponse()
                        return response.status, response.read()
                    finally:
                        connection.close()
                self.assertIn(b'Wake Reachy', request('GET','/record-room')[1])
                self.assertEqual(request('GET','/wake')[0], 404)
                self.assertEqual(request('POST','/wake','https://example.org')[0], 403)
                self.assertEqual(request('POST','/wake',f'http://127.0.0.1:{port}')[0], 204)
                worker.join(10)
                self.assertFalse(worker.is_alive())
            finally:
                stop.set()
                worker.join(10)


class FallbackOrder(unittest.TestCase):
    def test_models_fall_back_first_and_the_recognizer_is_kept(self):
        chosen=dict(vision='cosmos',conversation='balanced',recognizer='whisper_hi')
        self.assertEqual(session.fallback(chosen,set()),
                         ('models',dict(vision='gemma12',conversation='gemma12',recognizer='whisper_hi')))
        self.assertEqual(chosen['vision'],'cosmos')  # the caller's selection is not changed in place

    def test_recognizer_is_given_up_last_and_only_once(self):
        chosen=dict(session.DEFAULT,recognizer='whisper')
        self.assertEqual(session.fallback(chosen,set()),('recognizer',dict(session.DEFAULT,recognizer='parakeet')))
        self.assertEqual(session.fallback(dict(vision='cosmos',conversation='gemma12',recognizer='whisper'),{'models'}),
                         ('recognizer',dict(vision='cosmos',conversation='gemma12',recognizer='parakeet')))
        self.assertIsNone(session.fallback(chosen,{'recognizer'}))

    def test_nothing_is_left_for_the_default_selection(self):
        self.assertIsNone(session.fallback(session.DEFAULT,set()))
        self.assertIsNone(session.fallback(dict(session.DEFAULT,recognizer='parakeet'),set()))
        self.assertIsNone(session.fallback(dict(vision='cosmos',conversation='gemma12'),{'models'}))


if __name__ == '__main__':
    unittest.main()
