"""No robot or speech output. Exercise observer IPC against the real safety controller."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from services import VLM,write
from observe import serve


class ServiceTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir,Path.cwd())
        self.addCleanup(sys.path.remove,str(VLM))
        sys.path.insert(0,str(VLM))
        os.environ.update(ZIGGY_DATA_DIR=tmp.name,HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
        os.environ.pop('ZIGGY_REACHY_HOST',None)
        import app
        self.app=app
        safety=app.SafetyController(Path(tmp.name)/'safety.json')
        care=app.CareStore(Path(tmp.name)/'care.json')
        self.patcher=patch.multiple(app,safety=safety,care=care,state={'phase':'ready'},load_model=lambda body:None)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.peer,self.worker=socket.socketpair()
        self.peer.settimeout(4)
        self.stream=self.peer.makefile('rb')
        self.thread=threading.Thread(target=serve,args=(self.worker,VLM),daemon=True)
        self.thread.start()
        self.addCleanup(self.finish)
        self.assertEqual(self.next()['kind'],'ready')
        self.assertEqual(self.next()['id'],None)

    def finish(self):
        self.peer.shutdown(socket.SHUT_WR)
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())
        self.stream.close()
        self.peer.close()
        self.worker.close()

    def next(self):
        return json.loads(self.stream.readline())

    def open(self):
        self.app.safety_simulate()
        event=self.next()
        self.assertEqual(event['state'],'checking')
        prompt=self.next()
        self.assertEqual(event['id'],prompt['incident'])
        return prompt

    def speak(self,prompt,text,earlier=False):
        now=time.time()
        write(self.peer,kind='spoken',incident=prompt['incident'],text=text,start=now-(50 if earlier else .05),end=now)

    def dashboard(self, action, **fields):
        write(self.peer, kind='control', key='request', action=action, body=fields,
              expires=time.monotonic()+2)
        result=self.next()
        self.assertEqual(result['key'],'request')
        return result

    def test_dashboard_has_one_private_profile_and_does_not_expose_a_key(self):
        self.assertFalse(self.dashboard('profile',profile={'location':'San Ramon, CA'})['ok'])
        self.assertTrue(self.dashboard('profile',profile={'location':'San Ramon, CA'},confirmed=True)['ok'])
        settings=self.dashboard('settings')['data']
        self.assertEqual(set(settings), {'profile','gemini','profile_revision'})
        self.assertEqual(settings['profile']['location'],'San Ramon, CA')
        self.assertIsInstance(settings['gemini'],bool)
        self.assertFalse(self.dashboard('DELETE')['ok'])
        self.assertTrue(self.dashboard('status')['data']['enabled'])

    def test_monitor_pause_resume_and_pending_checkin(self):
        self.assertFalse(self.dashboard('monitor',enabled=False)['monitor'])
        self.assertFalse(self.dashboard('simulate')['ok'])
        self.assertTrue(self.dashboard('monitor',enabled=True)['monitor'])
        event=self.open()
        self.assertFalse(self.dashboard('monitor',enabled=False)['ok'])
        self.assertFalse(self.dashboard('okay',incident_id='no such incident')['ok'])
        self.assertTrue(self.dashboard('okay',incident_id=event['incident'])['ok'])
        self.assertEqual(self.next()['state'],'resolved')

    def test_english_and_spanish_clear_after_prompt(self):
        for text in ('Yes, I am okay.','Estoy bien.'):
            prompt=self.open()
            write(self.peer,kind='delivered',id=prompt['id'],incident=prompt['incident'])
            self.speak(prompt,text)
            self.assertEqual(self.next()['state'],'resolved')

    def test_overlap_and_stale_reply(self):
        prompt=self.open()
        self.speak(prompt,"I'm okay",True)
        time.sleep(.15)
        self.assertEqual(self.app.safety.snapshot()['incident']['state'],'checking')
        self.speak(prompt,"I'm okay")
        self.assertEqual(self.next()['state'],'resolved')

    def test_standby_cannot_close_an_active_incident(self):
        prompt=self.open()
        self.assertFalse(self.dashboard('standby')['ok'])
        self.speak(prompt,"I'm okay")
        self.assertEqual(self.next()['state'],'resolved')
        answer=self.dashboard('standby')
        self.assertTrue(answer['ok'])
        self.assertFalse(answer['data']['paused'])
        self.assertFalse(self.app.safety.enabled)

    def test_page_pause_cannot_be_extended_by_retries_or_a_stuck_reader(self):
        from observe import PagePause
        focus=PagePause()
        self.assertTrue(focus.start("one",100))
        self.assertFalse(focus.start("other",107))
        self.assertEqual(focus.remaining(108),0)
        self.assertFalse(focus.start("other",109))
        self.assertTrue(focus.start("two",111))
        focus.finish("one",111)
        self.assertEqual(focus.remaining(111),8)
        focus.finish("two",112)
        self.assertEqual(focus.remaining(112),1.5)
        self.assertEqual(focus.remaining(114),0)

    def test_camera_recovery_resets_images_but_keeps_the_open_check(self):
        prompt=self.open()
        seen=[]
        def send(tag,restart=False):
            write(self.peer,kind='frame',discontinuity=restart,
                  sample=dict(captured_at=time.time(),frame=tag))
        with patch.object(self.app,'safety_review',lambda group:seen.extend(f.frame for f in group.frames)):
            for _ in range(3):
                send('old')
            send('replacement',True)
            for _ in range(3):
                send('replacement')
            self.assertEqual(self.next()['kind'],'reviewed')
            self.assertEqual(seen,['replacement']*4)
            state=self.dashboard('status')['data']['incident']
            self.assertEqual((state['state'],state['id']),('checking',prompt['incident']))
            self.speak(prompt,"I'm okay")
            self.assertEqual(self.next()['state'],'resolved')

    def test_review_says_whether_it_could_see_the_room(self):
        health=iter(['view uncertain','active'])
        def review(group):
            self.app.safety.health=next(health)
        with patch.object(self.app,'safety_review',review):
            for expected in (True,False):
                for _ in range(4):
                    write(self.peer,kind='frame',sample=dict(captured_at=time.time(),frame='room'))
                    time.sleep(.01)
                event=self.next()
                self.assertEqual((event['kind'],event['uncertain']),('reviewed',expected))

    def test_elapsed_gap_discards_partial_batch_without_an_explicit_reset(self):
        seen=[]
        with patch.object(self.app,'safety_review',lambda group:seen.extend(f.frame for f in group.frames)):
            for _ in range(3):
                write(self.peer,kind='frame',sample=dict(captured_at=time.time(),frame='old'))
            time.sleep(2.05)
            for _ in range(4):
                write(self.peer,kind='frame',sample=dict(captured_at=time.time(),frame='fresh'))
            self.assertEqual(self.next()['kind'],'reviewed')
            self.assertEqual(seen,['fresh']*4)

    def test_reader_skips_page_frames_then_reviews_only_new_room_views(self):
        def feed(tag,n):
            for _ in range(n):
                write(self.peer,kind='frame',sample=dict(captured_at=time.time(),frame=tag))
        seen=[]
        with patch.object(self.app,'safety_review',lambda group: seen.extend(f.frame for f in group.frames)):
            feed('before',3)
            write(self.peer,kind='page_focus',key='page',expires=time.monotonic()+1)
            feed('document',5)
            status=self.dashboard('status')['data']
            self.assertTrue(status['enabled'])
            self.assertGreater(status['page_pause_seconds'],0)
            write(self.peer,kind='page_focus',key='page',done=True)
            remaining=self.dashboard('status')['data']['page_pause_seconds']
            self.assertLessEqual(remaining,1.5)
            time.sleep(remaining+.12)
            self.assertFalse(seen)
            self.assertEqual(self.dashboard('status')['data']['page_pause_seconds'],0)
            feed('fresh',4)
            self.assertEqual(self.next()['kind'],'reviewed')
            self.assertEqual(seen,['fresh']*4)

    def test_voice_help_can_interrupt_a_page_and_blocks_new_pause(self):
        write(self.peer,kind='page_focus',key='one',expires=time.monotonic()+1)
        self.assertGreater(self.dashboard('status')['data']['page_pause_seconds'],0)
        now=time.time()
        write(self.peer,kind='spoken',incident=None,text='I need help.',start=now-.2,end=now)
        self.assertEqual(self.next()['state'],'alert')
        self.assertEqual(self.next()['kind'],'prompt')
        write(self.peer,kind='page_focus',key='two',expires=time.monotonic()+1)
        self.assertEqual(self.dashboard('status')['data']['page_pause_seconds'],0)

    def test_request_help_is_local(self):
        prompt=self.open()
        self.speak(prompt,'Necesito ayuda.')
        self.assertEqual(self.next()['state'],'alert')
        self.assertIn('No call',self.next()['text'])
        self.assertFalse(self.app.safety.snapshot()['external_notifications'])

    def test_alert_requested_as_camera_check_opens_has_one_identity(self):
        started=time.time()
        prompt=self.open()
        write(self.peer,kind='spoken',incident=None,text='Can you initiate an emergency alert?',
              start=started,end=time.time())
        event=self.next()
        self.assertEqual((event['state'],event['id']),('alert',prompt['incident']))
        self.assertIn('No call',self.next()['text'])
        self.assertFalse(self.app.safety.snapshot()['external_notifications'])

    def test_cleared_or_stale_help_cannot_restart_a_check(self):
        now=time.time()
        prompt=self.open()
        def stale():
            write(self.peer,kind='spoken',incident=None,text='Initiate an emergency alert.',
                  start=now-2,end=now-1)
        stale()
        self.assertEqual(self.dashboard('status')['data']['incident']['state'],'checking')
        self.assertTrue(self.dashboard('okay',incident_id=prompt['incident'])['ok'])
        self.assertEqual(self.next()['state'],'resolved')
        stale()
        self.assertEqual(self.dashboard('status')['data']['incident']['state'],'resolved')

    def test_voice_only_help_no_visible_frame_while_video_paused(self):
        self.assertFalse(self.dashboard('monitor',enabled=False)['monitor'])
        for phrase in ('Help me find a pillow', 'I do not need help', 'Read the words I need help'):
            self.speak({'incident':None},phrase)
            self.assertIsNone(self.dashboard('status')['data']['incident'])
        for phrase in ('Can you initiate an emergency alert?', 'Ziggy, I fell down in the bathroom.',
                       'Ziggy, I need help.', "I'm okay but I need help.", 'Please raise the emergency alarm.', 'मुझे मदद चाहिए।'):
            now=time.time()
            write(self.peer,kind='spoken',incident=None,text=phrase,start=now,end=now)
            alert=self.next()
            self.assertEqual(alert['state'],'alert')
            prompt=self.next()
            self.assertIn('No call',prompt['text'])
            self.speak(prompt,phrase)
            snapshot=self.dashboard('status')['data']
            self.assertFalse(snapshot['enabled'])
            self.assertEqual(snapshot['incident']['id'],alert['id'])
            self.assertFalse(snapshot['external_notifications'])
            self.assertTrue(self.dashboard('okay',incident_id=alert['id'])['ok'])
            self.assertEqual(self.next()['state'],'resolved')

    def test_profile_edit_conflict_between_dashboard_and_voice(self):
        before=self.dashboard('settings')['data']
        view=self.dashboard('voice_schedule')['data']
        self.assertEqual(view['revision'],before['profile_revision'])
        change=dict(op='add',index=-1,label='water the roses',at='12:00')
        self.assertFalse(self.dashboard('voice_commit',change=change,revision=view['revision'],confirmed=False)['ok'])
        self.assertTrue(self.dashboard('voice_commit',change=change,revision=view['revision'],confirmed=True)['ok'])
        self.assertFalse(self.dashboard('profile',profile=before['profile'],confirmed=True,profile_revision=view['revision'])['ok'])
        latest=self.dashboard('settings')['data']
        self.assertEqual(self.dashboard('status')['data']['profile_revision'],latest['profile_revision'])
        self.assertEqual(latest['profile']['reminders'][0]['label'],'water the roses')
        self.assertFalse(self.dashboard('voice_commit',change=change,revision=view['revision'],confirmed=True)['ok'])

    def test_hindi_reassurance_and_unclear_audio(self):
        prompt=self.open()
        self.speak(prompt,'मेख्टीक्हुट')
        self.assertEqual(self.dashboard('status')['data']['incident']['state'],'checking')
        time.sleep(.08)
        self.speak(prompt,'हाँ, मैं ठीक हूँ।')
        self.assertEqual(self.next()['state'],'resolved')

    def test_unsolicited_explicit_help_and_reassurance(self):
        now=time.time()
        write(self.peer,kind='spoken',incident=None,text='I need help.',start=now-.2,end=now)
        alert=self.next()
        self.assertEqual(alert['state'],'alert')
        event=self.next()
        self.assertIn('No call',event['text'])
        time.sleep(.08)
        self.speak(event,"Yes, I'm fine.")
        self.assertEqual(self.next()['state'],'resolved')
        # Repeating a reassurance after the incident closed cannot create another.
        write(self.peer,kind='spoken',incident=None,text="I'm okay.",start=now,end=time.time())
        self.assertEqual(self.dashboard('status')['data']['incident']['state'],'resolved')

    def test_long_all_clear_after_simulated_alert_matches_voice_response(self):
        for text in ("Hey Ziggy, I am okay. Can you clear the alert?",
                     "ज़िग्गी, मैं ठीक हूँ।",
                     "Ziggy, estoy bien, cancela la alerta."):
            now=time.time()
            write(self.peer,kind='spoken',incident=None,text='Call for help.',start=now,end=now)
            self.assertEqual(self.next()['state'],'alert')
            event=self.next()
            time.sleep(.08)
            self.speak(event,"I'm not okay, can you clear the alert?")
            self.assertEqual(self.dashboard('status')['data']['incident']['state'],'alert')
            self.speak(event,text)
            self.assertEqual(self.next()['state'],'resolved')

    def test_daily_reminder_speaks_once_then_acknowledges(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        # Use a fixed minute, even when the wall clock rolls over during a test.
        fixed=datetime(2026,12,10,18,30,12,tzinfo=ZoneInfo('America/Los_Angeles')).timestamp()
        self.app.care.clock=lambda:fixed
        self.assertTrue(self.dashboard('profile',profile={'reminders':[{'at':'18:30','label':'Water the plants'}]},confirmed=True)['ok'])
        self.peer.settimeout(7)
        event=self.next()
        self.assertTrue(event['reminder'])
        self.assertIn('Water the plants',event['text'])
        write(self.peer,kind='delivered',id=event['id'],reminder=True)
        write(self.peer,kind='spoken',incident=None,text='Reminder received.',start=fixed+1,end=fixed+2)
        self.dashboard('status')
        self.assertIsNone(self.app.care.spoken_reminder)
        self.assertEqual(self.app.care.due(),[])
        restored=self.app.CareStore(self.app.care.path,clock=lambda:fixed+4)
        self.assertEqual(restored.due(),[])

    def test_reminder_that_was_not_played_is_offered_again_and_then_recorded(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        fixed=datetime(2026,12,10,18,30,12,tzinfo=ZoneInfo('America/Los_Angeles')).timestamp()
        self.app.care.clock=lambda:fixed
        self.assertTrue(self.dashboard('profile',profile={'reminders':[{'at':'18:30','label':'Water the plants'}]},confirmed=True)['ok'])
        self.peer.settimeout(7)
        first=self.next()
        self.assertTrue(first['reminder'])
        self.assertEqual(self.app.care.deliveries[first['id']]['state'],'due')
        # Nothing was played. A minute later the observer offers it again.
        self.app.care.clock=lambda:fixed+61
        again=self.next()
        self.assertEqual(again['id'],first['id'])
        write(self.peer,kind='delivered',id=again['id'],reminder=True)
        self.dashboard('status')
        self.assertEqual(self.app.care.deliveries[first['id']]['state'],'shown')

    def test_slow_camera_cannot_delay_a_spoken_reply(self):
        from services import monitor
        from dashboard import Dashboard
        from unittest.mock import MagicMock
        # Connect a second client to the isolated observer in this test.
        # Simulate a camera driver waiting for the next frame.
        entered=threading.Event()
        unblock=threading.Event()
        stop=threading.Event()
        def blocked_frame():
            entered.set()
            unblock.wait(4)
            return None
        robot=MagicMock()
        robot.media.get_frame_jpeg.side_effect=blocked_frame
        stream=MagicMock()
        stream._asyncio_loop=None
        ui=Dashboard()
        prompt=self.open()
        def feed():
            yield json.dumps({'kind':'incident','state':'checking','id':prompt['incident']})
            ready.set()
            stop.wait(5)
        ready=threading.Event()
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('ZIGGY_READER_FD',None)
            monitor(robot,stream,self.peer,feed(),stop,ui,MagicMock())
        try:
            self.assertTrue(entered.wait(1) and ready.wait(1))
            stream.handler.set_activity_observer.call_args.args[0]('user_speech_started')
            stream.handler.set_transcript_observer.call_args.args[0]('user',"Yes, I'm fine.",True)
            self.peer.settimeout(1.5)
            self.assertEqual(self.next()['state'],'resolved')
            self.assertFalse(unblock.is_set())
        finally:
            stop.set()
            unblock.set()

    def test_translation_is_not_an_all_clear(self):
        prompt=self.open()
        self.speak(prompt,'How do you say in Spanish that I am doing okay?')
        state=self.dashboard('status')['data']['incident']
        self.assertEqual(state['state'],'checking')
        self.speak(prompt,"Yes, I'm okay.")
        self.assertEqual(self.next()['state'],'resolved')

    def test_someone_still_on_the_floor_is_asked_again_after_an_answer(self):
        import safety
        with patch.object(safety,'RECHECKS',(.6,.6)):
            now=time.time()
            # Not a simulated check: those are never followed up.
            self.app.safety.assess(safety.Assessment(verdict='possible',new_event=True,
                                   evidence='Person lying on the floor.'),now-1,now)
            self.assertEqual(self.next()['state'],'checking')
            prompt=self.next()
            self.speak(prompt,"Yes, I'm okay.")
            self.assertEqual(self.next()['state'],'resolved')
            # Two reviews later the person is still down.
            time.sleep(.1)
            controller=self.app.safety
            self.assertTrue(controller.enabled)
            controller.see(time.time(),'down','floor')
            event=self.next()
            self.assertEqual((event['state'],event['waiting']),('checking',True))
            self.assertNotEqual(event['id'],prompt['incident'])
            again=self.next()
            self.assertEqual((again['text'],again['incident']),(safety.FLOOR_RECHECK,event['id']))
            time.sleep(.1)  # a reply cannot begin before its question
            self.speak(again,"I'm fine.")
            self.assertEqual(self.next()['state'],'resolved')

    def test_unknown_does_not_clear(self):
        prompt=self.open()
        self.speak(prompt,'I think you will be okay')
        time.sleep(.2)
        self.assertEqual(self.app.safety.snapshot()['incident']['state'],'checking')

    def test_safety_prompts_use_the_saved_language(self):
        prompt=self.open()
        self.assertEqual((prompt['text'],prompt['locale']),('Are you okay?','en_US'))
        self.speak(prompt,"I'm alright.")
        self.assertEqual(self.next()['state'],'resolved')
        for locale,question,alert in (('hi_IN','क्या आप ठीक हैं?','फ़ोन नहीं'),('es_ES','¿Estás bien?','ninguna llamada')):
            self.assertTrue(self.dashboard('profile',profile={'reminder_locale':locale},confirmed=True)['ok'])
            prompt=self.open()
            self.assertEqual((prompt['text'],prompt['locale']),(question,locale))
            now=time.time()
            write(self.peer,kind='spoken',incident=None,text='I need help.',start=now-.05,end=now)
            self.assertEqual(self.next()['state'],'alert')
            spoken=self.next()
            self.assertEqual(spoken['locale'],locale)
            self.assertIn(alert,spoken['text'])
            self.assertTrue(self.dashboard('okay',incident_id=prompt['incident'])['ok'])
            self.assertEqual(self.next()['state'],'resolved')

    def schedule_plants(self):
        """Save a 6:30 pm reminder with the schedule clock one minute before it."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        before=datetime(2026,12,10,18,29,0,tzinfo=ZoneInfo('America/Los_Angeles')).timestamp()
        self.app.care.clock=lambda:before
        self.assertTrue(self.dashboard('profile',profile={'reminders':[{'at':'18:30','label':'Water the plants'}]},confirmed=True)['ok'])
        return before

    def test_reminder_is_spoken_while_an_alert_waits_for_someone_to_answer(self):
        before=self.schedule_plants()
        now=time.time()
        write(self.peer,kind='spoken',incident=None,text='I need help.',start=now-.2,end=now)
        event=self.next()
        self.assertEqual((event['state'],event['waiting']),('alert',True))
        alert=self.next()
        self.assertIn('No call',alert['text'])
        write(self.peer,kind='delivered',id=alert['id'],incident=alert['incident'])
        # The alert has been spoken. It stays open but is no longer mid-question.
        event=self.next()
        self.assertEqual((event['state'],event['id'],event['waiting']),('alert',alert['incident'],False))
        self.app.care.clock=lambda:before+72
        self.peer.settimeout(7)
        reminder=self.next()
        self.assertTrue(reminder['reminder'])
        self.assertIn('Water the plants',reminder['text'])
        self.assertEqual(self.app.safety.snapshot()['incident']['state'],'alert')

    def test_reminder_due_during_a_safety_question_is_caught_up_afterwards(self):
        before=self.schedule_plants()
        prompt=self.open()
        time.sleep(5.5)
        # It comes due, and 90 seconds pass, while the question is still open.
        self.app.care.clock=lambda:before+150
        time.sleep(5.5)
        self.assertEqual(self.dashboard('status')['data']['incident']['state'],'checking')
        self.speak(prompt,"Yes, I'm okay.")
        self.assertEqual(self.next()['state'],'resolved')
        self.peer.settimeout(7)
        reminder=self.next()
        self.assertTrue(reminder['reminder'])
        self.assertIn('Water the plants',reminder['text'])


class ReminderPriority(unittest.TestCase):
    def play(self,blocked):
        import asyncio
        from types import SimpleNamespace
        from services import announce
        done=asyncio.Event()
        done.set()
        handler=SimpleNamespace(playback_epoch=1,playback_pending_frames=0,playback_until=0,
                                playback_frame_epochs={},_response_done_event=done)
        async def run():
            handler.output_queue=asyncio.Queue()
            job=asyncio.ensure_future(announce(handler,dict(reminder=True),b'\0\0'*160,blocked))
            done,_=await asyncio.wait([job],timeout=.2)
            if done:
                return job.result(),False
            # The speaker took the samples. Report them as played.
            played=not handler.output_queue.empty()
            handler.playback_pending_frames=0
            return await job,played
        return asyncio.run(run())

    def test_only_a_safety_question_holds_a_reminder_back(self):
        from services import reminder_blocked
        self.assertFalse(reminder_blocked(None,False))
        self.assertTrue(reminder_blocked('incident',True))
        self.assertFalse(reminder_blocked('incident',False))
        self.assertEqual(self.play(lambda:reminder_blocked('incident',True)),(False,False))
        self.assertEqual(self.play(lambda:reminder_blocked('incident',False)),(True,True))


if __name__=='__main__':unittest.main()
