"""The model says what was meant. Python decides what may happen. No model, robot or speaker."""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import intent_router
import session_controls as choices
import speaking
import speech_options as stt
import voice_commands as voice
from dashboard import Dashboard, control
from home_actions import HomeActions
from safety import Assessment, SafetyController
from spoken_messages import say
from wake_recovery import save_state

PEN = "Yeah I'm fine, just dropped my pen"


class Speech(SimpleNamespace):
    def model_copy(self, update):
        return Speech(**(vars(self) | update))


def model(answer):
    """A processor and a generator that always gives one answer."""
    return MagicMock(), MagicMock(return_value=[SimpleNamespace(text=answer)])


class Session(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.enterContext(patch.object(choices, 'LOCAL', self.folder))
        self.enterContext(patch.dict(os.environ, {'NATIVE_ZIGGY_RUN': 'isolated', 'ZIGGY_DATA_DIR': temp.name}))
        self.addCleanup(voice.heard_request.begin)
        self.safety = SafetyController(self.folder/'incidents.json')
        self.safety.enable(True)
        self.board = Dashboard()
        self.board.paused = False
        app = SimpleNamespace(safety=self.safety, safety_active=lambda: False)

        def request(action, body, **_):
            if action == 'monitor':
                self.board.paused = not body['enabled']
                return dict(ok=True, data={})
            try:
                return dict(ok=True, data=control(app, action, body))
            except (ValueError, KeyError):
                return dict(ok=False)
        self.board.request = request
        self.home = HomeActions(self.folder)
        self.home.control = lambda action, body, cancelled: self.board.voice_control(action, body, self.home.checking)

    def ask(self, deliver=True):
        """Open a check-in and play its question, as the observer does."""
        now = time.time()
        self.safety.assess(Assessment(verdict='possible', evidence='Down'), now-2, now-1)
        i = self.safety.snapshot()['incident']
        if deliver:
            self.safety.delivered(i['id'], i['announcement_id'])
        save_state('session-check', identity=i['id'], status=i['state'])
        self.home.checking = i['id']
        return i['id']

    def say(self, text, verdict, distress=None):
        """One final microphone turn, from the recognizer to the reply."""
        with patch.object(stt, 'interpret_reply', return_value=verdict) as self.judge, \
                patch.object(stt, 'interpret_help', return_value=distress):
            self.assertEqual(stt.filter_voice(Speech(text=text, tag='transcription')).text, text)
        return self.home.answer(text, lambda: False, spoken_request=voice.heard_request.take(text))

    def state(self):
        return self.safety.snapshot()['incident']['state']


class SafetyReplies(Session):
    def test_an_answer_in_the_persons_own_words_closes_the_check(self):
        self.ask()
        self.assertFalse(voice.reassurance(PEN))
        self.assertEqual(self.say(PEN, 'okay'), say('glad'))
        self.assertEqual(self.state(), 'resolved')
        # The follow-up question still comes if the person stays down.
        self.assertIsNotNone(self.safety.watch)
        # What was said is not stored.
        self.assertNotIn('pen', (self.folder/'incidents.json').read_text())

    def test_an_unclear_answer_changes_nothing(self):
        self.ask()
        self.assertIn('safety check', self.say('What is on television?', 'unclear'))
        self.assertEqual(self.state(), 'checking')

    def test_a_call_for_help_in_any_words_raises_the_alert(self):
        self.ask()
        self.say('My leg went from under me', 'help')
        self.assertEqual(self.state(), 'alert')
        # The reading of an answer cannot undo a request for help.
        self.assertFalse(self.safety.judged_okay(self.safety.incident['id'], time.time()))

    def test_possible_distress_is_settled_before_a_reassurance_counts(self):
        self.ask()
        self.say('I am fine but I fell and someone should come', 'okay', distress='help')
        self.judge.assert_not_called()
        self.assertEqual(self.state(), 'alert')

    def test_plain_phrases_never_wait_for_the_model(self):
        self.ask()
        with patch.object(stt, 'interpret_reply') as judge, patch.object(stt, 'interpret_help') as distress:
            for text in ("I'm okay", 'Help me', 'Call for help!', 'मैं ठीक हूँ', 'Say that again'):
                stt.filter_voice(Speech(text=text, tag='transcription'))
            stt.filter_voice(Speech(text=PEN, tag='partial'))
            judge.assert_not_called()
            distress.assert_not_called()

    def test_nothing_is_judged_when_no_question_is_open(self):
        with patch.object(stt, 'interpret_reply') as judge:
            stt.filter_voice(Speech(text=PEN, tag='transcription'))
            judge.assert_not_called()

    def test_a_failed_model_is_an_unclear_answer(self):
        self.ask()
        with patch.object(stt, 'interpret_reply', side_effect=RuntimeError):
            self.assertEqual(stt.filter_voice(Speech(text=PEN, tag='transcription')).text, PEN)
        self.assertIsNone(voice.heard_request.take(PEN))
        self.assertEqual(self.state(), 'checking')

    def test_words_said_before_the_question_was_heard_do_not_answer_it(self):
        self.ask(deliver=False)
        self.say('We are all doing great over here', 'okay')
        self.assertEqual(self.state(), 'checking')

    def test_an_older_answer_or_another_incident_does_not_count(self):
        identity = self.ask()
        now = time.time()
        self.assertFalse(self.safety.judged_okay('other', now))
        self.assertFalse(self.safety.judged_okay(identity, now-60))
        self.assertFalse(self.safety.judged_okay(identity, now+60))
        self.safety.incident['latest_concern'] = now+1
        self.assertFalse(self.safety.judged_okay(identity, now))

    def test_the_muted_microphone_still_wins(self):
        self.ask()
        self.board.mic_muted = lambda: True
        self.say(PEN, 'okay')
        self.assertEqual(self.state(), 'checking')


class AlertReplies(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = 1000.
        self.c = SafetyController(Path(temp.name)/'i.json', lambda: self.now)
        self.c.enable(True)
        self.c.assess(Assessment(verdict='possible', evidence='Down'), 998, 999)

    def deliver(self):
        i = self.c.snapshot()['incident']
        self.c.delivered(i['id'], i['announcement_id'])
        return i['id']

    def alert(self):
        for _ in range(2):
            self.deliver()
            self.now += 10.5
        self.assertEqual(self.c.snapshot()['incident']['state'], 'alert')

    def test_an_answer_still_being_read_when_the_time_ran_out_counts(self):
        self.alert()
        self.assertTrue(self.c.judged_okay(self.c.incident['id'], self.now-1))

    def test_an_open_alert_is_closed_only_soon_after_it_was_spoken(self):
        self.alert()
        identity = self.deliver()
        self.now += 45
        self.assertFalse(self.c.judged_okay(identity, self.now))  # talk in the room, not an answer
        self.now += 20
        self.deliver()  # the repeated alert
        self.now += 5
        self.assertTrue(self.c.judged_okay(identity, self.now))


class DeviceRequests(Session):
    def device(self, action, text):
        return self.home.device(action, text, lambda: False)

    def test_the_camera_still_needs_the_name(self):
        self.board.paused = True
        self.assertEqual(self.device('camera_on', 'Can you start looking out for me again'), voice.video_hint('en'))
        self.device('camera_on', 'She said Ziggy start looking out for me')
        self.assertTrue(self.board.paused)
        self.assertEqual(self.device('camera_on', 'Ziggy, can you start looking out for me again'), say('camera.on'))
        self.assertFalse(self.board.paused)

    def test_the_answer_is_what_really_happened(self):
        self.board.paused = True
        self.assertIn('camera is off', self.device('status', 'Is everything alright with you?'))
        self.assertEqual(self.device('abilities', 'What are you good at?'), voice.abilities_reply('en'))
        self.assertEqual(self.device('louder', 'My hearing aid is out'), say('speak.unchanged'))  # no robot here
        self.board.volume = lambda change: {'result': 'changed'}
        self.assertEqual(self.device('louder', 'My hearing aid is out'), say('speak.louder'))
        self.assertEqual(self.device('slower', "You're going a bit fast for me"), say('speak.slower'))
        self.assertEqual(speaking.step(), speaking.NORMAL-1)

    def test_repeat_gives_the_last_thing_said(self):
        list(self.home.remember(['Lunch is at noon.']))
        self.assertEqual(self.device('repeat', 'Sorry, I missed that'), 'Lunch is at noon.')

    def test_nothing_during_a_check_in_standby_or_without_an_action(self):
        self.assertIsNone(self.device(None, 'Hello'))
        self.home.checking = 'one'
        self.assertIsNone(self.device('slower', 'Too quick for me'))
        self.home.checking = None
        voice.set_state(True)
        self.assertIsNone(self.device('slower', 'Too quick for me'))
        self.assertEqual(speaking.step(), speaking.NORMAL)


class ModelAnswers(unittest.TestCase):
    def test_only_the_listed_answers_count(self):
        for answer, expected in (('0', 'okay'), (' 1 ', 'help'), ('2', 'unclear'), ('', 'unclear'), ('0 okay', 'unclear')):
            processor, generate = model(answer)
            self.assertEqual(intent_router.safety_reply(None, processor, generate, PEN), expected)
            self.assertIsNone(generate.call_args.kwargs['image'])
        for answer, expected in (('1', 'camera_on'), ('9', 'repeat'), ('0', None), ('12', None), ('go', None)):
            self.assertEqual(intent_router.device_request(None, *model(answer), 'x', lambda: False), expected)
        self.assertEqual(intent_router.choose(None, *model('A'), 'x', lambda: False), 'device')
        processor, generate = model('1')
        self.assertIsNone(intent_router.device_request(None, processor, generate, 'x', lambda: True))
        generate.assert_not_called()
        generate.side_effect = RuntimeError
        self.assertIsNone(intent_router.device_request(None, processor, generate, 'x', lambda: False))

    def test_every_action_has_a_fixed_way_to_be_carried_out(self):
        rest = set(intent_router.DEVICES.values())-{'camera_on', 'status', 'abilities', 'repeat'}
        self.assertEqual(rest, {'slower', 'faster', 'normal', 'louder', 'quieter'})


class VolumeTool(unittest.TestCase):
    def test_reachys_own_tool_keeps_ziggys_two_rules(self):
        calls = []

        class Tool:
            async def __call__(self, deps, **kwargs):
                calls.append(kwargs)
                return {'device': 'speaker', 'volume': kwargs.get('level', 55)}
        speaking.guard_volume_tool(Tool)
        speaking.guard_volume_tool(Tool)  # a second session must not wrap it twice
        run = lambda **kwargs: asyncio.run(Tool()(None, **kwargs))
        self.assertEqual(run(), {'device': 'speaker', 'volume': 55})
        self.assertEqual(run(level=70)['volume'], 70)
        quiet = run(level=10)
        self.assertEqual(quiet['volume'], speaking.VOLUME_FLOOR)
        self.assertIn('fall checks', quiet['note'])
        self.assertIn('error', run(device='microphone', level=0))
        self.assertEqual(run(device='microphone')['volume'], 55)
        self.assertEqual([c.get('level') for c in calls], [None, 70, speaking.VOLUME_FLOOR, None])


if __name__ == '__main__':
    unittest.main()
