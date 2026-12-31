"""A slow request is acknowledged at once. No robot, speaker, camera or model."""
import asyncio
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import services
from dashboard import Dashboard
from home_actions import HomeActions, read_requests
from local_questions import PublicQuestions
from services import WaitingCue


class Timing(unittest.TestCase):
    def setUp(self):
        self.said=[]
        self.answer=True
        quick=patch.multiple(services,CUE_AGAIN=.3,CUE_LIMIT=5)
        quick.start()
        self.addCleanup(quick.stop)
        self.cue=WaitingCue(self.speak)
        self.addCleanup(self.cue.finish)

    def speak(self,name,locale,over):
        self.said.append((name,locale))
        return self.answer

    def test_the_agreed_delay_is_well_within_a_second(self):
        self.assertLess(services.CUE_AFTER,.5)

    def test_it_speaks_once_then_says_it_is_still_working(self):
        self.cue.start('wait.looking','es_ES',after=.1)
        time.sleep(.25)
        self.assertEqual(self.said,[('wait.looking','es_ES')])
        time.sleep(.35)
        self.assertEqual(self.said[1:],[('wait.still','es_ES')])
        self.cue.finish()
        time.sleep(.45)
        self.assertEqual(len(self.said),2)

    def test_a_quick_answer_needs_no_cue(self):
        thread=self.cue.start('wait.looking','en_US',after=.3)
        self.cue.finish()
        thread.join(1)
        self.assertEqual(self.said,[])

    def test_a_dropped_request_or_a_new_one_ends_the_old_cue(self):
        dropped=threading.Event()
        self.cue.start('wait.looking','en_US',dropped.is_set,after=.2)
        dropped.set()
        first=self.cue.start('wait.looking','en_US',after=.2)
        self.cue.start('wait.checking','en_US',after=.2)
        first.join(1)
        self.assertFalse(first.is_alive())
        time.sleep(.35)
        self.assertEqual([name for name,_ in self.said],['wait.checking'])

    def test_a_cue_that_could_not_play_is_tried_again_with_the_same_words(self):
        self.answer=False
        self.cue.start('wait.looking','en_US',after=0)
        time.sleep(1.4)
        self.assertEqual({name for name,_ in self.said},{'wait.looking'})
        self.assertEqual(len(self.said),2)

    def test_a_voice_fault_ends_the_cue_and_nothing_else(self):
        cue=WaitingCue(MagicMock(side_effect=OSError))
        with patch('services.report') as report:
            cue.start('wait.looking','en_US',after=0).join(1)
        report.assert_called_once_with('WAITING_CUE_FAILED')


class Client(unittest.TestCase):
    """The real client monitor, with a stand-in for the robot's audio stream."""
    def setUp(self):
        self.loop=asyncio.new_event_loop()
        thread=threading.Thread(target=self.loop.run_forever,daemon=True)
        thread.start()
        done=asyncio.Event()
        done.set()
        self.handler=SimpleNamespace(connection=True,playback_epoch=1,playback_pending_frames=0,
            playback_until=0.,playback_frame_epochs={},_response_done_event=done,
            output_queue=asyncio.Queue(),interrupt=AsyncMock(),set_activity_observer=MagicMock(),
            set_transcript_observer=MagicMock())
        self.stream=MagicMock(_asyncio_loop=self.loop,handler=self.handler,_mic_muted=False)
        self.stop=threading.Event()
        self.link,self.peer=socket.socketpair()
        self.events,self.feed=os.pipe()
        self.dashboard=Dashboard()
        self.dashboard.paused=True      # no camera in this test
        self.voiced=[]
        def samples(text,locale):
            self.voiced.append((text,locale))
            return b'\0\0'*160
        env=patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('ZIGGY_READER_FD',None)
        voice=patch('services.notice_samples',samples)
        voice.start()
        self.addCleanup(voice.stop)
        self.incoming=os.fdopen(self.events,'rb')
        services.monitor(MagicMock(),self.stream,self.link,self.incoming,self.stop,self.dashboard,MagicMock())
        self.activity=self.handler.set_activity_observer.call_args.args[0]
        def close():
            self.stop.set()
            os.close(self.feed)
            time.sleep(.3)
            self.peer.close()
            self.link.close()
            self.incoming.close()
            self.loop.call_soon_threadsafe(self.loop.stop)
            thread.join(2)
            self.loop.close()
        self.addCleanup(close)

    def test_the_cue_reaches_the_speaker_in_the_language_asked(self):
        self.dashboard.waiting('wait.looking','hi_IN',after=0)
        time.sleep(.4)
        self.assertEqual(self.voiced,[('अभी देखता हूँ।','hi_IN')])
        self.assertEqual(self.handler.output_queue.qsize(),1)

    def test_reply_audio_or_a_new_utterance_stops_it(self):
        for event in ('assistant_audio_delta','user_speech_started'):
            self.dashboard.waiting('wait.looking','en_US',after=.3)
            self.activity(event)
        time.sleep(.5)
        self.assertEqual(self.voiced,[])

    def test_it_never_talks_over_anything(self):
        self.handler.playback_until=time.monotonic()+30
        self.dashboard.waiting('wait.looking','en_US',after=0)
        time.sleep(.3)
        self.assertTrue(self.handler.output_queue.empty())

    def test_a_safety_check_stops_it(self):
        self.dashboard.waiting('wait.looking','en_US',after=.4)
        os.write(self.feed,(json.dumps(dict(kind='incident',id='x',state='checking',waiting=True))+'\n').encode())
        time.sleep(.6)
        self.assertEqual(self.voiced,[])


class Requests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)

    def bridge(self,photo=None):
        near,far=socket.socketpair()
        stop=threading.Event()
        dashboard=Dashboard()
        dashboard.waiting=MagicMock()
        dashboard.outbox=MagicMock()
        robot=MagicMock()
        thread=threading.Thread(target=read_requests,args=(far,dashboard,MagicMock(),robot,stop,lambda:None),daemon=True)
        thread.start()
        def close():
            stop.set()
            near.shutdown(socket.SHUT_RDWR)
            thread.join(2)
            near.close()
        self.addCleanup(close)
        return near,dashboard

    def test_a_search_and_a_page_are_acknowledged_when_the_client_starts(self):
        for task in ('find','document'):
            near,dashboard=self.bridge()
            with patch('home_actions.search_room',return_value='Nothing.'),patch('home_actions.read_letter',return_value=('Nothing.',False)):
                near.sendall((json.dumps(dict(key='k',task=task,locale='es_ES',handwriting=False,
                                              expires=time.monotonic()+5))+'\n').encode())
                near.settimeout(3)
                self.assertTrue(near.recv(4096))
            self.assertEqual(dashboard.waiting.call_args.args[:2],('wait.looking','es_ES'))

    def test_holding_still_is_not_a_slow_answer(self):
        near,dashboard=self.bridge()
        near.sendall((json.dumps(dict(key='k',task='hold',locale='en_US',expires=time.monotonic()+5))+'\n').encode())
        near.settimeout(3)
        self.assertTrue(near.recv(4096))
        dashboard.waiting.assert_not_called()

    def test_the_client_only_accepts_the_known_sentences(self):
        near,dashboard=self.bridge()
        for name in ('wait.checking','abilities'):
            near.sendall((json.dumps(dict(task='waiting',name=name,locale='en_US',after=.3))+'\n').encode())
        time.sleep(.3)
        dashboard.waiting.assert_called_once_with('wait.checking','en_US',after=.3)

    def test_a_question_about_the_last_page_speaks_up_only_if_it_is_slow(self):
        near,far=socket.socketpair()
        self.addCleanup(near.close)
        self.addCleanup(far.close)
        home=HomeActions(self.folder,connection=near,photo_reader=lambda *a,**k:'It is due on Friday.')
        home.page.remember('photo','en_US')
        self.assertEqual(home.followup('When is it due?',lambda:False),'It is due on Friday.')
        far.settimeout(1)
        sent=json.loads(far.recv(4096))
        self.assertEqual((sent['task'],sent['name'],sent['after']),('waiting','wait.looking',2))

    def test_a_lookup_is_acknowledged_once_it_has_really_started(self):
        service=PublicQuestions(self.folder,lambda payload,key:{})
        service.waiting=MagicMock()
        service.cloud=MagicMock()
        service.cloud.status.return_value={'enabled':False}
        service.answer('What is the weather in San Ramon today?',lambda:False)
        service.waiting.assert_not_called()
        service.cloud.status.return_value={'enabled':True}
        service.cloud.submit.return_value='id'
        service.cloud.get.return_value={'state':'error'}
        service.answer('What is the weather in San Ramon today?',lambda:False)
        service.waiting.assert_called_once_with('wait.checking','en')


if __name__=='__main__':unittest.main()
