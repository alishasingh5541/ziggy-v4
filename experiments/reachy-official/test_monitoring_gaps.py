"""Ziggy says when fall checks are not covering the room. No robot, camera or model."""
import asyncio
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import monitoring_gaps
import services
import voice_commands as voice
from monitoring_gaps import BLOCKED_AFTER, OFF_AFTER, REPEAT, Coverage, message, quiet_hours
from dashboard import Dashboard


class Clock:
    def __init__(self):
        self.now=1000.

    def __call__(self):
        return self.now


class Timing(unittest.TestCase):
    def setUp(self):
        self.clock=Clock()
        self.coverage=Coverage(self.clock)

    def test_camera_off_is_said_after_ten_minutes_then_hourly(self):
        self.coverage.update(True,None)
        self.assertIsNone(self.coverage.lasting())
        self.clock.now+=OFF_AFTER-1
        self.coverage.update(True,None)
        self.assertIsNone(self.coverage.due())
        self.clock.now+=1
        self.assertEqual(self.coverage.lasting(),'off')
        self.assertEqual(self.coverage.due(),'off')
        # Still due until it was actually played.
        self.assertEqual(self.coverage.due(),'off')
        self.coverage.said('off')
        self.assertIsNone(self.coverage.due())
        self.clock.now+=REPEAT-1
        self.assertIsNone(self.coverage.due())
        self.clock.now+=1
        self.assertEqual(self.coverage.due(),'off')

    def test_camera_back_on_before_ten_minutes_says_nothing(self):
        self.coverage.update(True,None)
        self.clock.now+=OFF_AFTER-30
        self.coverage.update(False,False)
        self.clock.now+=OFF_AFTER
        self.assertIsNone(self.coverage.due())
        self.assertIsNone(self.coverage.lasting())

    def test_unusable_view_is_said_after_two_minutes_and_its_return_once(self):
        self.coverage.update(False,True)
        self.clock.now+=BLOCKED_AFTER-1
        self.coverage.update(False,True)
        self.assertIsNone(self.coverage.due())
        self.clock.now+=1
        self.assertEqual(self.coverage.due(),'blocked')
        self.coverage.said('blocked')
        self.clock.now+=30
        self.coverage.update(False,False)
        self.assertEqual(self.coverage.due(),'restored')
        self.coverage.said('restored')
        self.assertIsNone(self.coverage.due())

    def test_one_clear_review_restarts_the_two_minutes(self):
        self.coverage.update(False,True)
        self.clock.now+=BLOCKED_AFTER-10
        self.coverage.update(False,False)
        self.coverage.update(False,True)
        self.clock.now+=BLOCKED_AFTER-10
        self.assertIsNone(self.coverage.due())
        # A view that came back before anything was said is not announced.
        self.coverage.update(False,False)
        self.assertIsNone(self.coverage.due())

    def test_unknown_reviews_keep_what_was_known(self):
        self.coverage.update(False,True)
        self.clock.now+=BLOCKED_AFTER
        # A page read or a camera outage gives no fresh answer.
        self.coverage.update(False,None)
        self.assertEqual(self.coverage.due(),'blocked')
        fresh=Coverage(self.clock)
        fresh.update(False,None)
        self.clock.now+=BLOCKED_AFTER
        self.assertIsNone(fresh.due())

    def test_sleeping_hours_are_silent_and_the_gap_is_said_at_wake_time(self):
        self.coverage.update(True,None)
        self.clock.now+=OFF_AFTER+5
        self.assertIsNone(self.coverage.due(quiet=True))
        self.assertEqual(self.coverage.lasting(),'off')
        self.clock.now+=6*3600
        self.assertEqual(self.coverage.due(quiet=False),'off')
        # A view that returned during the night is not announced in the morning.
        other=Coverage(self.clock)
        other.update(False,True)
        self.clock.now+=BLOCKED_AFTER
        other.said('blocked')
        other.update(False,False)
        self.assertIsNone(other.due(quiet=True))
        self.assertIsNone(other.due(quiet=False))

    def test_camera_off_takes_over_from_an_unusable_view(self):
        self.coverage.update(False,True)
        self.clock.now+=BLOCKED_AFTER
        self.coverage.said('blocked')
        self.coverage.update(True,None)
        self.assertIsNone(self.coverage.due())
        self.clock.now+=OFF_AFTER
        self.assertEqual(self.coverage.due(),'off')
        # A stale confirmation for the earlier gap changes nothing.
        self.coverage.said('blocked')
        self.assertEqual(self.coverage.due(),'off')


class QuietHours(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)

    def at(self,hour,minute=0,**profile):
        (self.folder/'care-profile.json').write_text(json.dumps({'profile':profile}))
        zone=ZoneInfo(profile.get('time_zone','America/Los_Angeles'))
        return quiet_hours(self.folder,datetime(2026,12,10,hour,minute,tzinfo=zone).timestamp())

    def test_night_across_midnight(self):
        night=dict(sleep='22:00',wake='08:00')
        self.assertTrue(self.at(23,**night))
        self.assertTrue(self.at(3,**night))
        self.assertTrue(self.at(22,0,**night))
        self.assertFalse(self.at(8,0,**night))
        self.assertFalse(self.at(14,**night))
        self.assertFalse(self.at(21,59,**night))

    def test_other_shapes_and_time_zone(self):
        self.assertTrue(self.at(2,sleep='01:00',wake='09:00'))
        self.assertFalse(self.at(0,30,sleep='01:00',wake='09:00'))
        self.assertTrue(self.at(23,sleep='22:00',wake='08:00',time_zone='Europe/Madrid'))
        for unset in (dict(),dict(sleep='22:00'),dict(wake='08:00'),dict(sleep='',wake=''),
                      dict(sleep='08:00',wake='08:00')):
            self.assertFalse(self.at(3,**unset))

    def test_missing_or_damaged_profile_means_no_quiet_hours(self):
        self.assertFalse(quiet_hours(self.folder/'nowhere'))
        (self.folder/'care-profile.json').write_text('not json')
        self.assertFalse(quiet_hours(self.folder))


class Wording(unittest.TestCase):
    def test_each_message_exists_in_three_languages(self):
        for kind in ('off','blocked','restored'):
            texts={message(kind,locale) for locale in ('en_US','es_ES','hi_IN')}
            self.assertEqual(len(texts),3,kind)
            self.assertEqual(message(kind,'fr_FR'),message(kind,'en_US'))
            self.assertEqual(message(kind,None),message(kind,'en_US'))

    def test_camera_off_teaches_a_phrase_the_parser_accepts(self):
        for locale in ('en_US','es_ES','hi_IN'):
            phrase=voice.video_phrase(locale[:2])
            self.assertIn(phrase,message('off',locale))
            self.assertTrue(voice.video_on_command(phrase))
        self.assertIn('not checking for falls',message('off','en_US'))
        self.assertIn('covered or facing a wall',message('blocked','en_US'))


class Spoken(unittest.TestCase):
    def session(self, lines, dashboard, seconds=3.5):
        """Run the real client loops against a silent speaker. Return what was said and logged."""
        stopping=threading.Event()
        handler=MagicMock()
        handler.connection=True
        handler.playback_until=0
        handler.playback_pending_frames=0
        handler.playback_epoch=1
        handler.playback_frame_epochs={}
        handler._response_done_event.is_set.return_value=True
        handler.interrupt=AsyncMock()
        class Speaker:
            async def put(self,item):
                handler.playback_pending_frames=0
        handler.output_queue=Speaker()
        loop=asyncio.new_event_loop()
        task=threading.Thread(target=loop.run_forever,daemon=True)
        task.start()
        def incoming():
            for line in lines:
                yield json.dumps(line)
            stopping.wait(9)
        def frame():
            return b'\xff\xd8 not a real picture'
        robot=SimpleNamespace(media=SimpleNamespace(get_frame_jpeg=frame))
        stream=SimpleNamespace(handler=handler,_asyncio_loop=loop)
        said=[]
        def voiced(text,locale):
            said.append(text)
            return bytes(3200)
        try:
            with patch.object(services,'notice_samples',side_effect=voiced), \
                    patch.object(services,'report') as report, \
                    patch.object(services,'quiet_hours',return_value=False), \
                    patch.object(services,'spoken_locale',return_value='en_US'), \
                    patch.object(monitoring_gaps,'OFF_AFTER',0),patch.object(monitoring_gaps,'BLOCKED_AFTER',0):
                services.monitor(robot,stream,MagicMock(),incoming(),stopping,dashboard,None)
                deadline=time.monotonic()+seconds
                while time.monotonic()<deadline and not said:
                    time.sleep(.05)
                time.sleep(.5)
                return said,[call.args[0] for call in report.call_args_list]
        finally:
            stopping.set()
            loop.call_soon_threadsafe(loop.stop)
            task.join(2)
            loop.close()

    def test_awake_with_the_camera_off_is_said_and_logged(self):
        dashboard=Dashboard()
        dashboard.paused=True
        said,reports=self.session([],dashboard)
        self.assertEqual(said[:1],[message('off','en_US')])
        self.assertIn('COVERAGE_OFF',reports)
        self.assertIn('COVERAGE_NOTICE_SPOKEN',reports)

    def test_asleep_by_request_is_not_announced(self):
        dashboard=Dashboard()
        dashboard.paused=dashboard.quiet=True
        said,reports=self.session([],dashboard,seconds=2.5)
        self.assertEqual(said,[])
        self.assertNotIn('COVERAGE_OFF',reports)

    def test_reviews_that_cannot_see_the_room_are_said(self):
        said,reports=self.session([dict(kind='reviewed',frame_times=[],uncertain=True)],Dashboard())
        self.assertEqual(said[:1],[message('blocked','en_US')])
        self.assertIn('COVERAGE_BLOCKED',reports)

    def test_ordinary_reviews_say_nothing(self):
        said,reports=self.session([dict(kind='reviewed',frame_times=[],uncertain=False)],Dashboard(),seconds=2.5)
        self.assertEqual(said,[])
        self.assertFalse([r for r in reports if r.startswith('COVERAGE')])

    def test_nothing_is_said_over_an_open_safety_check(self):
        dashboard=Dashboard()
        dashboard.paused=True
        said,reports=self.session([dict(kind='incident',id='check',state='alert',waiting=False)],dashboard,seconds=2.5)
        self.assertEqual(said,[])
        self.assertIn('COVERAGE_OFF',reports)


if __name__=='__main__':
    unittest.main()
