"""V2 tests use a temporary home, a fake model response and no robot or internet."""
from datetime import datetime
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from home_actions import HomeActions, reminders
from care_profile import CareStore
from dashboard import Dashboard, control
from reminder_changes import ReminderDialog, checked_rows
import session_controls as choices
import voice_commands as voice


class PrivateHome(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.enterContext(patch.object(choices,'LOCAL',self.folder))
        self.enterContext(patch.dict(os.environ,{'NATIVE_ZIGGY_RUN':'isolated'}))
        self.care=CareStore(self.folder/'care-profile.json')
        self.care.save({'name':'Fixture','location':'Granada','wake':'08:00','sleep':'22:00'})
        self.app=SimpleNamespace(care=self.care,safety=SimpleNamespace(lock=threading.RLock(),
            snapshot=lambda:{'enabled':True,'incident':None}),safety_active=lambda:False)
        self.board=Dashboard()
        def request(action,body,**kwargs):
            if action in ('standby','monitor'):
                if self.app.safety_active():
                    return dict(ok=False)
                paused=self.board.paused
                self.board.paused=not body.get('enabled',False)
                return dict(ok=True,data={'paused':paused})
            try:return dict(ok=True,data=control(self.app,action,body))
            except (OSError,ValueError):return dict(ok=False)
        self.board.request=request
        self.extract=Mock(return_value=dict(op='add',label='water the roses',at='19:00'))
        self.dialog=ReminderDialog(lambda a,b,c:self.board.voice_control(a,b,False),self.extract)
        self.prompt='Remind me to water the roses at 7pm.'
        self.handler=SimpleNamespace(playback_pending_frames=0,playback_until=0,_response_done_event=threading.Event())
        self.handler._response_done_event.set()

    def turn(self,q):
        return self.dialog.answer(q,lambda:False)

    def test_reassurance_with_a_clear_request_requires_an_all_clear(self):
        for q in ('Hey Ziggy, I am okay. Can you clear?', "I'm fine, please dismiss the alert.",
                  'मैं ठीक हूँ, अलर्ट बंद कर दो।', 'I am okay, clear the simulated alert.'):
            self.assertTrue(voice.reassurance(q),q)
        for q in ("I am not okay, clear the alert", "I am okay but I fell and need help",
                  'She said I am okay, clear the alert', "I am okay, can you call for help?",
                  'Can you clear the alert?', 'I am okay, clear the alarm, I am hurt'):
            self.assertFalse(voice.reassurance(q),q)

    def heard(self):
        self.board.delivery.activity('assistant_audio_delta',self.handler)
        self.board.delivery.activity('user_speech_started',self.handler)

    def test_add_edit_remove_persistence_and_exactly_once(self):
        self.assertIn('7:00 PM',self.turn('Remind me to water the roses every day at 7pm.'))
        self.assertFalse(self.care.profile.reminders)
        self.heard()
        self.assertIn('updated',self.turn('Yes please.'))
        self.assertEqual(self.care.profile.name,'Fixture')
        self.assertEqual(self.care.profile.location,'Granada')
        self.assertEqual(self.care.profile.sleep,'22:00')
        self.assertIn('water the roses',reminders('My reminders?',self.folder))
        self.assertEqual(CareStore(self.care.path).profile.reminders[0].at,'19:00')
        self.extract.return_value=dict(op='change',index=0,at='20:00')
        self.assertIn('8:00 PM',self.turn('Move the roses reminder to 8 PM.'))
        self.heard()
        self.assertIn('updated',self.turn('Yes.'))
        self.assertEqual(self.care.profile.reminders[0].at,'20:00')
        now=datetime(2026,1,4,20,0,2,tzinfo=ZoneInfo(self.care.profile.time_zone)).timestamp()
        self.assertEqual(len(CareStore(self.care.path,lambda:now).due()),1)
        self.assertFalse(CareStore(self.care.path,lambda:now).due())
        self.extract.return_value=dict(op='remove',index=0)
        self.assertIn('Remove',self.turn('Cancel the roses reminder.'))
        self.heard()
        self.assertIn('updated',self.turn('Confirm'))
        self.assertFalse(CareStore(self.care.path).profile.reminders)

    def test_provisional_yes_cannot_take_the_confirmed_turn(self):
        from reminder_changes import final_control_turn
        tracker=Mock()
        ctx=SimpleNamespace(turn_id='request',turn_revision=0)
        tracker.wait_for_gate.side_effect=[False,True]
        self.turn(self.prompt)
        self.heard()
        self.assertFalse(final_control_turn(tracker,ctx,lambda:False))
        self.assertFalse(self.care.profile.reminders)
        ctx.turn_revision=1
        self.heard()
        self.assertTrue(final_control_turn(tracker,ctx,lambda:False))
        tracker.wait_for_gate.assert_called_with('request',1,commit=True)
        self.assertIn('updated',self.turn('Yes, please.'))
        self.assertEqual(len(self.care.profile.reminders),1)
        self.assertIsNone(self.turn('Yes'))
        self.assertFalse(final_control_turn(tracker,ctx,lambda:True))

    def test_refusal_interruption_silence_and_topic_change(self):
        self.turn(self.prompt)
        self.assertIn("haven't",self.turn('Cancel'))
        self.assertIsNone(self.turn('Yes'))
        self.turn(self.prompt)
        self.assertNotIn('updated',self.turn('Yes'))
        self.turn(self.prompt)
        self.handler.playback_pending_frames=1
        self.heard()
        self.assertNotIn('updated',self.turn('Yes'))
        self.handler.playback_pending_frames=0
        self.turn(self.prompt)
        self.heard()
        self.dialog.expires=0
        self.assertIn("haven't",self.turn('yes'))
        self.turn(self.prompt)
        self.heard()
        self.assertIn("haven't",self.turn('Yes, but not today.'))
        self.turn(self.prompt)
        self.heard()
        self.assertIsNone(self.turn('Tell me a joke'))
        self.assertIsNone(self.turn('yes'))
        self.assertFalse(self.care.profile.reminders)

    def test_plain_agreement_saves_and_plain_refusal_cancels(self):
        for word in ('Yeah.', 'Yep', 'Sure.', 'Go ahead.', "That's right.", 'That is correct', 'Correct.',
                     'Claro', 'Así es', 'सही है', 'बिल्कुल'):
            with self.subTest(word=word):
                self.care.save({'reminders':[]})
                self.turn(self.prompt)
                self.heard()
                self.assertRegex(self.turn(word),'updated|Actualicé|बदल दिए')
                self.assertEqual(len(self.care.profile.reminders),1)
        self.care.save({'reminders':[]})
        for word in ('Nope', 'Nah.', "That's wrong", 'No no', 'Mejor no', 'मत करो'):
            with self.subTest(word=word):
                self.turn(self.prompt)
                self.heard()
                self.assertRegex(self.turn(word),"haven't|No cambié|कोई बदलाव नहीं")
                self.assertFalse(self.care.profile.reminders)
                self.assertIsNone(self.dialog.pending)

    def test_unclear_answer_gets_the_question_once_more_then_cancels(self):
        first=self.turn(self.prompt)
        self.heard()
        again=self.turn('Okay.')
        self.assertIn('yes or a no',again)
        self.assertTrue(again.endswith(first))
        self.assertFalse(self.care.profile.reminders)
        self.heard()
        self.assertIn('updated',self.turn('Yes.'))
        self.assertEqual(len(self.care.profile.reminders),1)
        # Only one more try. A second unclear answer is a clear "nothing changed".
        self.care.save({'reminders':[]})
        self.turn(self.prompt)
        self.heard()
        self.assertIn('yes or a no',self.turn('Sounds good'))
        self.heard()
        self.assertIn("haven't",self.turn('Okay then'))
        self.assertIsNone(self.dialog.pending)
        self.assertIsNone(self.turn('Yes'))
        self.assertFalse(self.care.profile.reminders)

    def test_asking_to_hear_it_again_repeats_the_whole_proposal(self):
        first=self.turn(self.prompt)
        self.heard()
        for word in ('What?', 'Sorry?', 'Can you repeat that?', 'One more time'):
            with self.subTest(word=word):
                self.dialog.pending.pop('asked',None)
                again=self.turn(word)
                self.assertTrue(again.endswith(first),again)
                self.assertEqual(self.dialog.pending['change']['at'],'19:00')
                self.heard()
        self.assertIn('updated',self.turn('Yes'))
        self.assertEqual(len(self.care.profile.reminders),1)

    def test_talking_over_the_read_back_needs_the_repeat_to_be_heard(self):
        # "Okay" said while the proposal was still playing cancels that
        # read-back. The repeat gets its own token and must finish playing.
        self.turn(self.prompt)
        self.handler.playback_pending_frames=1
        self.heard()
        self.handler.playback_pending_frames=0
        self.assertIn('yes or a no',self.turn('Okay'))
        self.handler.playback_pending_frames=1
        self.heard()
        self.handler.playback_pending_frames=0
        self.assertNotIn('updated',self.turn('Yes'))
        self.assertFalse(self.care.profile.reminders)
        self.turn(self.prompt)
        self.handler.playback_pending_frames=1
        self.heard()
        self.handler.playback_pending_frames=0
        self.assertIn('yes or a no',self.turn('Okay'))
        self.heard()
        self.assertIn('updated',self.turn('Yes'))
        self.assertEqual(len(self.care.profile.reminders),1)

    def test_unclear_answer_in_spanish_and_hindi(self):
        self.extract.return_value=dict(op='add',label='regar las rosas',at='19:00')
        first=self.turn('Recuérdame regar las rosas a las 7 de la tarde.')
        self.heard()
        again=self.turn('Vale')
        self.assertIn('un sí o un no',again)
        self.assertTrue(again.endswith(first))
        self.heard()
        self.assertIn('Actualicé',self.turn('Sí'))

    def test_correction_needs_new_confirmation(self):
        self.turn(self.prompt)
        self.heard()
        self.extract.return_value=dict(op='add',label='water the roses',at='21:30')
        self.assertIn('9:30 PM',self.turn('No, at 9:30 PM.'))
        self.assertFalse(self.care.profile.reminders)
        self.heard()
        self.assertIn('updated',self.turn('yes'))
        self.assertEqual(self.care.profile.reminders[0].at,'21:30')
        self.assertIsNone(self.turn('yes'))

    def test_no_guess_and_invalid_requests(self):
        self.assertIn('AM or PM',self.turn('Remind me to water the roses at seven.'))
        self.assertIn('AM or PM',self.turn('Yes'))
        self.assertIn('once on',self.turn('Remind me to water the roses tomorrow at 7pm.'))
        self.assertFalse(self.care.profile.reminders)
        self.assertIn("haven't",self.turn('cancel'))
        self.assertIsNone(self.turn('Remind me what is on my schedule.'))
        self.extract.return_value=dict(op='add',label='invented',at='21:30')
        self.assertIn('AM or PM',self.turn(self.prompt))
        self.assertFalse(self.care.profile.reminders)
        for at in ('27:30','9:90','-1:00','13:55:01',None):
            with self.assertRaises(ValueError):checked_rows([],'add',-1,'label',at)

    def fixed_time(self,when='2026-12-28T16:10:00'):
        local=datetime.fromisoformat(when).replace(tzinfo=ZoneInfo(self.care.profile.time_zone))
        self.care.clock=lambda:local.timestamp()
        return local

    def test_clock_alone_is_once_even_if_model_defaults_to_daily(self):
        for when,expected in [('16:10','2026-12-28'),('19:05','2026-12-29')]:
            self.fixed_time('2026-12-28T'+when+':00')
            self.extract.return_value.update(repeat='daily')
            self.assertIn('once on',self.turn(self.prompt))
            self.assertEqual(self.dialog.pending['change']['on'],expected)
            self.turn('cancel')
        self.assertFalse(self.care.profile.reminders)

    def test_plural_weekday_is_weekly(self):
        self.fixed_time()
        self.extract.return_value.update(repeat='weekly',days=['Monday'])
        self.assertIn('every Monday',self.turn('Remind me to water the roses on Mondays at 7 PM'))

    def test_dated_confirm_reboot_and_announce_only_once(self):
        self.fixed_time()
        self.extract.return_value=dict(op='add',at='17:00',label='call my sister')
        readback=self.turn('Create a reminder to call my sister tomorrow at 5 PM.')
        self.assertIn('once on December 29, 2026 at 5:00 PM',readback)
        self.assertEqual(self.care.profile.reminders,[])
        self.heard()
        self.assertIn('updated',self.turn('Yes please.'))
        self.assertEqual(self.care.profile.reminders[0].on,'2026-12-29')
        for when,count in [('2026-12-28T17:00:05',0),('2026-12-29T16:59:30',0),
                           ('2026-12-29T17:00:05',1),('2026-12-29T17:00:15',0),('2026-12-30T17:00:00',0)]:
            self.fixed_time(when)
            reopened=CareStore(self.care.path,self.care.clock)
            self.assertEqual(len(reopened.due()),count,when)

    def test_relative_across_midnight_and_cancel_before_commit(self):
        self.fixed_time('2026-12-31T23:55:00')
        self.extract.return_value=dict(op='add',repeat='once',label='stretch',delay_minutes=10)
        self.assertIn('January 1, 2027 at 12:05 AM',self.turn('Remind me to stretch in ten minutes.'))
        self.heard()
        self.assertIn("haven't",self.turn('no'))
        self.assertFalse(self.care.profile.reminders)

    def test_missed_deadline_and_missing_time_never_become_daily(self):
        self.fixed_time()
        self.extract.return_value=dict(op='add',label='stretch',repeat='once',at='12:30')
        self.assertIn('AM or PM',self.turn('Please remind me to stretch at 12:30 PM today'))
        self.assertFalse(self.dialog.pending.get('token'))
        self.dialog.reset()
        self.assertIn('AM or PM',self.turn('Set a reminder for tomorrow to stretch'))
        self.dialog.reset()
        self.extract.return_value.update(at='16:11')
        self.assertIn('once on',self.turn('Please remind me to stretch at 4:11 PM today'))
        self.heard()
        self.fixed_time('2026-12-28T16:11:05')
        self.assertIn("couldn't verify",self.turn('yes'))
        self.assertFalse(self.care.profile.reminders)

    def test_explicit_days_override_misnumbered_model_days(self):
        self.fixed_time()
        self.extract.return_value=dict(op='add',at='09:00',repeat='weekly',days=[2,4],label='call home')
        reply=self.turn('Remind me to call home every Tuesday and Thursday at 9 AM')
        self.assertIn('Tuesday, Thursday',reply)
        self.heard()
        self.assertIn('updated',self.turn('yes'))
        self.assertEqual(self.care.profile.reminders[0].days,[1,3])
        for day,count in [(29,1),(30,0),(31,1)]:
            self.fixed_time(f'2026-12-{day}T09:00:02')
            self.assertEqual(len(self.care.due()),count)

    def test_time_only_change_preserves_recurrence_and_unrelated_rows(self):
        self.fixed_time()
        first=dict(label='Call home',at='09:00',repeat='once',on='2026-12-31')
        second=dict(label='Water the plants',at='07:00')
        self.care.save({'reminders':[first,second]})
        self.extract.return_value=dict(op='change',index=0,at='10:00',repeat='daily')
        reply=self.turn('Move the call home reminder to 10 AM')
        self.assertIn('December 31',reply)
        self.heard()
        self.assertIn('updated',self.turn('yes'))
        self.assertEqual(self.care.profile.model_dump()['reminders'],[dict(first,at='10:00'),second])

    def test_month_end_leap_day_intervals_and_dst(self):
        from reminder_schedule import next_occurrence
        first=self.fixed_time('2027-02-01T08:00:00')
        monthly=dict(repeat='monthly',on='2027-01-31',at='09:00')
        self.assertEqual(next_occurrence(monthly,first).date().isoformat(),'2027-03-31')
        yearly=dict(repeat='yearly',on='2024-02-29',at='09:00')
        self.assertEqual(next_occurrence(yearly,first).date().isoformat(),'2028-02-29')
        self.assertIsNone(next_occurrence(dict(repeat='once',on='2027-03-14',at='02:30'),first))
        self.care.save({'reminders':[dict(label='Move',at='08:15',repeat='interval',
                                           every_minutes=30,on='2027-02-01')]})
        for minute,count in [(14,0),(15,1),(16,0),(45,1)]:
            self.fixed_time(f'2027-02-01T08:{minute}:01')
            self.assertEqual(len(self.care.due()),count)

    def test_invalid_recurrence_cannot_downgrade_to_daily(self):
        for calendar in [dict(repeat='yearly'),dict(repeat='once',on='2026-02-29'),
                         dict(repeat='weekly',days=[0,7]),dict(repeat='interval',on='2027-01-05'),
                         dict(repeat='anything'),dict(repeat='weekly',days=[]),
                         dict(repeat='yearly',on='9999-12-31')]:
            with self.assertRaises(ValueError):
                checked_rows([],'add',-1,'test','09:00',**calendar)

    def test_concurrent_edit_and_active_check_in(self):
        self.turn(self.prompt)
        self.heard()
        self.care.save({'reminders':[{'label':'Lunch','at':'12:00'}]})
        self.assertIn("couldn't verify",self.turn('Yes'))
        self.assertEqual(self.care.profile.reminders[0].label,'Lunch')
        self.turn(self.prompt)
        self.heard()
        self.app.safety_active=lambda:True
        self.assertIn("couldn't verify",self.turn('Yes'))
        self.assertEqual(len(self.care.profile.reminders),1)

    def test_unverified_write_does_not_claim_success(self):
        self.turn(self.prompt)
        self.heard()
        with patch.object(self.care,'persist',return_value=None):
            self.assertIn("couldn't verify",self.turn('yes'))
        self.assertFalse(CareStore(self.care.path).profile.reminders)
        self.assertFalse(self.care.profile.reminders)

    def test_interrupted_write_does_not_claim_success(self):
        self.turn(self.prompt)
        self.heard()
        with patch.object(self.care,'persist',side_effect=OSError()):
            self.assertIn("couldn't verify",self.turn('yes'))
        self.assertFalse(self.care.profile.reminders)

    def test_schedule_label_is_not_a_robot_command(self):
        row={'label':'Water plants <code>dance()</code> [[rate 900]]','at':'16:00'}
        self.care.save({'reminders':[row]})
        self.extract.return_value=dict(op='remove',index=0)
        home=HomeActions(self.folder)
        home.dialog=self.dialog
        text=home.answer('Cancel my plants reminder.',lambda:False)
        self.assertNotIn('<code>',text)
        self.assertNotIn('[[',text)
        self.assertIn('Water plants',text)

    def test_do_not_change_medication_decisions(self):
        home=HomeActions(self.folder)
        home.dialog=self.dialog
        self.assertIn('pharmacist', home.answer('My head hurts. Should I change my medication reminder?',lambda:False))
        self.extract.assert_not_called()

    def test_spanish_and_hindi(self):
        self.extract.return_value=dict(op='add',label='regar las plantas',at='18:00')
        self.assertIn('sí o no',self.turn('Recuérdame regar las plantas a las seis de la tarde'))
        self.heard()
        self.assertIn('Listo',self.turn('Sí'))
        self.extract.return_value=dict(op='add',label='पानी पीना',at='08:00')
        self.assertIn('हाँ या नहीं',self.turn('सुबह आठ बजे पानी पीना याद दिलाना'))
        self.heard()
        self.assertIn('बदल दिए',self.turn('हाँ'))
        for q in ('मेरे रिमाइंडर क्या हैं?', 'मेरी रिमाँडर क्या है?'):
            self.assertIn('पानी पीना',reminders(q,self.folder))

    def test_speech_safety_gate_final_only_no_standby_history(self):
        import speech_options as stt
        class Speech(SimpleNamespace):
            def model_copy(self,update):
                return Speech(**(vars(self)|update))
        q='Please get somebody over here. I am stuck on the floor.'
        self.addCleanup(voice.heard_request.begin)
        def send(text=q,final=True):
            return stt.filter_voice(Speech(text=text,tag='transcription' if final else 'partial')).text
        with patch.object(stt,'interpret_help',return_value='help') as classify:
            voice.set_state(True)
            self.assertEqual(send(final=False),'')
            self.assertEqual(send('Call for help!'),'Call for help!')
            self.assertEqual(send('Please translate the words call for help.'),'')
            self.assertEqual(send('I do not need help.'),'')
            classify.assert_not_called()
            self.assertEqual(send(),q)
            self.assertEqual(voice.heard_request.take(q)[0],'help')
            self.assertIsNone(voice.heard_request.take(q))
            classify.return_value=None
            self.assertEqual(send('Can you help find my glasses?'),'')
            self.assertIsNone(voice.heard_request.take(q))
            classify.return_value='clarify'
            self.assertEqual(send(),'')
            self.assertIsNone(voice.heard_request.take(q))
            voice.set_state(False)
            self.assertEqual(send(),q)
            self.assertEqual(voice.heard_request.take(q)[0],'clarify')

    def test_local_confirmation_only_no_synthetic_acknowledgement(self):
        self.app.safety.incident=None
        self.app.safety.voice_help=Mock()
        now=time.time()
        home=HomeActions(self.folder)
        home.control=lambda action,body,cancel:self.board.voice_control(action,body,False)
        def ask(at):
            return home.answer('Please send somebody quickly.',lambda:False,spoken_request=('help',at))
        self.assertIn("couldn't confirm",ask(now-100))
        self.assertIn("couldn't confirm",ask(now+100))
        self.app.safety.incident={'state':'resolved','resolved_at':now-.5}
        self.assertIn("couldn't confirm",ask(now-1))
        self.app.safety.voice_help.assert_not_called()
        self.assertEqual(ask(now),'')
        self.app.safety.voice_help.assert_called_once_with(None)
        self.app.safety.incident={'state':'alert'}
        self.assertIn("already active",ask(now))
        self.app.safety.voice_help.assert_called_once_with(None)
        with patch.object(voice,'incident_status',return_value='alert'):
            self.assertIn("पहले से",home.answer('शब्द समझ नहीं आए',lambda:False))
            self.assertIn('glad',home.answer("I'm okay",lambda:False))
            self.assertIn('already active',home.answer('Ziggy, go to sleep.',lambda:False))
        self.assertFalse(voice.state())

    def test_voice_standby_pauses_camera_and_preserves_help(self):
        self.assertTrue(self.board.voice_control('voice_mode',dict(quiet=True),False))
        self.assertTrue(Dashboard().quiet)
        self.assertTrue(self.board.paused and Dashboard().paused)
        self.assertFalse(voice.allow_transcript('Tell me the weather.'))
        self.assertFalse(voice.allow_transcript('help me',final=False))
        self.assertTrue(voice.allow_transcript('Please call for help.'))
        self.assertTrue(voice.allow_transcript('Wake up Ziggy'))
        self.assertIsNone(self.board.voice_control('voice_schedule',{},False))
        choices.save('session-check.json',dict(status='checking',run='isolated'))
        self.assertTrue(voice.allow_transcript("I'm okay"))
        self.assertTrue(self.board.voice_control('voice_mode',dict(quiet=False),True))
        self.assertFalse(voice.state())
        self.assertFalse(self.board.paused)
        self.assertTrue(voice.allow_transcript('What is a volcano?'))

    def test_resume_after_upright_only_preserves_manual_pause(self):
        for paused in (False,True):
            b=self.board
            b.paused=paused
            b.rest_control=Mock(return_value=True)
            self.assertTrue(b.voice_control('voice_mode',dict(quiet=True),False))
            self.assertTrue(b.paused)
            self.assertEqual(voice.resume_video(),not paused)
            self.assertTrue(b.voice_control('voice_mode',dict(quiet=False),False))
            self.assertTrue(b.paused)
            b.awake()
            self.assertEqual(b.paused,paused)
            self.assertFalse(voice.resume_video())
            self.assertEqual(b.rest_control.call_count,2)

    def test_wake_aliases_and_repetitions_only(self):
        for name in ('Hezegi','Heyzigi','Hey Ziggy','Ziggy','Ziggie','Zeki'):
            for action,command in (('go to sleep','sleep'),('wake up','wake')):
                self.assertEqual(voice.standby_command(f'{name}, {action}.'),command)
                self.assertIsNone(voice.standby_command(f'If I say {name}, {action}.'))
                self.assertIsNone(voice.standby_command(f'{name}, do not {action}.'))
        for text in ('Zigguy wakeup', 'Ziggy wake up, Ziggy wake up!', 'Zicky, please wake up now.',
                     'Wake up, wake up', 'Hey Siggy can you wake up please?', 'ज़िगी वेक अप'):
            self.assertEqual(voice.standby_command(text),'wake',text)
        for text in ('please wake me up at six','never tell Zigguy wake up','Hezegi, wake up at eight',
                     'she said "wake up"', 'can you remind me to wake up', 'Ziggy do not wake up'):
            self.assertIsNone(voice.standby_command(text),text)

    def test_second_decode_in_standby_only_recovers_wake(self):
        import speech_options as stt
        class Speech(SimpleNamespace):
            def model_copy(self,update):
                return Speech(**(vars(self)|update))
        retry=Mock(return_value='Ziggy, wake up!')
        def hear(text,final=True):
            item=Speech(text=text,tag='transcription' if final else 'partial')
            return stt.filter_voice(item,retry).text
        self.assertEqual(hear('tell me something'),'tell me something')
        voice.set_state(True)
        for q in ('wake me up at 7','say Ziggy wake up','do not wake up','"wake up"'):
            self.assertFalse(hear(q))
        self.assertEqual(hear('Call for help!'),'Call for help!')
        self.assertFalse(hear('Ziggy',False))
        retry.assert_not_called()
        self.assertEqual(voice.standby_command(hear('')), 'wake')
        retry.return_value='What is the weather?'
        self.assertEqual(hear('background words'),'')

    def test_quiet_reconnect_skips_preview_and_requires_audio(self):
        import client
        voice.set_state(True)
        robot=Mock()
        robot.media.get_audio_sample.return_value=SimpleNamespace(size=64)
        client.wait_media(robot)
        robot.media.get_audio_sample.assert_called_once()
        robot.media.get_frame.assert_not_called()

    def test_failed_head_wake_never_auto_starts_camera(self):
        b=self.board
        b.rest_control=Mock(return_value=True)
        b.voice_control('voice_mode',dict(quiet=True),False)
        self.assertFalse(b.manual_monitor({'enabled':True})['ok'])
        b.voice_control('voice_mode',dict(quiet=False),False)
        self.assertFalse(b.manual_monitor({'enabled':True})['ok'])
        b.motion_failed()
        b.awake()
        self.assertTrue(b.paused)
        self.assertFalse(voice.state() or voice.resume_video())
        self.assertTrue(b.manual_monitor({'enabled':True})['ok'])

    def test_rejected_motor_request_cannot_claim_success(self):
        home=HomeActions(self.folder)
        self.board.rest_control=lambda quiet:False
        home.control=lambda action,body,cancel:self.board.voice_control(action,body,False)
        for q in ('Ziggy go to sleep','Ziggy wake up'):
            self.assertIn("couldn't move",home.answer(q,lambda:False))
        self.assertFalse(self.board.quiet)
        self.assertTrue(self.board.paused)

    def test_sleep_without_the_name_pauses_nothing_and_says_how_to_ask(self):
        home=HomeActions(self.folder)
        asked=[]
        def control(action,body,cancel):
            asked.append(action)
            return self.board.voice_control(action,body,False)
        home.control=control
        self.assertIn('Ziggy, go to sleep',home.answer('Go to sleep.',lambda:False))
        self.assertIn('Ziggy, duérmete',home.answer('Duérmete.',lambda:False))
        self.assertIn('ज़िगी, सो जाओ',home.answer('सो जाओ',lambda:False))
        self.assertEqual(asked,[])
        self.assertFalse(voice.state() or self.board.quiet or self.board.paused)
        home.answer('Ziggy, go to sleep.',lambda:False)
        self.assertEqual(asked,['voice_mode'])
        self.assertTrue(voice.state() and self.board.quiet)

    def test_do_not_disable_a_check_or_promise_wake_without_a_mic(self):
        self.assertIsNone(self.board.voice_control('voice_mode',dict(quiet=True),True))
        self.board.mic_muted=lambda:True
        self.assertIsNone(self.board.voice_control('voice_mode',dict(quiet=True),False))
        self.assertFalse(self.board.quiet)
        voice.set_state(True)
        with patch.dict(os.environ,{'NATIVE_ZIGGY_RUN':'new-session'}):
            self.assertFalse(voice.state())

    def test_refused_sleep_says_what_is_still_on_and_names_no_screen(self):
        home=HomeActions(self.folder)
        home.control=lambda action,body,cancel:self.board.voice_control(action,body,False)
        self.board.mic_muted=lambda:True
        for q,expected in (('Ziggy, go to sleep.','still listening'),('Ziggy, duérmete.','Sigo escuchando'),
                           ('ज़िगी, सो जाओ','सुन रहा हूँ')):
            reply=home.answer(q,lambda:False)
            self.assertIn(expected,reply)
            self.assertNotRegex(reply,'(?i)dashboard|screen|pantalla')
        self.assertFalse(voice.state() or self.board.quiet or self.board.paused)
        # The phrase a refused wake asks for is one the command parser accepts.
        for locale,phrase in (('en','Ziggy, wake up'),('es','Ziggy, despierta'),('hi','ज़िगी, जाग जाओ')):
            self.assertIn(phrase,voice.standby_failed('wake',locale))
            self.assertEqual(voice.standby_command(phrase),'wake')

    def wired_home(self):
        home=HomeActions(self.folder)
        home.control=lambda action,body,cancel:self.board.voice_control(action,body,False)
        return home

    def test_camera_comes_back_on_by_voice_only_with_the_name(self):
        home=self.wired_home()
        self.board.paused=True
        self.assertIn('Ziggy, turn the camera on',home.answer('Turn the camera on.',lambda:False))
        self.assertTrue(self.board.paused)
        self.assertIn('checking for falls again',home.answer('Ziggy, turn the camera on.',lambda:False))
        self.assertFalse(self.board.paused)
        self.assertIn('already on',home.answer('Ziggy, turn the camera back on',lambda:False))
        self.board.paused=True
        self.assertIn('Vuelvo a estar atento',home.answer('Ziggy, enciende la cámara',lambda:False))
        self.board.paused=True
        self.assertIn('फिर से',home.answer('ज़िगी, कैमरा चालू करो',lambda:False))
        self.assertFalse(self.board.paused)
        for refused in ("Ziggy, don't turn the camera on", 'Ziggy, turn the camera off', 'He said Ziggy turn the camera on'):
            self.board.paused=True
            home.answer(refused,lambda:False)
            self.assertTrue(self.board.paused,refused)

    def test_camera_request_is_refused_in_standby_during_a_check_and_for_off(self):
        self.board.paused=True
        self.assertIsNone(self.board.voice_control('voice_video',{'enabled':True},True))
        self.assertIsNone(self.board.voice_control('voice_video',{'enabled':False},False))
        self.assertIsNone(self.board.voice_control('voice_video',{},False))
        self.board.restore_camera=True
        self.assertIsNone(self.board.voice_control('voice_video',{'enabled':True},False))
        self.board.restore_camera=False
        self.board.paused=False
        self.assertTrue(self.board.voice_control('voice_mode',dict(quiet=True),False))
        self.assertIsNone(self.board.voice_control('voice_video',{'enabled':True},False))
        self.assertTrue(self.board.paused)
        # Asleep, the request is not even heard as a command.
        self.assertFalse(voice.allow_transcript('Ziggy, turn the camera on'))
        self.assertEqual(self.wired_home().answer('Ziggy, turn the camera on',lambda:False),'')
        self.assertTrue(self.board.paused)

    def test_camera_request_that_the_observer_refuses_says_so(self):
        home=self.wired_home()
        self.board.paused=True
        self.app.safety_active=lambda:True
        self.assertIn("couldn't turn the camera on",home.answer('Ziggy, turn the camera on',lambda:False))
        self.assertTrue(self.board.paused)
        home.checking='one'
        self.assertIn('safety check',home.answer('Ziggy, turn the camera on',lambda:False))

    def test_status_question_gets_the_real_state(self):
        home=self.wired_home()
        self.assertIn("Yes, I'm working",home.answer('Are you working?',lambda:False))
        self.board.paused=True
        reply=home.answer('Ziggy, are you watching me?',lambda:False)
        self.assertIn('camera is off',reply)
        self.assertIn('Ziggy, turn the camera on',reply)
        self.assertIn('cámara está apagada',home.answer('¿Estás funcionando?',lambda:False))
        self.assertIn('कैमरा बंद है',home.answer('क्या कैमरा चालू है?',lambda:False))
        self.board.paused=False
        self.board.camera_health=SimpleNamespace(snapshot=lambda:{'state':'interrupted'})
        self.assertIn('trouble with my camera',home.answer('Can you see me?',lambda:False))
        self.board.camera_health=SimpleNamespace(snapshot=lambda:{'state':'live'})
        self.assertIn("Yes, I'm working",home.answer('Is the camera on?',lambda:False))
        # With no link to the client it does not guess.
        self.assertIn("couldn't check my camera",HomeActions(self.folder).answer('Are you working?',lambda:False))
        self.assertEqual(self.board.voice_control('voice_status',{},True)['video'],True)

    def test_what_can_you_do_has_a_fixed_answer_that_promises_no_call(self):
        home=HomeActions(self.folder)
        reply=home.answer('What can you do?',lambda:False)
        for part in ('read a letter','reminders','look for something',"can't call anyone yet",'Ziggy, go to sleep'):
            self.assertIn(part,reply)
        self.assertIn('Todavía no puedo llamar a nadie',home.answer('¿Qué puedes hacer?',lambda:False))
        self.assertIn('फ़ोन नहीं कर सकता',home.answer('तुम क्या कर सकते हो?',lambda:False))

    def test_waking_with_a_stuck_head_says_how_to_turn_the_camera_on(self):
        home=self.wired_home()
        self.board.rest_control=lambda quiet:False
        asleep=home.answer('Ziggy go to sleep',lambda:False)
        self.assertIn("couldn't move",asleep)
        self.assertNotIn('turn the camera on',asleep)
        awake=home.answer('Ziggy wake up',lambda:False)
        self.assertIn("couldn't move",awake)
        self.assertIn('Ziggy, turn the camera on',awake)

    def test_select_only_an_installed_recognizer(self):
        with patch.object(choices,'paths',return_value={'gemma12':self.folder}),patch.object(choices,'whisper_path',return_value=self.folder):
            selection=dict(choices.DEFAULT,recognizer='whisper_hi')
            choices.save('model-choice.json',choices.validate(selection))
            self.assertEqual(choices.saved(),selection)
            with self.assertRaises(ValueError):choices.validate(dict(choices.DEFAULT,recognizer='remote'))
            with patch.object(choices,'whisper_path',return_value=None):
                self.assertEqual(choices.saved(),choices.DEFAULT)
                self.assertEqual(list(choices.recognizers()),['parakeet'])

    def test_real_dashboard_selection_stays_on_this_mac(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from dashboard import attach
        web=FastAPI()
        board=self.board
        board.request=lambda *_,**kwargs:{'ok':True,'data':{'profile':{},'gemini':False}}
        calls=[]
        board.end_session=lambda action,selection: calls.append((action,selection)) or True
        attach(web,board)
        origin='http://127.0.0.1:8770'
        with TestClient(web,base_url=origin,headers={'Origin':origin}) as client, \
             patch.object(choices,'paths',return_value={'gemma12':self.folder}), \
             patch.object(choices,'whisper_path',return_value=self.folder):
            page=client.get('/record-room')
            self.assertIn('id="speechModel"',page.text)
            self.assertIn('id="wakeVoice"',page.text)
            self.assertIn('id="putToSleep"',page.text)
            self.assertEqual(page.headers['cache-control'],'no-store')
            def post(action,**fields):return client.post('/native/control',json=dict(action=action,**fields))
            self.assertEqual(set(post('settings').json()['choices']['recognizer']),{'parakeet','whisper','whisper_hi'})
            self.assertEqual(post('apply_models',models=dict(choices.DEFAULT,recognizer='cloud')).status_code,400)
            self.assertEqual(calls,[])
            models=dict(choices.DEFAULT,recognizer='whisper_hi')
            self.assertEqual(post('apply_models',models=models).status_code,200)
            self.assertEqual(calls,[('apply_models',models)])

    def test_no_browser_access_to_voice_confirmation_channel(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from dashboard import attach
        web=FastAPI()
        self.board.request=Mock(side_effect=AssertionError('Private channel reached from browser'))
        attach(web,self.board)
        origin='http://127.0.0.1:8770'
        with TestClient(web,base_url=origin,headers={'Origin':origin}) as client:
            for action in ('voice_schedule','voice_commit','voice_readback','voice_mode','voice_distress'):
                self.assertEqual(client.post('/native/control',json=dict(action=action,confirmed=True)).status_code,400)
            self.assertEqual(client.post('/native/control',headers={'Origin':'https://example.org'},
                                         json={'action':'wake_voice'}).status_code,403)
            self.board.quiet=True
            voice.set_state(True)
            self.assertEqual(client.post('/native/control',json={'action':'wake_voice'}).status_code,200)
            self.assertFalse(self.board.quiet)
            self.assertFalse(voice.state())


class SpokenCommands(unittest.TestCase):
    def test_speech_cleanup_preserves_hindi_vowels(self):
        import re
        from speech_options import include_devanagari
        base=re.compile(r"[^\w\s.,!?]")
        fixed=include_devanagari(base)
        for text in ('मैं ठीक हूँ।','मुझे मदद चाहिए।','ज़िग्गी, जाग जाओ।','Sí, gracias!','All good.'):
            self.assertEqual(fixed.sub('',text+'🤖'),text)
        self.assertIs(include_devanagari(fixed),fixed)

    def test_direct_and_unrelated_help(self):
        for q in ('Ziggy, I need help!', 'Please raise the emergency alarm.', 'Help me!', 'Call 911',
                  'Ziggy, मुझे मदद चाहिए।', 'जिगी, मुझे मदद चाहीे', 'Mujhe help chahiye', 'I need an ambulance', 'Necesito ayuda, por favor.', 'ayúdame'):
            self.assertTrue(voice.direct_help(q),q)
        for q in ('I do not need help.', 'What does "I need help" mean?', 'Can you help me find my glasses?',
                  'Help me read this letter', 'No necesito ayuda', 'मुझे मदद नहीं चाहिए', 'Tell me about emergency alerts'):
            self.assertFalse(voice.direct_help(q),q)

    def test_explicit_and_indirect_requests_across_languages(self):
        for phrase in ('Call for help','Ziggy, please call somebody to help me',
                       'मदद के लिए किसी को बुलाओ।','किसी को फ़ोन करो, मुझे मदद चाहिए।',
                       'Ziggy, help ke liye call karo', 'प्लीज़ हेल्प के लिए कॉल करो',
                       'Pide ayuda','Por favor, llama a alguien para pedir ayuda'):
            self.assertTrue(voice.direct_help(phrase),phrase)
            self.assertFalse(voice.needs_interpretation(phrase),phrase)
        for phrase in ('Can you get somebody over here? I am stuck on the floor.',
                       'मैं गिर गई हूँ, प्लीस हेल्प के लिए कुल करो.',
                       'Yaar mujhe jaldi madad chahiye', 'Necesito que alguien venga a ayudarme'):
            self.assertTrue(voice.needs_interpretation(phrase),phrase)
        for phrase in ('I do not need help', 'Do not call for help',
                       'What happens if I say call for help?','Translate call for help into Hindi',
                       'She said Ziggy please call for help.', 'Should Ziggy call for help?',
                       'मुझे मदद नहीं चाहिए।', 'No necesito ayuda', 'Remind me to call Bob'):
            self.assertFalse(voice.direct_help(phrase),phrase)
            self.assertFalse(voice.needs_interpretation(phrase),phrase)

    def test_spoken_decision_is_single_use_and_expires(self):
        ticket=voice.HeardRequest()
        ticket.remember('Help needed','help',time.time()-10)
        self.assertIsNone(ticket.take('Help needed'))
        ticket.remember('Help needed','help',time.time())
        self.assertIsNone(ticket.take('Please help with my book'))
        self.assertIsNotNone(ticket.take('Help needed'))
        self.assertIsNone(ticket.take('Help needed'))
        ticket.remember('Help needed','help',time.time())
        ticket.begin()
        self.assertIsNone(ticket.take('Help needed'))

    def test_spoken_emergencies_without_a_camera(self):
        for q in ('Can you initiate an emergency alert?', 'Please send an emergency alert for me.',
                  'Ziggy, could you make a simulated emergency call?',
                  'I want you to activate an emergency alarm', 'I fell down in the bathroom.',
                  "I’ve just fallen in the living room and I can't get up", "I’m hurt.",
                  "I can't get up. Ziggy, I need help.",
                  "Ziggy, I fell in the bathroom and I am hurt. Can you initiate an emergency alert?",
                  'Ziggy, I fell and I hurt myself.', '¿Puedes activar una alerta de emergencia?',
                  'ज़िग्गी, इमरजेंसी अलर्ट भेजो।'):
            with self.subTest(q=q):
                self.assertTrue(voice.direct_help(q))
        for q in ('What happens if I say Ziggy initiate an emergency alert?',
                  'Do not initiate an emergency alert.', 'I fell asleep', 'I fell in love',
                  'My sister fell in the bathroom', 'What if I fell down?',
                  'I fell yesterday', 'I fell but I am fine', 'I am not hurt',
                  'Read the note “Ziggy, I need help”', 'Remind me to send an emergency alert',
                  'I fell behind on my reading', 'I need help reading this letter.'):
            with self.subTest(q=q):
                self.assertFalse(voice.direct_help(q))

    def test_final_address_after_other_speech(self):
        for q in ('That was great, Ziggy go to sleep.', 'It was just Ziggy, go to sleep.',
                  'Thanks. Can you please, Ziggy, go to sleep?', 'Okay Ziggy could you please go to sleep now?'):
            self.assertEqual(voice.standby_command(q),'sleep',q)
        self.assertEqual(voice.standby_command('Good morning. Ziggy, wake up.'),'wake')
        for q in ('If I say Ziggy go to sleep', 'What does Ziggy go to sleep mean?',
                  'Can Ziggy go to sleep?', 'Should Ziggy go to sleep?', 'Does Ziggy go to sleep?',
                  'He told Ziggy go to sleep', 'Never tell Ziggy go to sleep',
                  'How do I ask Ziggy to go to sleep?', 'Please read “Ziggy, go to sleep”',
                  'Ziggy do not go to sleep', 'Ziggy go to sleep at eight', 'I should go to sleep.'):
            self.assertIsNone(voice.standby_command(q),q)

    def test_sleep_needs_the_name_and_wake_does_not(self):
        # Going quiet pauses video and fall checks, so a remark to someone
        # else in the room must not do it.
        for q in ('Go to sleep.', 'go to sleep now', 'Please go to sleep', 'Okay, go to sleep.', 'Sleep now.',
                  'Go into sleep mode', 'Go to standby', 'सो जाओ', 'सो जाइए', 'गो टू स्लीप', 'Duérmete.', 'Vete a dormir'):
            self.assertIsNone(voice.standby_command(q),q)
            self.assertTrue(voice.unnamed_sleep(q),q)
        for q in ('Ziggy, go to sleep.', 'Go to sleep, Ziggy.', 'Hey Ziggy go to sleep now', 'Okay Ziggy, sleep now',
                  'Hezegi, go to sleep', 'Ziggy, go into sleep mode', 'ज़िगी सो जाओ', 'जिगी, सो जाइए',
                  'Ziggy, duérmete', 'Oye Ziggy, vete a dormir'):
            self.assertEqual(voice.standby_command(q),'sleep',q)
            self.assertFalse(voice.unnamed_sleep(q),q)
        for q in ('Wake up.', 'Wake up, wake up', 'Despierta', 'जाग जाओ', 'Ziggy, wake up'):
            self.assertEqual(voice.standby_command(q),'wake',q)
            self.assertFalse(voice.unnamed_sleep(q),q)
        for q in ('I need to go to sleep.', 'When do I go to sleep?', 'Read “go to sleep.”', 'She said go to sleep',
                  'Tell me a story', 'Ziggy, do not go to sleep'):
            self.assertIsNone(voice.standby_command(q),q)
            self.assertFalse(voice.unnamed_sleep(q),q)
        self.assertIn('Ziggy, go to sleep',voice.sleep_hint('en'))
        self.assertIn('Ziggy, duérmete',voice.sleep_hint('es'))
        self.assertIn('ज़िगी, सो जाओ',voice.sleep_hint('hi'))

    def test_exact_command_only(self):
        for q in ('Ziggy, please go to sleep', 'Ziggy go to sleep.', 'ज़िगी, सो जाओ', 'Ziggy, duérmete.'):
            self.assertEqual(voice.standby_command(q),'sleep')
        for q in ('Ziggy, wake up!', 'Wake up Ziggy', 'जिगी जाग जाओ','Despierta'):
            self.assertEqual(voice.standby_command(q),'wake')
        for q in ('When do I go to sleep?', 'Wake up at eight.', 'Read “go to sleep.”', 'I need to go to sleep.'):
            self.assertIsNone(voice.standby_command(q))
        self.assertTrue(voice.reassurance("Ziggy, I'm okay."))
        for q in ('मेख्टीक्हुट','मैं ठीक नहीं हूँ','I am not fine','I might be okay'):
            self.assertFalse(voice.reassurance(q))


class ReviewWindow(unittest.TestCase):
    def setUp(self):
        self.batch=[SimpleNamespace(camera_view='front',frame='same',captured_at=10+i*.5) for i in range(12)]
        self.reply={'state':'resolved','cleared_through':9.8}

    def test_repeated_views_keep_time_coverage_and_model_review(self):
        from observe import review_frames
        for size in range(4,13):
            original=self.batch[:size]
            frames=review_frames(original,self.reply)
            self.assertIs(frames[0],original[0])
            self.assertIs(frames[-1],original[-1])
            self.assertGreaterEqual(len(frames),4)
            self.assertTrue(all(0<b.captured_at-a.captured_at<2 for a,b in zip(frames,frames[1:])))
        self.assertLess(len(frames),len(original))

    def test_retain_all_frames_unless_whole_sequence_is_identical_after_clear(self):
        from observe import review_frames
        for incident in ({},{'state':'checking'},{'state':'resolved'},dict(self.reply,cleared_through=11),
                         dict(self.reply,simulated=True)):
            self.assertIs(review_frames(self.batch,incident),self.batch)
        for index in range(len(self.batch)):
            for change in (dict(frame='new'),dict(camera_view='left'),dict(captured_at=45)):
                batch=self.batch.copy()
                batch[index]=SimpleNamespace(**(vars(batch[index])|change))
                self.assertIs(review_frames(batch,self.reply),batch)
