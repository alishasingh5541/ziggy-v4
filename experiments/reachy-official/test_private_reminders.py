"""Private reminders: marked, announced without a name, and told when asked."""
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import session_controls as choices
import voice_commands as voice
from dashboard import Dashboard, control
from home_actions import HomeActions
from private_reminders import about_pending, asked, matching, toggle, wording
from care_profile import CareStore, PRIVATE  # found through home_actions
from reminder_changes import checked_rows, extract_change

NOW=datetime(2026,12,10,9,0,tzinfo=ZoneInfo('America/Los_Angeles')).timestamp()
ROWS=[{'label':'Call the clinic','at':'20:00','private':True},{'label':'Water the roses','at':'18:30'},
      {'label':'Pick up the pharmacy order','at':'11:00'}]


class Phrases(unittest.TestCase):
    def test_asking_what_it_is(self):
        for text in ("What's my reminder?","Ziggy, what's my reminder?",'What is the reminder?','Tell me my reminder.',
                     'Can you read me my reminder?','What does the reminder say?','What reminder?',"What's the reminder about?"):
            self.assertEqual(asked(text)[:2],('en',False),text)
        for text in ('What is it?',"What's it about?",'Tell me','What was that for?'):
            self.assertEqual(asked(text)[:2],('en',True),text)
        self.assertEqual(asked('Ziggy, ¿cuál es mi recordatorio?')[:2],('es',False))
        self.assertEqual(asked('ज़िगी, मेरा रिमाइंडर क्या है?')[:2],('hi',False))
        for text in ('What are my reminders?',"What's my next reminder?",'What is it like in Rome?','Tell me a joke',
                     'She said what is my reminder about lunch','',"What time is my reminder?"):
            self.assertIsNone(asked(text),text)

    def test_the_words_the_announcement_gives_are_understood(self):
        for locale,text in PRIVATE.items():
            told=text.split(':',1)[1].strip()
            language,vague,named=asked(told)
            self.assertEqual((language,vague,named),(locale[:2],False,True),told)

    def test_marking_a_new_one_leaves_the_task_alone(self):
        for text,rest in (('Set a private reminder to call the clinic at 8 pm','Set a reminder to call the clinic at 8 pm'),
                          ('Remind me privately to call the clinic at 8 pm.','Remind me to call the clinic at 8 pm.'),
                          ('Remind me to call the clinic at 8 pm, and keep it private.','Remind me to call the clinic at 8 pm.'),
                          ('Recuérdame en privado llamar a la clínica','Recuérdame llamar a la clínica')):
            self.assertEqual(wording(text),(rest,True))
            self.assertIsNone(toggle(text),text)
        for text in ('Remind me about the private dinner at 7 pm','Remind me to call Ann at 5 pm'):
            self.assertEqual(wording(text),(text,None))
        self.assertIsNone(toggle('Set a reminder to call Bob at 5 pm and keep it private'))

    def test_changing_a_saved_one(self):
        for text in ('Make the roses reminder private','Please make my 6:30 pm reminder private','Keep the pharmacy reminder private',
                     'The roses reminder should be private','Haz privado el recordatorio de las rosas','Pon el recordatorio de las rosas privado',
                     'दवा वाला रिमाइंडर निजी कर दो'):
            self.assertIs(toggle(text),True,text)
        for text in ('Make the roses reminder not private','Make the clinic reminder public',"Don't keep the clinic reminder private"):
            self.assertIs(toggle(text),False,text)
        self.assertEqual(matching('Make the roses reminder private',ROWS),[1])
        self.assertEqual(matching('Make the pharmacy reminder private',ROWS),[2])
        self.assertEqual(matching('Make my 8 p.m. reminder private',ROWS),[0])
        self.assertEqual(matching('Make the dentist reminder private',ROWS),[])
        self.assertEqual(matching('Make my reminder private',ROWS),[0,1,2])
        self.assertIs(about_pending('Yes, make it private'),True)
        self.assertIs(about_pending('make it not private'),False)
        self.assertIsNone(about_pending('make it 8 pm'))


class Saved(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.enterContext(patch.object(choices,'LOCAL',self.folder))
        self.enterContext(patch.dict(os.environ,{'NATIVE_ZIGGY_RUN':'isolated','ZIGGY_DATA_DIR':temp.name}))
        self.now=NOW
        self.care=CareStore(self.folder/'care-profile.json',clock=lambda:self.now)
        self.care.save({'name':'Asha','reminders':ROWS})
        self.care.due(track=True)
        self.app=SimpleNamespace(care=self.care,safety=SimpleNamespace(lock=threading.RLock()),safety_active=lambda:False)
        self.board=Dashboard()
        def request(action,body,**kwargs):
            try:return dict(ok=True,data=control(self.app,action,body))
            except (OSError,ValueError):return dict(ok=False)
        self.board.request=request
        self.home=HomeActions(self.folder)
        self.home.control=lambda action,body,cancelled:self.board.voice_control(action,body,False)
        self.home.dialog.control=self.home.control
        self.extract=self.home.dialog.extract=Mock()
        self.handler=SimpleNamespace(playback_pending_frames=0,playback_until=0,_response_done_event=threading.Event())
        self.handler._response_done_event.set()

    def say(self,text):
        return self.home.answer(text,lambda:False)

    def yes(self):
        self.board.delivery.activity('assistant_audio_delta',self.handler)
        self.board.delivery.activity('user_speech_started',self.handler)
        return self.say('Yes')

    def evening(self,minutes=1):
        self.now=NOW+11*3600+60*minutes
        rows=self.care.due(track=True)
        for row in rows:
            self.care.mark_spoken(row['id'])
        return [r['text'] for r in rows if 'clinic' in r['id']]

    def row(self,label):
        return next(r for r in CareStore(self.care.path).profile.reminders if r.label==label)

    def test_announced_without_its_name_and_told_when_asked(self):
        self.assertEqual(self.evening(),["Asha, you have a reminder. To hear it, say: Ziggy, what's my reminder?"])
        for text in ('What is it?',"Ziggy, what's my reminder?"):
            self.assertEqual(self.say(text),'Your reminder for 8:00 PM: Call the clinic.')
        self.now+=600
        self.assertIsNone(self.say('What is it?'))
        self.assertIn('Call the clinic',self.say("What's my reminder?"))

    def test_not_asked_for_when_nothing_was_announced(self):
        self.assertIsNone(self.say('What is it?'))
        # The list, as before: the person asked for it.
        self.assertIn('Your daily reminders',self.say("What's my reminder?"))

    def test_an_ordinary_reminder_is_unchanged(self):
        self.now=NOW+9.5*3600+30
        row,=[r for r in self.care.due(track=True) if 'roses' in r['id']]
        self.assertEqual(row['text'],'Asha, this is your reminder: Water the roses.')
        self.care.mark_spoken(row['id'])
        self.assertIsNone(self.say('What is it?'))

    def test_it_can_be_heard_in_standby_but_only_by_name(self):
        self.evening()
        voice.set_state(True)
        self.board.quiet=True
        self.assertTrue(voice.allow_transcript("Ziggy, what's my reminder?"))
        for text in ("What's my reminder?",'Ziggy, what is it?','What is it?'):
            self.assertFalse(voice.allow_transcript(text),text)
        self.assertIn('Call the clinic',self.say("Ziggy, what's my reminder?"))
        self.now+=7200
        self.assertEqual(self.say("Ziggy, what's my reminder?"),"I don't have a reminder waiting for you.")

    def test_a_safety_question_comes_first(self):
        self.evening()
        self.home.checking='one'
        self.assertNotIn('clinic',self.say("What's my reminder?"))
        self.assertIsNone(self.board.voice_control('voice_reminder_detail',{},True))

    def test_a_saved_one_is_made_private_after_a_yes(self):
        reply=self.say('Make the roses reminder private.')
        self.assertIn('Water the roses, every day at 6:30 PM',reply)
        self.assertFalse(self.row('Water the roses').private)
        self.assertIn('updated',self.yes())
        self.assertTrue(self.row('Water the roses').private)
        self.assertEqual(self.say('Make the roses reminder private.'),'That one is already private.')
        self.assertIn('out loud',self.say('Make the roses reminder not private.'))
        self.yes()
        self.assertFalse(self.row('Water the roses').private)
        self.assertNotIn('private',json.loads(self.care.path.read_text())['profile']['reminders'][1])
        self.extract.assert_not_called()

    def test_an_unclear_name_asks_which(self):
        self.assertIn('Which reminder',self.say('Make the dentist reminder private'))
        self.assertIn('Which reminder',self.say('Make my reminder private'))
        self.assertIsNone(self.home.dialog.pending)

    def test_a_new_private_one(self):
        self.extract.return_value=dict(op='add',label='pay the bill',at='19:00',repeat='daily')
        reply=self.say('Set a private reminder to pay the bill every day at 7 pm.')
        self.assertEqual(self.extract.call_args[0][0],'Set a reminder to pay the bill every day at 7 pm.')
        self.assertTrue(reply.startswith('This one is private'),reply)
        self.yes()
        self.assertTrue(self.row('pay the bill').private)

    def test_make_it_private_during_the_read_back(self):
        self.extract.return_value=dict(op='add',label='pay the bill',at='19:00',repeat='daily')
        self.assertNotIn('private',self.say('Remind me to pay the bill every day at 7 pm.'))
        self.assertIn('private',self.say('Make it private.'))
        self.yes()
        self.assertTrue(self.row('pay the bill').private)
        self.assertEqual(self.extract.call_count,1)

    def test_a_correction_keeps_it_private(self):
        self.extract.return_value=dict(op='add',label='pay the bill',at='19:00',repeat='daily')
        self.say('Set a private reminder to pay the bill every day at 7 pm.')
        self.extract.return_value=dict(op='add',label='pay the bill',at='20:00',repeat='daily')
        self.assertIn('private',self.say('No, at 8 pm.'))
        self.yes()
        self.assertTrue(self.row('pay the bill').private)
        self.assertEqual(self.row('pay the bill').at,'20:00')

    def test_a_new_time_keeps_it_private(self):
        self.extract.return_value=dict(op='change',index=0,at='21:00')
        self.assertIn('private',self.say('Change the call the clinic reminder to 9 pm.'))
        self.yes()
        self.assertTrue(self.row('Call the clinic').private)
        self.assertEqual(self.row('Call the clinic').at,'21:00')

    def test_removing_one(self):
        self.extract.return_value=dict(op='remove',index=0)
        self.assertIn('Remove',self.say('Remove the call the clinic reminder.'))
        self.assertIn('updated',self.yes())
        self.assertEqual(len(self.care.profile.reminders),2)

    def test_the_same_one_twice_is_refused(self):
        for private in (True,False):
            with self.assertRaises(ValueError):
                checked_rows(ROWS,'add',-1,'water the roses','18:30',private=private)
        with self.assertRaises(ValueError):
            checked_rows(ROWS,'add',-1,'tea','18:30',private='yes')

    def test_the_model_is_not_told_which_are_private(self):
        seen=[]
        processor=SimpleNamespace(apply_chat_template=lambda messages,**k:seen.append(messages) or '')
        extract_change(None,processor,lambda *a,**k:iter(()),'q','',ROWS,lambda:False,datetime.now())
        self.assertNotIn('"private"',seen[0][1]['content'])


if __name__=='__main__':unittest.main()
