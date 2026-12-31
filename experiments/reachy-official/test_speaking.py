"""Slower, louder and "say that again". No robot, speaker or model."""
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import bundle
import local_voice
import services
import speaking
from dashboard import Dashboard
from home_actions import HomeActions
from speaking import NORMAL, PACES, VOLUME_FLOOR, LastSaid, change_pace, change_volume, pace, request
from spoken_messages import say

HERE=Path(__file__).resolve().parent


class Phrases(unittest.TestCase):
    def check(self,expected,*texts):
        for text in texts:
            self.assertEqual(request(text),expected,text)

    def test_everyday_ways_of_asking(self):
        self.check(('slower',False,'en'),'Slower.','Ziggy, speak slower please.','Can you speak a little more slowly?',
                   'Slow down.',"You're talking too fast.")
        self.check(('faster',False,'en'),'Faster','Could you talk a bit faster?',"You're too slow")
        self.check(('normal',False,'en'),'Normal speed','Speak at your normal speed again','Talk normally')
        self.check(('louder',False,'en'),'Louder!','Can you speak up?',"I can't hear you.",'Turn the volume up','Hey Ziggy, turn it up')
        self.check(('quieter',False,'en'),'Quieter please',"You're too loud",'Turn down the volume')
        self.check((None,True,'en'),'Say that again','Can you repeat that?','What did you say?','Pardon?',"I didn't hear you.","I didn't catch that")

    def test_two_requests_in_one(self):
        self.check(('slower',True,'en'),'Say that again more slowly','Could you repeat that slower?')
        self.check(('louder',True,'en'),'Say it again louder')
        self.check(('slower',True,'es'),'Repítelo más despacio')

    def test_spanish_and_hindi(self):
        self.check(('slower',False,'es'),'Habla más despacio, por favor')
        self.check(('louder',False,'es'),'Más alto','Sube el volumen','No te oigo')
        self.check((None,True,'es'),'¿Puedes repetirlo?','Repite, por favor','¿Qué dijiste?')
        self.check(('slower',False,'hi'),'धीरे बोलो','ज़िगी, थोड़ा धीरे बोलिए')
        self.check(('louder',False,'hi'),'ज़ोर से बोलो','आवाज़ बढ़ाओ')
        self.check((None,True,'hi'),'फिर से बोलिए','क्या कहा?')

    def test_ordinary_talk_is_left_alone(self):
        self.check(None,'','The music was louder yesterday','Tell him to speak slower','"Louder"','Read it again',
                   'Repeat after me','Say this is great','Repeat it at noon','Too fast','So fast','Too loud','Say it',
                   'Can you hear me?','Is the camera on?',"I'm okay",'Help me','What did you say to my sister about lunch?')


class Pace(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        env=patch.dict(os.environ,{'ZIGGY_DATA_DIR':folder.name})
        env.start()
        self.addCleanup(env.stop)

    def test_it_is_remembered_and_stops_at_each_end(self):
        self.assertEqual(pace(),1)
        self.assertEqual([change_pace('slower') for _ in range(3)],['changed','changed','limit'])
        self.assertEqual(pace(),PACES[0])
        self.assertEqual(speaking.settings_file().stat().st_mode&0o777,0o600)
        self.assertEqual(change_pace('normal'),'changed')
        self.assertEqual([change_pace('faster') for _ in range(2)],['changed','limit'])

    def test_a_damaged_file_means_the_normal_pace(self):
        for text in ('','[]','{"pace": 9}','{"pace": true}','{"pace": "slow"}'):
            speaking.settings_file().write_text(text)
            self.assertEqual(speaking.step(),NORMAL,text)

    def test_a_full_disk_is_reported_not_raised(self):
        with patch('pathlib.Path.write_text',side_effect=OSError):
            self.assertEqual(change_pace('slower'),'failed')

    def test_every_voice_follows_it(self):
        change_pace('slower')
        voice=local_voice.Voice()
        voice.process=MagicMock()
        voice.process.stdin.write.side_effect=lambda data:len(data)
        with patch.object(local_voice,'take',side_effect=[b'\x02\0\0\0',b'\0\0']):
            self.assertTrue(voice.render('Hello','en_US'))
        sent=b''.join(bytes(call.args[0]) for call in voice.process.stdin.write.call_args_list)
        self.assertEqual(json.loads(sent)['rate'],PACES[1])
        # The stand-in voice, used when that one cannot start.
        with patch('local_voice.voice.render',return_value=None),patch('subprocess.run',side_effect=OSError) as run:
            with self.assertRaises(OSError):
                services.notice_samples('Hello','en_US')
            command=run.call_args.args[0]
            self.assertEqual(command[command.index('-r')+1],str(round(175*PACES[1])))
            change_pace('normal')
            with self.assertRaises(OSError):
                services.notice_samples('Hello','en_US')
            self.assertNotIn('-r',run.call_args.args[0])

    def test_the_installed_copy_has_the_new_file(self):
        self.assertIn('speaking.py',bundle.FILES)
        self.assertIn('let rate: Float?',(HERE/'local_speech.swift').read_text())


class Volume(unittest.TestCase):
    def robot(self,volume):
        state={'volume':volume}
        def api(route,body=None):
            if route=='volume/set':
                state.update(body)
            else:
                self.assertEqual(route,'volume/current')
            return dict(state)
        return api,state

    def test_steps_stay_inside_the_limits(self):
        api,state=self.robot(80)
        self.assertEqual([change_volume(api,'louder')['result'] for _ in range(3)],['changed','changed','limit'])
        self.assertEqual(state['volume'],100)
        while change_volume(api,'quieter')['result']=='changed':
            pass
        self.assertEqual(state['volume'],VOLUME_FLOOR)

    def test_quieter_never_makes_it_louder(self):
        api,state=self.robot(20)
        self.assertEqual(change_volume(api,'quieter')['result'],'limit')
        self.assertEqual(state['volume'],20)

    def test_the_client_only_takes_the_two_directions(self):
        dashboard=Dashboard()
        self.assertIsNone(dashboard.voice_control('voice_volume',{'change':'louder'},None))
        dashboard.volume=MagicMock(return_value={'result':'changed'})
        self.assertIsNone(dashboard.voice_control('voice_volume',{'change':100},None))
        # Also during a safety check, when hearing Ziggy matters most.
        self.assertTrue(dashboard.voice_control('voice_volume',{'change':'louder'},'incident'))


class Answers(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home=HomeActions(Path(folder.name))
        self.notice={}
        self.volume={'result':'changed'}
        self.home.control=MagicMock(side_effect=lambda action,body,cancelled:
            {'voice_last':self.notice,'voice_volume':self.volume}.get(action))

    def ask(self,text):
        reply=self.home.answer(text,lambda:False)
        # As the speech process does with every reply.
        return ''.join(self.home.remember([reply])) if reply else reply

    def test_each_change_is_confirmed_or_says_why_not(self):
        self.assertEqual(self.ask('Slower'),say('speak.slower'))
        self.assertEqual(self.ask('Slower'),say('speak.slower'))
        self.assertEqual(self.ask('Slower'),say('speak.slowest'))
        self.assertEqual(self.ask('Más alto'),say('speak.louder','es'))
        self.volume={'result':'limit'}
        self.assertEqual(self.ask('Quieter'),say('speak.quietest'))
        self.volume=None
        self.assertEqual(self.ask('Louder'),say('speak.unchanged'))

    def test_the_last_thing_said_is_repeated_even_after_a_change(self):
        self.assertEqual(self.ask('Say that again'),say('repeat.nothing'))
        self.home.about_speaking=False  # the speech process clears this for each turn
        list(self.home.remember(['The capital ','of France is Paris.','<code>dance(move="x")</code>']))
        self.assertEqual(self.ask('Say that again'),'The capital of France is Paris.')
        self.assertEqual(self.ask('Slower'),say('speak.slower'))
        self.assertEqual(self.ask('Say that again'),'The capital of France is Paris.')
        self.assertEqual(self.ask('Say that again more slowly'),'The capital of France is Paris.')

    def test_an_interrupted_reply_keeps_what_was_started(self):
        words=self.home.remember(['First part. ','Second part.'])
        next(words)
        words.close()
        self.assertEqual(self.ask('Say that again'),'First part.')

    def test_a_reminder_spoken_since_then_is_what_gets_repeated(self):
        list(self.home.remember(['Hello.']))
        self.notice=dict(text='This is your reminder: Water the plants.',at=time.time()+1)
        self.assertEqual(self.ask('What did you say?'),self.notice['text'])
        self.notice['at']-=60
        self.assertEqual(self.ask('What did you say?'),'Hello.')

    def test_it_is_forgotten_after_ten_minutes_and_with_the_letter(self):
        now=[1000.]
        last=LastSaid(lambda:now[0])
        last.note('Private words')
        now[0]+=speaking.REMEMBERED+1
        self.assertIsNone(last.get())
        list(self.home.remember(['The letter is about your account.']))
        self.home.answer('Forget the letter',lambda:False)
        self.assertIsNone(self.home.last.get())

    def test_a_safety_question_can_be_heard_again_and_louder(self):
        self.home.checking='incident'
        self.assertEqual(self.ask('Say that again'),say('repeat.check'))
        self.assertEqual(self.ask('Louder'),say('speak.louder')+' '+say('repeat.check'))

    def test_a_reminder_waiting_for_yes_or_no_is_kept_and_read_again(self):
        self.home.dialog.extract=MagicMock()
        self.home.dialog.pending=dict(change={'op':'add'},prompt='Add a daily reminder for lunch? Say yes.',lang='en',
                                      token='t',revision='r',source='')
        self.home.dialog.expires=time.monotonic()+30
        self.assertEqual(self.ask('Louder'),say('speak.louder')+' Add a daily reminder for lunch? Say yes.')
        self.assertTrue(self.home.dialog.pending)

    def test_standby_stays_quiet(self):
        with patch('voice_commands.state',return_value=True):
            self.assertEqual(self.ask('Louder'),'')
        self.home.control.assert_not_called()

    def test_notices_are_kept_for_repeating(self):
        source=(HERE/'services.py').read_text()
        # One for each of: reminders and safety prompts, camera, coverage, time off.
        self.assertEqual(len(re.findall(r'dashboard\.last_notice\.note\(',source)),4)
        dashboard=Dashboard()
        self.assertEqual(dashboard.voice_control('voice_last',{},None),{})
        dashboard.last_notice.note('Hello')
        self.assertEqual(dashboard.voice_control('voice_last',{},'incident')['text'],'Hello')


if __name__=='__main__':unittest.main()
