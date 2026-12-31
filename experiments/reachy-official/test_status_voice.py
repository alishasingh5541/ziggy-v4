"""Ziggy says when it has stopped and how long it was off. No speaker, robot or model is used."""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

# No test may reach this Mac's real speaker.
os.environ['ZIGGY_STATUS_VOICE']='0'

import run
import services
import status_voice
from dashboard import Dashboard
from status_voice import (OFF_SINCE, ROBOT_GRACE, STILL_AFTER, STILL_EVERY, STILL_MAX, TOGGLE, StatusVoice,
                          duration, message, off_since, unclean_stop, wanted)


class Clock:
    def __init__(self):
        self.now=1000.

    def __call__(self):
        return self.now


class Notices(unittest.TestCase):
    def setUp(self):
        self.clock=Clock()
        self.wall=Clock()
        self.wall.now=50_000.
        self.quiet=False
        self.listening=False
        self.heard=True
        self.said=[]
        self.logged=[]
        def speak(text,locale):
            self.said.append((text,locale))
            return self.heard
        self.status=StatusVoice(enabled=True,folder=lambda:'/nowhere',speak=speak,clock=self.clock,wall=self.wall,
                                quiet=lambda:self.quiet,listening=lambda:self.listening,log=self.logged.append)

    def after(self,seconds):
        self.clock.now+=seconds
        self.wall.now+=seconds
        return self.status.tick()

    def test_a_fault_is_said_at_once_then_after_five_minutes_then_after_half_an_hour(self):
        self.status.stopped('fault')
        self.assertEqual(self.status.tick(),'fault')
        self.assertEqual(self.said,[(message('fault','en_US'),'en_US')])
        self.assertIsNone(self.after(STILL_AFTER-1))
        self.assertEqual(self.after(1),'still')
        self.assertIsNone(self.after(STILL_EVERY-1))
        self.assertEqual(self.after(1),'still')
        self.assertEqual([text for text,_ in self.said[1:]],[message('still','en_US')]*2)
        self.assertEqual(self.logged,['status notice spoken on this Mac']*3)

    def test_repeats_grow_further_apart_up_to_four_hours(self):
        self.status.stopped('robot')
        self.assertEqual(self.after(ROBOT_GRACE),'robot')
        gaps=[]
        for _ in range(8):
            waited=0
            while not self.after(60):
                waited+=60
            gaps.append(waited+60)
        self.assertEqual(gaps,[300,1800,3600,7200,STILL_MAX,STILL_MAX,STILL_MAX,STILL_MAX])

    def test_a_robot_out_of_reach_is_said_only_after_three_minutes(self):
        self.status.stopped('robot')
        self.assertIsNone(self.status.tick())
        self.assertIsNone(self.after(ROBOT_GRACE-1))
        self.assertEqual(self.after(1),'robot')
        self.assertEqual(self.said,[(message('robot','en_US'),'en_US')])

    def test_a_robot_that_is_slow_to_start_is_forgotten(self):
        self.status.waiting('robot')
        self.assertIsNone(self.after(ROBOT_GRACE-1))
        self.status.reached()
        self.assertIsNone(self.after(600))
        self.assertEqual(self.said,[])
        # Nothing was said, so the next session has nothing to add.
        self.assertIsNone(self.status.off_since())

    def test_a_wait_that_was_said_is_mentioned_by_the_next_session(self):
        began=self.wall.now
        self.status.waiting('robot')
        self.assertIsNone(self.status.off_since())
        self.assertEqual(self.after(ROBOT_GRACE),'robot')
        self.assertEqual(self.status.off_since(),began)
        # The robot answers, but Ziggy is still not working until it greets.
        self.status.reached()
        self.assertEqual(self.after(STILL_AFTER),'still')
        self.assertEqual(self.status.resumed(),ROBOT_GRACE+STILL_AFTER)

    def test_an_unplanned_stop_is_mentioned_later_even_if_the_mac_said_nothing(self):
        self.status.enabled=False
        self.status.stopped('fault')
        self.assertIsNone(self.after(90))
        self.assertEqual(self.said,[])
        self.assertEqual(self.status.resumed(),90)
        self.assertIsNone(self.status.resumed())

    def test_sleeping_hours_are_silent_and_a_stop_that_lasts_is_said_at_wake_time(self):
        self.quiet=True
        self.status.stopped('fault')
        self.assertIsNone(self.status.tick())
        self.assertIsNone(self.after(3*3600))
        self.quiet=False
        self.assertEqual(self.after(5),'fault')
        self.assertEqual(len(self.said),1)

    def test_nothing_is_said_while_a_session_has_its_microphone_open(self):
        self.status.stopped('fault')
        self.listening=True
        self.assertIsNone(self.status.tick())
        self.listening=False
        self.assertEqual(self.status.tick(),'fault')

    def test_a_missing_voice_falls_back_to_english(self):
        heard=[]
        def speak(text,locale):
            heard.append(locale)
            return locale=='en_US'
        self.status.speak=speak
        self.status.stopped('fault')
        with patch.object(status_voice,'saved_locale',return_value='hi_IN'):
            self.status.tick()
        self.assertEqual(heard,['hi_IN','en_US'])
        self.assertEqual(self.logged,['status notice spoken on this Mac'])

    def test_a_mac_without_sound_is_not_retried_every_few_seconds(self):
        self.heard=False
        self.status.stopped('fault')
        self.assertEqual(self.status.tick(),'fault')
        self.assertIsNone(self.after(5))
        self.assertEqual(len(self.said),1)
        self.assertEqual(self.logged,['status notice could not be spoken on this Mac'])

    def test_a_robot_handed_to_another_app_on_request_is_not_a_fault(self):
        self.status.handed_over()
        self.status.waiting('robot')
        self.status.stopped('robot')
        self.assertIsNone(self.after(ROBOT_GRACE+STILL_AFTER))
        self.assertEqual(self.said,[])
        self.assertIsNone(self.status.off_since())
        # A crash is still a fault, and the next greeting ends the handover.
        self.status.stopped('fault')
        self.assertEqual(self.status.tick(),'fault')
        self.status.resumed()
        self.status.stopped('robot')
        self.assertEqual(self.after(ROBOT_GRACE),'robot')

    def test_a_new_stop_starts_again_from_the_first_notice(self):
        self.status.stopped('fault')
        self.status.tick()
        self.status.resumed()
        self.assertIsNone(self.after(STILL_EVERY))
        self.status.stopped('fault')
        self.assertEqual(self.status.tick(),'fault')


class Wording(unittest.TestCase):
    def test_each_message_exists_in_three_languages(self):
        for kind,texts in status_voice.MESSAGES.items():
            self.assertEqual(set(texts),{'en','es','hi'},kind)
            self.assertEqual(len(set(texts.values())),3,kind)
        self.assertEqual(set(status_voice.DURATIONS),{'en','es','hi'})
        self.assertEqual(message('fault','fr_FR'),message('fault','en_US'))

    def test_no_notice_sends_the_listener_to_a_screen(self):
        for texts in status_voice.MESSAGES.values():
            for word in ('dashboard','screen','browser','restart the','pantalla','स्क्रीन'):
                self.assertNotIn(word,texts['en'].lower()+texts['es'].lower()+texts['hi'])

    def test_time_off_is_rounded_and_never_exact(self):
        self.assertEqual(duration(30,'en_US'),'about a minute')
        self.assertEqual(duration(89,'en_US'),'about a minute')
        self.assertEqual(duration(240,'en_US'),'about 4 minutes')
        self.assertEqual(duration(49*60,'en_US'),'about 49 minutes')
        self.assertEqual(duration(55*60,'en_US'),'about an hour')
        self.assertEqual(duration(2*3600+600,'en_US'),'about 2 hours')
        self.assertEqual(duration(24*3600,'en_US'),'about 24 hours')
        self.assertEqual(duration(3*86400,'en_US'),'more than a day')
        self.assertEqual(duration(240,'es_ES'),'unos 4 minutos')
        self.assertEqual(duration(240,'hi_IN'),'लगभग 4 मिनट')

    def test_the_robot_says_how_long_it_was_off(self):
        self.assertEqual(message('back','en_US',240),
                         'I am working again. I was off for about 4 minutes. '
                         'During that time I was not checking for falls or giving reminders.')
        self.assertIn('unos 4 minutos',message('back','es_ES',240))
        self.assertIn('लगभग 4 मिनट',message('back','hi_IN',240))


class Records(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file=Path(self.temp.name)/'status.json'

    def test_a_launcher_that_never_wrote_stopped_gives_its_last_sign_of_life(self):
        self.file.write_text(json.dumps(dict(pid=1,events={'connected':100.5,'video reviewed':260.25})))
        self.assertEqual(unclean_stop(self.file),260.25)

    def test_a_clean_stop_missing_or_damaged_file_gives_nothing(self):
        self.assertIsNone(unclean_stop(self.file))
        self.file.write_text(json.dumps(dict(pid=1,events={'connected':100.5,'stopped':300.})))
        self.assertIsNone(unclean_stop(self.file))
        for damaged in ('','{','[]','{"events":{}}','{"events":{"connected":"soon"}}','{"events":[1]}'):
            self.file.write_text(damaged)
            self.assertIsNone(unclean_stop(self.file),damaged)

    def test_the_session_reads_how_long_ziggy_was_off(self):
        self.assertEqual(off_since(now=1240,environ={OFF_SINCE:'1000'}),240)
        # Too short to mention, not set, or not a number.
        self.assertIsNone(off_since(now=1010,environ={OFF_SINCE:'1000'}))
        self.assertIsNone(off_since(now=1240,environ={}))
        self.assertIsNone(off_since(now=1240,environ={OFF_SINCE:'yesterday'}))

    def test_the_mac_voice_is_for_the_login_setup_and_can_be_turned_off(self):
        with patch.dict(os.environ):
            os.environ.pop(TOGGLE,None)
            self.assertTrue(wanted(True))
            self.assertFalse(wanted(False))
            os.environ[TOGGLE]='0'
            self.assertFalse(wanted(True))
            os.environ[TOGGLE]='1'
            self.assertTrue(wanted(False))

    def test_saved_language_is_used_and_anything_else_means_english(self):
        folder=Path(self.temp.name)
        self.assertEqual(status_voice.saved_locale(folder),'en_US')
        (folder/'care-profile.json').write_text(json.dumps(dict(profile=dict(reminder_locale='hi_IN'))))
        self.assertEqual(status_voice.saved_locale(folder),'hi_IN')
        (folder/'care-profile.json').write_text(json.dumps(dict(profile=dict(reminder_locale='xx_XX'))))
        self.assertEqual(status_voice.saved_locale(folder),'en_US')


class MacSpeaker(unittest.TestCase):
    """The command that would be run. Nothing is played."""
    LISTING=('Albert              en_US    # Hello! My name is Albert.\n'
             'Eddy (Spanish (Mexico)) es_MX    # ¡Hola! Me llamo Eddy.\n'
             'Eddy (Spanish (Spain)) es_ES    # ¡Hola! Me llamo Eddy.\n'
             'Lekha               hi_IN    # नमस्ते, मेरा नाम लेखा है।\n'
             'Mónica              es_ES    # ¡Hola! Me llamo Mónica.\n'
             'Samantha            en_US    # Hello! My name is Samantha.\n')

    def run_with(self, listing, text, locale, played=0):
        calls=[]
        def fake(cmd,**options):
            if cmd[1:3]==['-v','?']:
                return SimpleNamespace(stdout=listing,returncode=0)
            calls.append((cmd,options.get('input')))
            return SimpleNamespace(returncode=played)
        with patch.object(status_voice.subprocess,'run',side_effect=fake):
            return status_voice.speak(text,locale),calls

    def test_the_installed_voice_for_the_language_reads_the_text_from_input(self):
        heard,calls=self.run_with(self.LISTING,'Hola','es_ES')
        self.assertTrue(heard)
        self.assertEqual(calls,[(['/usr/bin/say','-v','Mónica','-f','-'],'Hola')])
        heard,calls=self.run_with(self.LISTING,'नमस्ते','hi_IN')
        self.assertEqual(calls[0][0][2],'Lekha')

    def test_another_voice_of_the_same_language_stands_in_same_region_first(self):
        listing=self.LISTING.replace('Mónica  ','Paulina ')
        self.assertEqual(self.run_with(listing,'Hola','es_ES')[1][0][0][2],'Eddy (Spanish (Spain))')
        only_mexico='\n'.join(line for line in listing.splitlines() if 'es_ES' not in line)
        self.assertEqual(self.run_with(only_mexico,'Hola','es_ES')[1][0][0][2],'Eddy (Spanish (Mexico))')

    def test_no_voice_for_the_language_is_not_read_by_the_wrong_voice(self):
        # The say program would quietly use an English voice for a name it does not know.
        english_only='Samantha            en_US    # Hello! My name is Samantha.\n'
        heard,calls=self.run_with(english_only,'नमस्ते','hi_IN')
        self.assertFalse(heard)
        self.assertEqual(calls,[])

    def test_english_uses_the_default_voice_if_the_usual_one_is_missing(self):
        heard,calls=self.run_with('','Hello','en_US')
        self.assertTrue(heard)
        self.assertEqual(calls,[(['/usr/bin/say','-f','-'],'Hello')])

    def test_a_failed_or_missing_program_is_reported_as_not_heard(self):
        self.assertFalse(self.run_with(self.LISTING,'Hello','en_US',played=1)[0])
        with patch.object(status_voice.subprocess,'run',side_effect=OSError):
            self.assertFalse(status_voice.speak('Hello','en_US'))


class Launcher(unittest.TestCase):
    """What the launcher tells the status voice. No process is started and nothing is played."""
    def launch(self, sessions, argv=('run.py','--login'), before=None, toggle='1'):
        seen=[]
        steps=iter(sessions)
        spoken=MagicMock(return_value=True)
        def session(*_):
            run.greeted.clear()
            outcome=next(steps)
            if callable(outcome):
                outcome=outcome()
            run.pass_time_off()
            seen.append(dict(off_since=run.status.off_since(),env=run.os.environ.get(OFF_SINCE),
                             enabled=run.status.enabled,kind=run.status.kind))
            if outcome in ('crash after greeting','ends','handoff'):
                run.greeted.set()
                run.status.resumed()
            if outcome=='ends':
                return None
            if outcome=='handoff':
                return dict(kind='handoff',muted=False,paused=False)
            if outcome=='robot lost':
                raise run.DeviceInUse('Lost access to Reachy')
            if outcome=='another session':
                raise run.SessionRunning('Another session is running. Leave it undisturbed.')
            if outcome=='stalled':
                raise run.Reconnect('Media did not resume')
            raise RuntimeError('An app exited')
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(run,'LOCAL',Path(folder)), patch.dict(run.os.environ),
              patch.object(run,'data_folder',return_value=Path(folder)),
              patch.object(run.controls,'saved',return_value=dict(run.controls.DEFAULT)),
              patch.object(run.controls,'save'),
              patch.object(run.recovery,'Desktop',return_value=MagicMock(retries=0)),
              patch.object(run.recovery,'restore_choices'),
              patch.object(run,'robot_available',return_value=True),
              patch.object(run,'run',side_effect=session), patch.object(run,'mark') as mark,
              patch.object(run,'stop') as stop, patch.object(run.signal,'signal'),
              patch.object(run.status_voice,'speak',spoken),
              patch.object(sys,'argv',list(argv))):
            run.os.environ.pop(run.STAND_IN,None)
            run.os.environ.pop(OFF_SINCE,None)
            if toggle is None:
                run.os.environ.pop(TOGGLE,None)
            else:
                run.os.environ[TOGGLE]=toggle
            if before:
                before(Path(folder))
            stop.wait.return_value=stop.is_set.return_value=False
            self.spoken=spoken
            run.main()
            run.greeted.clear()
            return seen,[call.args[0] for call in mark.call_args_list]

    def heard(self):
        """Wait briefly for the status thread, which speaks off the main loop."""
        deadline=time.monotonic()+3
        while time.monotonic()<deadline and not self.spoken.call_count:
            time.sleep(.01)
        return [call.args[0] for call in self.spoken.call_args_list]

    def test_a_crash_is_said_on_the_mac_and_handed_to_the_next_session(self):
        heard=[]
        seen,marks=self.launch(['crash after greeting',lambda:heard.extend(self.heard()) or 'ends'])
        self.assertIsNone(seen[0]['off_since'])
        self.assertIsNone(seen[0]['env'])
        self.assertIsNotNone(seen[1]['off_since'])
        self.assertEqual(seen[1]['env'],str(int(seen[1]['off_since'])))
        self.assertEqual(seen[1]['kind'],'fault')
        self.assertEqual(heard,[message('fault','en_US')])
        self.assertIn('status notice spoken on this Mac',marks)
        # The session that ended cleanly closed the stop.
        self.assertIsNone(run.status.off_since())

    def test_a_session_that_never_starts_is_one_stop_not_several(self):
        seen,_=self.launch(['never greets','never greets','ends'])
        self.assertIsNone(seen[0]['off_since'])
        self.assertIsNotNone(seen[1]['off_since'])
        self.assertEqual(seen[1]['off_since'],seen[2]['off_since'])

    def test_a_stalled_stream_after_mac_wake_is_a_stop(self):
        seen,_=self.launch(['stalled','ends'])
        self.assertEqual(seen[1]['kind'],'fault')
        self.assertIsNotNone(seen[1]['env'])

    def test_a_lost_robot_is_a_stop_but_a_phone_handoff_is_not(self):
        seen,_=self.launch(['robot lost','ends'])
        self.assertEqual(seen[1]['kind'],'robot')
        self.assertIsNotNone(seen[1]['env'])
        seen,_=self.launch(['handoff','ends'])
        self.assertIsNone(seen[1]['kind'])
        self.assertIsNone(seen[1]['env'])
        self.assertEqual(self.spoken.call_count,0)

    def test_a_robot_still_in_use_after_a_handoff_is_not_announced(self):
        seen,_=self.launch(['handoff','robot lost','ends'])
        self.assertEqual([step['kind'] for step in seen],[None,None,None])
        self.assertIsNone(seen[2]['env'])
        time.sleep(.2)
        self.assertEqual(self.spoken.call_count,0)

    def test_another_running_session_is_not_announced_as_a_stop(self):
        seen,marks=self.launch(['another session','another session','ends'])
        self.assertEqual([step['kind'] for step in seen],[None,None,None])
        self.assertIsNone(seen[2]['env'])
        self.assertEqual(marks.count('waiting to retry'),2)
        time.sleep(.2)
        self.assertEqual(self.spoken.call_count,0)

    def test_a_power_cut_is_handed_to_the_first_session_and_a_clean_stop_is_not(self):
        def cut(folder):
            (folder/'status.json').write_text(json.dumps(dict(pid=1,events={'video reviewed':12345.})))
        seen,marks=self.launch(['ends'],before=cut)
        self.assertEqual(seen[0]['env'],'12345')
        self.assertIn('the previous launcher ended without stopping cleanly',marks)
        def clean(folder):
            (folder/'status.json').write_text(json.dumps(dict(pid=1,events={'video reviewed':12345.,'stopped':12350.})))
        seen,marks=self.launch(['ends'],before=clean)
        self.assertIsNone(seen[0]['env'])
        self.assertNotIn('the previous launcher ended without stopping cleanly',marks)

    def test_the_mac_voice_is_off_for_a_developer_session_and_when_turned_off(self):
        seen,_=self.launch(['robot lost','ends'],argv=('run.py',),toggle=None)
        self.assertFalse(seen[0]['enabled'])
        seen,_=self.launch(['crash after greeting','ends'],toggle='0')
        self.assertFalse(seen[0]['enabled'])
        # The robot still says how long it was off.
        self.assertIsNotNone(seen[1]['env'])
        time.sleep(.2)
        self.assertEqual(self.spoken.call_count,0)

    def test_the_time_off_reaches_the_programs_the_launcher_starts(self):
        with patch.dict(run.os.environ,{OFF_SINCE:'1000'}):
            self.assertEqual(run.options()[OFF_SINCE],'1000')
        with patch.dict(run.os.environ):
            run.os.environ.pop(OFF_SINCE,None)
            self.assertNotIn(OFF_SINCE,run.options())


class RobotSaysTimeOff(unittest.TestCase):
    def session(self, off=None, quiet=False, seconds=3.5):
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
            stopping.wait(9)
            return
            yield
        robot=SimpleNamespace(media=SimpleNamespace(get_frame_jpeg=lambda:b'\xff\xd8 not a real picture'))
        stream=SimpleNamespace(handler=handler,_asyncio_loop=loop)
        said=[]
        def voiced(text,locale):
            said.append(text)
            return bytes(3200)
        try:
            with patch.object(services,'notice_samples',side_effect=voiced), \
                    patch.object(services,'report') as report, \
                    patch.object(services,'quiet_hours',return_value=quiet), \
                    patch.object(services,'spoken_locale',return_value='en_US'), \
                    patch.object(status_voice,'SETTLE',0), patch.dict(os.environ):
                os.environ.pop(OFF_SINCE,None)
                if off is not None:
                    os.environ[OFF_SINCE]=str(int(time.time()-off))
                services.monitor(robot,stream,MagicMock(),incoming(),stopping,Dashboard(),None)
                deadline=time.monotonic()+seconds
                while time.monotonic()<deadline and not said and 'STATUS_BACK_QUIET' not in [
                        call.args[0] for call in report.call_args_list]:
                    time.sleep(.05)
                time.sleep(.5)
                return said,[call.args[0] for call in report.call_args_list]
        finally:
            stopping.set()
            loop.call_soon_threadsafe(loop.stop)
            task.join(2)
            loop.close()

    def test_after_an_unplanned_stop_the_robot_says_how_long_it_was_off_once(self):
        said,reports=self.session(off=240)
        self.assertEqual(said,[message('back','en_US',240)])
        self.assertEqual(reports.count('STATUS_BACK_SPOKEN'),1)

    def test_an_ordinary_start_says_nothing(self):
        said,reports=self.session(seconds=2)
        self.assertEqual(said,[])
        self.assertFalse([r for r in reports if r.startswith('STATUS_BACK')])

    def test_nothing_is_added_during_sleeping_hours(self):
        said,reports=self.session(off=240,quiet=True)
        self.assertEqual(said,[])
        self.assertIn('STATUS_BACK_QUIET',reports)


if __name__=='__main__':unittest.main()
