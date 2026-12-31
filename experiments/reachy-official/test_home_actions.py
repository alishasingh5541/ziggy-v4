"""Local home-use regression tests. No real mic, camera, care profile or API key."""
import io
import json
from types import SimpleNamespace
from client import ReadingPose
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from dashboard import Dashboard
from home_actions import HomeActions, document_kind, wait_until_spoken, read_requests, reminders, spoken_text
from observe import serve
from services import VLM, write


def fixture_reader(photo,locale,cancelled):
    """Stand in for Gemma only. check_session exercises the installed model."""
    import base64
    from PIL import Image
    image=Image.open(io.BytesIO(base64.b64decode(photo)))
    assert image.format=='JPEG' and min(image.size)>200 and not cancelled()
    return "Library notice. Please return your books on Friday, May 16."


class FakeRoom:
    """Fake only the actuators, camera frames and model load. Keep the actual photo and local handoff."""
    def __init__(self, data):
        self.data=Path(data)
        self.stop=threading.Event()
        self.robot=MagicMock()
        self.incident=False
        self.handler=None
        self.manager=MagicMock()
        self.dashboard=Dashboard()
        self.page_ready=0.
        self.requester,self.bridge=socket.socketpair()
        self.control,self.worker=socket.socketpair()
        self.threads=[]

    def __enter__(self):
        import app
        from evaluate_letters import example
        self.old_cwd=Path.cwd()
        self.patch=patch.multiple(app,engine=True,state={'phase':'ready'},
            safety=app.SafetyController(self.data/'safety.json'),
            care=app.CareStore(self.data/'care-profile.json'),load_model=lambda request:None)
        self.patch.start()
        frames=[]
        for tilt in (0,.24):
            photo=example(30,240,0,tilt)
            photo.thumbnail((1280,720))
            out=io.BytesIO()
            photo.save(out,format='JPEG',quality=94)
            frames.append(out.getvalue())
        from PIL import Image
        empty=io.BytesIO()
        Image.new('RGB',(1280,720),'gray').save(empty,format='JPEG')
        def publish():
            i=0
            while not self.stop.wait(.22):
                now=time.monotonic()
                self.dashboard.frame=(now,frames[i%2] if now>=self.page_ready else empty.getvalue())
                i+=1
                while not self.dashboard.outbox.empty():
                    write(self.control, **self.dashboard.outbox.get())
        def listen():
            with self.control.makefile('rb') as conn:
                for line in conn:
                    data=json.loads(line)
                    if data.get('kind')=='control':
                        self.dashboard.receive(data)
        for target,args in [(serve,(self.worker,VLM)),(listen,()),(publish,()),
                            (read_requests,(self.bridge,self.dashboard,self.manager,self.robot,self.stop,lambda:self.incident,self.handler))]:
            thread=threading.Thread(target=target,args=args,daemon=True)
            thread.start()
            self.threads.append(thread)
        return self

    def __exit__(self,*exc):
        self.stop.set()
        for s in (self.requester,self.control):
            try:s.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        for t in self.threads:
            t.join(3)
        for s in (self.requester,self.bridge,self.control,self.worker):
            s.close()
        self.patch.stop()
        os.chdir(self.old_cwd)


def fixtures(data):
    profile={'location':'San Ramon, CA','reminders':[{'label':'Water the plants','at':'18:30'}]}
    (Path(data)/'care-profile.json').write_text(json.dumps({'profile':profile}))
    os.environ['ZIGGY_DATA_DIR']=str(data)
    os.environ['HF_HUB_OFFLINE']='1'
    os.environ.pop('ZIGGY_REACHY_HOST',None)
    sys.path.insert(0,str(VLM.parent/'experiments/reachy-bringup'))


class HomeTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(patch.stopall)
        self.folder=Path(temp.name)
        patch.dict(os.environ,{}).start()
        fixtures(self.folder)
        self.addCleanup(sys.path.pop,0)

    def test_schedule_from_disk_with_no_model_guess(self):
        for text in ['Any reminders today?', 'What are my daily reminders?', 'What time is my next reminder?', 'What reminders have I set?',
                     'What medications am I reminded about?', '¿Cuáles son mis recordatorios?']:
            answer=reminders(text,self.folder)
            self.assertIn('6:30 PM',answer)
            self.assertIn('Water the plants',answer)
        self.assertIsNone(reminders("How's your day?",self.folder))
        self.assertNotIn('plants',reminders('What dose of medication should I take?',self.folder))
        self.assertIn('unchanged',reminders('Add a new reminder',self.folder))

    def test_reassurance_does_not_invite_another_check(self):
        home=HomeActions(self.folder)
        for q in ["Yes, I'm fine.", "I'm okay.", "I am okay. I am okay.", "Estoy bien."]:
            reply=home.answer(q,lambda:False)
            self.assertTrue(reply)
            self.assertNotIn('?',reply)
        # Mixed reassurance and an explicit help request must never clear a check.
        self.assertIn("can't call",home.answer("I'm okay but I need help.",lambda:False))

    def test_letter_phrasing_and_no_accidental_reads(self):
        for question in ['What does it say?', 'Can you read this letter to me?', 'Read this paper.', 'Try reading the letter.', 'Ziggy, what does this letter say?',
                         'Please read this letter.', 'Léeme esta carta.']:
            self.assertTrue(document_kind(question),question)
        self.assertTrue(document_kind('Read my handwritten note.')[1])
        self.assertTrue(document_kind('Try again',recent=True))
        for text in ['Explain this joke in Hindi.', 'Translate this sentence into Hindi.', 'What about now?', 'Read my daily reminders.', 'Hi there!', 'I am okay.']:
            self.assertIsNone(document_kind(text))
        self.assertEqual(spoken_text('Hello [[rate 80]] <code>'), 'Hello')

    def test_letter_followup_after_steady_command(self):
        with FakeRoom(self.folder) as room:
            home=HomeActions(self.folder,room.requester,fixture_reader)
            for question in ['Can you keep your head still?', 'Can you keep your head and your antennas still?']:
                self.assertIn('hold still',home.answer(question,lambda:False))
            for question in ['How about now? Can you read it?', 'Can you read it now?']:
                self.assertIn('Friday, May 16',home.answer(question,lambda:False))

    def test_document_output_language_follows_the_request_not_the_recognizer(self):
        from page_reader import Reading
        for question,expected in [('Ziggy, can you read this letter in Hindi?', 'hi_IN'),
                                  ('ज़िग्गी, यह चिट्ठी हिंदी में पढ़कर सुनाओ।','hi_IN'),
                                  ('Please read this Hindi letter in English.', 'en_US'),
                                  ('Please read this letter in Spanish.', 'es_ES')]:
            self.assertEqual(document_kind(question)[0],expected,question)
        with FakeRoom(self.folder) as room:
            reader=MagicMock(return_value=Reading('किताबें शुक्रवार तक लौटाइए।'))
            home=HomeActions(self.folder,room.requester,reader)
            home.answer('Ziggy, can you read this letter in Hindi?',lambda:False)
            first=reader.call_args.args[0]
            self.assertEqual(reader.call_args.args[1],'hi_IN')
            for question,locale in [('When is the deadline on this letter?', 'hi_IN'),
                                    ('Who is the letter for in English?', 'en_US'),
                                    ('¿A quién va dirigida?', 'es_ES')]:
                home.answer(question,lambda:False)
                self.assertEqual(reader.call_args.args[:2],(first,locale))
                self.assertEqual(reader.call_args.kwargs['followup'],question)
            home.answer('Now read it in Hindi.',lambda:False)
            self.assertEqual(reader.call_args.args[:2],(first,'hi_IN'))
            self.assertIsNone(reader.call_args.kwargs['followup'])
            room.robot.hold_page_pose.assert_called_once()
            home.answer('Read the next page.',lambda:False)
            self.assertEqual(reader.call_args.args[1],'en_US')
            home.page.clear()
            home.answer('Please describe the visible writing in Hindi',lambda:False,read_document=True)
            self.assertEqual(reader.call_args.args[1],'hi_IN')
            self.assertEqual(room.robot.hold_page_pose.call_count,3)

    def test_local_document_followups_and_new_page(self):
        from page_reader import Reading
        with FakeRoom(self.folder) as room:
            reader=MagicMock(return_value=Reading("It is a library letter."))
            home=HomeActions(self.folder,room.requester,reader)
            home.answer('Please explain this letter.',lambda:False)
            first=reader.call_args.args[0]
            for q in ['What can I do about this letter?',
                      'Who is it addressed to?', 'Who are both recipients?',
                      'Who is this for?', 'Who was it sent to?', 'Who was this mailed to?',
                      '¿A quién va dirigida?', '¿A quién se envió?',
                      'I am asking about the letter that you just read.',
                      'What is the deadline on that letter?',
                      '¿Qué dice la carta?']:
                self.assertIn('library',home.answer(q,lambda:False))
                self.assertEqual(reader.call_args.args[0],first)
                self.assertEqual(reader.call_args.kwargs['followup'],q)
            self.assertIn('plants',home.answer('What are my reminders?',lambda:False))
            self.assertIsNone(home.answer('Can you teach me Spanish?',lambda:False))
            room.robot.hold_page_pose.assert_called_once()
            reader.return_value='No page found.'
            home.answer('Read the next page.',lambda:False)
            self.assertIsNone(home.page.current())
            self.assertEqual(room.robot.hold_page_pose.call_count,2)
            self.assertIn('no longer',home.answer('The letter you just read?',lambda:False))

    def test_reread_discards_photo_and_challenge_uses_new_evidence(self):
        from page_reader import Reading
        with FakeRoom(self.folder) as room:
            reader=MagicMock(return_value=Reading("A library notice."))
            home=HomeActions(self.folder,room.requester,reader)
            home.page.remember('outdated','en_US')
            home.answer('Are you sure? Can you read the letter again?',lambda:False)
            room.robot.hold_page_pose.assert_called_once()
            snapshot=reader.call_args.args[0]
            self.assertNotEqual(snapshot,'outdated')
            from page_reader import decode_photo
            self.assertGreater(min(decode_photo(snapshot).size),200)
            home.answer('Who sent that letter?',lambda:False)
            self.assertIs(reader.call_args.args[0],snapshot)
            self.assertEqual(reader.call_args.kwargs['followup'],'Who sent that letter?')
            room.robot.hold_page_pose.assert_called_once()

    def test_snapshot_does_not_wait_for_ocr(self):
        with FakeRoom(self.folder) as room, patch('document_reading.read',side_effect=TimeoutError) as ocr:
            reader=MagicMock(side_effect=fixture_reader)
            home=HomeActions(self.folder,room.requester,reader)
            result=home.answer('Read this letter.',lambda:False)
            ocr.assert_not_called()
            self.assertIn('Friday',result)
            room.robot.hold_page_pose.assert_called_once()
            reader.assert_called_once()

    def test_empty_preview_waits_for_detail_without_ocr(self):
        from page_reader import has_detail
        from PIL import Image
        with patch('document_reading.read',side_effect=AssertionError):
            self.assertFalse(has_detail(Image.new('RGB',(550,750),'white')))

    def test_without_ocr_the_camera_jpeg_still_reaches_the_visual_worker(self):
        with FakeRoom(self.folder) as room, patch('document_reading.read',return_value=[]):
            reader=MagicMock(side_effect=fixture_reader)
            home=HomeActions(self.folder,room.requester,reader)
            with patch.object(room.dashboard,'request',wraps=room.dashboard.request) as bridge:
                answer=home.answer('Read this letter.',lambda:False)
            self.assertIn('Friday',answer)
            reader.assert_called_once()
            photo=reader.call_args.args[0]
            self.assertIs(type(photo),str)
            frames=[call.args[1]['frame'] for call in bridge.call_args_list if call.args[0]=='read_page']
            self.assertEqual(frames,['data:image/jpeg;base64,'+photo])

    def test_only_successfully_consumed_stream_is_saved_for_followups(self):
        from page_reader import Reading
        with FakeRoom(self.folder) as room:
            reader=MagicMock(return_value=iter([Reading('Community Library'),Reading(' Friday.')]))
            home=HomeActions(self.folder,room.requester,reader)
            self.addCleanup(home.page.clear)
            stream=home.answer('Read this letter.',lambda:False)
            self.assertIsNone(home.page.current())
            self.assertEqual(''.join(stream),'Community Library Friday.')
            self.assertIs(home.page.current()[0],reader.call_args.args[0])
            reader.return_value=iter(['No readable page.'])
            self.assertEqual(''.join(home.answer('Read the next page.',lambda:False)),'No readable page.')
            self.assertIsNone(home.page.current())
            reader.return_value=iter([Reading('partial'),Reading(' remainder')])
            stopped=threading.Event()
            stream=home.answer('Read this letter.',stopped.is_set)
            self.assertEqual(next(stream),'partial')
            stopped.set()
            self.assertEqual(list(stream),[])
            self.assertIsNone(home.page.current())

    def test_page_expiry_replacement_and_explicit_forgetting(self):
        home=HomeActions(self.folder)
        self.addCleanup(home.page.clear)
        home.page.remember('one','en_US')
        deadline=home.page._until
        home.page.remember('two','en_US')
        home.page.clear(deadline)
        self.assertEqual(home.page.current()[0],'two')
        with patch('page_reader.time.monotonic',return_value=deadline+302):
            self.assertIsNone(home.page.current())
        home.page.remember('three','en_US')
        self.assertIn('cleared',home.answer('Forget this letter.',lambda:False))
        self.assertIsNone(home.page.current())

    def test_check_in_preempts_tools_then_releases_session(self):
        a,b=socket.socketpair()
        with a,b:
            home=HomeActions(self.folder,a,MagicMock())
            home.page.remember('test','en_US')
            self.addCleanup(home.page.clear)
            write(b,turn_priority='incident-1')
            q='How do you say I am doing okay in Spanish?'
            self.assertIn('finish the safety check',home.answer(q,lambda:False))
            self.assertEqual(home.answer('What about the letter?',lambda:False),'')
            home.photo_reader.assert_not_called()
            self.assertIn('glad',home.answer("I'm fine.",lambda:False))
            self.assertIn('heard',home.answer("I need help.",lambda:False))
            write(b,turn_priority=None)
            self.assertIn('plants',home.answer('What are my reminders?',lambda:False))
            self.assertIsNone(home.answer('Tell me a joke.',lambda:False))

    def test_fallback_keeps_full_photo_even_if_no_rectangular_page(self):
        from page_reader import has_detail
        from PIL import Image, ImageDraw
        frame=Image.new('RGB',(1280,720),'#c6c7cb')
        ImageDraw.Draw(frame).line((135,43,834,516),fill='black',width=7)
        before=frame.tobytes()
        with patch('document_reading.page_view',side_effect=AssertionError):
            self.assertTrue(has_detail(frame))
        self.assertEqual(frame.tobytes(),before)

    def test_one_snapshot_goes_to_model_with_no_ocr_gate(self):
        with FakeRoom(self.folder) as room, patch('app.try_handwriting') as handwriting, \
                patch('document_reading.read_pair') as pair:
            reader=MagicMock(side_effect=fixture_reader)
            home=HomeActions(self.folder,room.requester,reader)
            from document_reading import read
            with patch('document_reading.read',wraps=read) as check:
                answer=home.answer('What does it say?',lambda:False)
            check.assert_not_called()
            self.assertIs(type(reader.call_args.args[0]),str)
            reader.assert_called_once()
            self.assertFalse(reader.call_args.kwargs)
            self.assertIn('Friday, May 16',answer)
            handwriting.assert_not_called()
            pair.assert_not_called()
            room.robot.hold_page_pose.assert_called_once()

    def test_delayed_presentation_is_read_without_a_second_request(self):
        with FakeRoom(self.folder) as room:
            home=HomeActions(self.folder,room.requester,fixture_reader)
            started=time.monotonic()
            room.page_ready=started+4.1
            room.dashboard.page_cue=MagicMock()
            answer=home.answer('Please read this letter.',lambda:False)
            self.assertTrue(room.dashboard.page_cue.called)
            self.assertIn('Friday, May 16',answer)
            room.robot.hold_page_pose.assert_called_once()
            self.wait_for_release(room)
            self.assertIsNone(room.dashboard.reader_stage)
            status=room.dashboard.request('status',{})['data']
            self.assertTrue(status['enabled'])
            self.assertLessEqual(status['page_pause_seconds'],1.5)

    def test_explanation_uses_the_same_summary_route(self):
        with FakeRoom(self.folder) as room:
            reader=MagicMock(side_effect=fixture_reader)
            home=HomeActions(self.folder,room.requester,reader)
            self.assertIn('Library notice.',home.answer('Can you explain this letter?',lambda:False))
            reader.assert_called_once()
            self.assertFalse(reader.call_args.kwargs)

    def test_new_check_interrupts_the_wait_for_a_page(self):
        from home_actions import read_letter
        robot=MagicMock()
        stop=threading.Event()
        queue=MagicMock()
        queue.request.return_value={'ok':True,'data':{'issue':'no_text','text':'Try again.'}}
        request=dict(expires=time.monotonic()+19,key='doc',handwriting=False,locale='en_US')
        with patch('home_actions.page_images',return_value={'frame':'mock'}) as camera:
            result=read_letter(request,queue,robot,stop,lambda:queue.request.called)
            self.assertEqual(result[0],'')
            camera.assert_called_once()

    def test_retry_keeps_pose_and_handwriting_mode(self):
        room=FakeRoom(self.folder)
        room.handler=SimpleNamespace(playback_epoch=1,playback_until=0,
            playback_pending_frames=0,_response_done_event=threading.Event())
        with room:
            home=HomeActions(self.folder,room.requester,fixture_reader)
            original=room.dashboard.request
            room.dashboard.request=MagicMock(side_effect=original)
            self.assertIn('Friday',home.answer('Read this handwritten note.',lambda:False))
            self.assertIn('Friday',home.answer('Can you read it now?',lambda:False))
            self.assertNotIn('second_frame',room.dashboard.request.call_args.args[1])
            self.assertTrue(room.dashboard.request.call_args.args[1]['handwriting'])
            room.robot.hold_page_pose.assert_called_once()
            room.robot.release_page_pose.assert_not_called()
            room.incident=True
            self.wait_for_release(room)

    def test_motion_requires_local_model_choice_and_named_search_needs_grounding(self):
        conn=MagicMock()
        home=HomeActions(self.folder,connection=conn,resolve_item=lambda q,c:None)
        with patch.object(home,'receive',return_value=iter([])):
            for q in ("Find restaurants near me","Find out the weather","Hello Ziggy",
                      "Don't look around", "I found my pillow.", "Could you look for my watch?"):
                self.assertIsNone(home.answer(q,lambda:False))
            self.assertIn('Which object',home.answer("Find it",lambda:False,room='find'))
            self.assertIn('Qué objeto',home.answer("Búscalo",lambda:False,room='find',room_locale='es_ES'))
        conn.sendall.assert_not_called()

    def test_search_gets_all_views_then_uses_one_local_answer(self):
        with FakeRoom(self.folder) as room:
            room.robot.follow.status.return_value={'fault':False}
            reviewed=MagicMock(return_value='I see it on the blue sofa.')
            home=HomeActions(self.folder,room.requester,room_reader=reviewed,resolve_item=lambda q,c:'white pillow')
            with patch.object(room.dashboard,'request',side_effect=AssertionError('Safety model borrowed')):
                result=home.answer('Can you help me find my white pillow?',lambda:False,room='find')
            self.assertIn('blue sofa',result)
            reviewed.assert_called_once()
            views,subject,locale,_=reviewed.call_args.args
            self.assertEqual((subject,locale),('white pillow','en_US'))
            self.assertEqual([v['direction'] for v in views],['front','left','right'])
            self.assertTrue(all(v['jpeg'] for v in views))
            self.assertTrue(views[0]['acquired']<views[1]['acquired']<views[2]['acquired'])
            self.assertIsNone(home.page.current())
            self.wait_for_release(room)
            self.assertFalse(room.dashboard.searching)
            self.assertEqual([c.args[0] for c in room.robot.scan_to.call_args_list],
                             ['left','front','right','front'])

    def test_motion_lock_never_prevents_checking_the_stationary_image(self):
        from home_actions import search_room
        from test_follow import Robot
        robot=Robot()
        robot.follow.stop_motion('No progress on tilt')
        robot.hold_page_pose()
        class Preview:
            @property
            def frame(self):
                return time.monotonic(),b'fresh'
        result=search_room(dict(expires=time.monotonic()+12,locale='en_US'),
                           Preview(),robot,threading.Event(),lambda:False)
        self.assertEqual([v['direction'] for v in result['views']],['current'])
        robot.release_page_pose()
        self.assertTrue(robot.follow.status()['fault'])
        self.assertEqual(robot.sent,[])

    def test_incident_preempts_search_without_next_turn_or_camera_reply(self):
        from home_actions import search_room
        robot=MagicMock()
        robot.follow.status.return_value={'fault':False}
        alert=threading.Event()
        def turn(side,cancelled):
            alert.set()
            return True
        robot.scan_to.side_effect=turn
        class Preview:
            @property
            def frame(self):
                return time.monotonic(),b'jpeg'
        answer=search_room(dict(expires=time.monotonic()+8,locale='en_US'),
                           Preview(),robot,threading.Event(),alert.is_set)
        self.assertEqual(answer,'')
        self.assertEqual([c.args[0] for c in robot.scan_to.call_args_list],['left'])

    def test_never_reuse_an_old_frame_or_send_it_to_gemma(self):
        from home_actions import search_room
        robot=MagicMock()
        robot.follow.status.return_value={'fault':False}
        dashboard=SimpleNamespace(frame=(time.monotonic()-30,b'old'))
        result=search_room(dict(expires=time.monotonic()+.27,locale='en_US'),
                           dashboard,robot,threading.Event(),lambda:False)
        self.assertFalse(result)
        robot.scan_to.assert_not_called()

    def test_ambiguous_search_only_uses_an_item_from_the_same_turn(self):
        from intent_router import referred_object
        question='I have misplaced my white pillow. Can you help me find it?'
        model,processor=MagicMock(),MagicMock()
        def resolve(text):
            generate=MagicMock(return_value=[SimpleNamespace(text=text)])
            return referred_object(model,processor,generate,question,lambda:False)
        self.assertEqual(resolve('white pillow'),'white pillow')
        for item in ('NONE','blue pillow','pill','turn_left()'):
            self.assertIsNone(resolve(item))
        home=HomeActions(self.folder,resolve_item=lambda q,c:None)
        self.assertIn('Which object',home.answer(question,lambda:False,room='find'))
        resolver=MagicMock(return_value='white pillow')
        home.resolve_item=resolver
        with patch.object(home,'receive',return_value=iter([])):
            self.assertIn('look around the room',home.answer(question,lambda:False,room='find'))
        self.assertEqual(resolver.call_args.args[0],question)
        home.answer('Find my glasses.',lambda:False)
        self.assertEqual(resolver.call_count,1)

    def test_find_it_keeps_resolved_item_only_with_local_gemma(self):
        question='I have misplaced my white pillow. Can you help me find it?'
        answer='I see the white pillow on the sofa.'
        connection=MagicMock()
        interpret=MagicMock(return_value=answer)
        home=HomeActions(self.folder,connection=connection,resolve_item=lambda q,c:'white pillow',room_reader=interpret)
        def receive(timeout=0.):
            if timeout:
                request=json.loads(connection.sendall.call_args.args[0])
                self.assertEqual(request['task'],'find')
                self.assertNotIn('pillow',str(request))
                yield {'key':request['key'],'views':[{'direction':'left'}]}
        with patch.object(home,'receive',side_effect=receive):
            self.assertEqual(home.answer(question,lambda:False,room='find'),answer)
        self.assertEqual(interpret.call_args.args[1],'white pillow')
        self.assertFalse(interpret.call_args.kwargs['sweep'])
        connection.sendall.assert_called_once()

    def test_room_sweep_checks_both_sides_even_if_front_is_visible(self):
        with FakeRoom(self.folder) as room:
            room.robot.follow.status.return_value={'fault':False}
            describe=MagicMock(return_value='A sofa and a floor lamp.')
            home=HomeActions(self.folder,room.requester,room_reader=describe)
            self.assertIn('lamp',home.answer('Ziggy, look around.',lambda:False,room='overview'))
            self.assertTrue(describe.call_args.kwargs['sweep'])
            self.assertEqual([v['direction'] for v in describe.call_args.args[0]],['front','left','right'])
            self.assertEqual([c.args[0] for c in room.robot.scan_to.call_args_list],
                             ['left','front','right','front'])

    def test_document_read_uses_one_frame_and_releases_head(self):
        with FakeRoom(self.folder) as room:
            result=HomeActions(self.folder,room.requester,fixture_reader).answer('Read this letter.',lambda:False)
            self.assertIn('Please return your books on Friday, May 16.',result)
            room.robot.hold_page_pose.assert_called_once()
            self.wait_for_release(room)
            status=room.dashboard.request('status',{})['data']
            self.assertGreater(status['page_pause_seconds'],0)
            self.assertLessEqual(status['page_pause_seconds'],1.5)
            self.assertTrue(status['enabled'])

    def test_unconfirmed_pause_explains_failure_and_never_reads_a_frame(self):
        with FakeRoom(self.folder) as room:
            room.robot.hold_page_pose.side_effect=RuntimeError('Pause declined')
            vision=MagicMock()
            answer=HomeActions(self.folder,room.requester,vision).answer('Read this letter.',lambda:False)
            self.assertIn("couldn't confirm the camera",answer)
            vision.assert_not_called()
            room.robot.wait_for_stillness.assert_not_called()
            self.wait_for_release(room)

    def test_open_safety_check_preempts_camera_motion(self):
        with FakeRoom(self.folder) as room:
            room.incident=True
            result=HomeActions(self.folder,room.requester,fixture_reader).answer('Read this letter.',lambda:False)
            self.assertIn("safety check",result)
            self.assertNotIn('hold the page',result.lower())
            room.manager.clear_move_queue.assert_not_called()
            room.robot.hold_page_pose.assert_not_called()

    def wait_for_release(self,room):
        for _ in range(60):
            if room.robot.release_page_pose.called:
                break
            time.sleep(.02)
        room.robot.release_page_pose.assert_called_once()
        self.assertFalse(room.dashboard.reading)

    def test_pose_remains_locked_through_readback_and_resumes(self):
        for end in ('played','interrupt','incident','pause','failed'):
            with self.subTest(end=end):
                room=FakeRoom(self.folder)
                handler=room.handler=SimpleNamespace(playback_epoch=1,playback_until=0,
                    playback_pending_frames=0,_response_done_event=threading.Event())
                with room:
                    if end=='failed':
                        room.dashboard.request=MagicMock(side_effect=TimeoutError)
                    else:
                        room.dashboard.request=MagicMock(return_value={'ok':True,'data':dict(issue='photo',photo='mock',captured_at=time.time())})
                    result=HomeActions(self.folder,room.requester,MagicMock(return_value='Local letter.')).answer('Read this letter.',lambda:False)
                    if end=='failed':
                        self.assertIn("couldn't",result)
                    else:
                        self.assertEqual(result,'Local letter.')
                        self.assertTrue(room.dashboard.reading)
                        handler.playback_pending_frames=1
                        time.sleep(.07)
                        room.robot.release_page_pose.assert_not_called()
                        if end=='played':
                            handler._response_done_event.set()
                            time.sleep(.25)
                            handler.playback_until=time.monotonic()+.22
                            handler.playback_pending_frames=0
                            time.sleep(.14)
                            room.robot.release_page_pose.assert_not_called()
                        if end=='interrupt':handler.playback_epoch+=1
                        if end=='incident':room.incident=True
                        if end=='pause':room.dashboard.paused=True
                    self.wait_for_release(room)

    def test_no_audio_timeout(self):
        link,other=socket.socketpair()
        with link,other:
            handler=SimpleNamespace(playback_pending_frames=0,playback_until=0)
            start=time.monotonic()
            wait_until_spoken(handler,threading.Event(),lambda:False,link,startup=.06)
            self.assertLess(time.monotonic()-start,.5)

    def test_active_head_level_before_during_and_after_reading(self):
        import numpy as np
        class SDK:
            def __init__(self):
                self.calls=[]
                self.tracking=None
                self.wobbling=True
            def set_target(self,head,antennas,body_yaw):self.calls.append((head,antennas,body_yaw))
            def get_current_head_pose(self):raise AssertionError("Never replay a downward pose")
            def get_current_joint_positions(self):return ([.24,0,0,0,0,0,0],[.1,.2])
            def start_head_tracking(self,weight):raise AssertionError("Unbounded tracking")
            def stop_head_tracking(self):self.tracking=None
            def enable_wobbling(self):raise AssertionError("Wobble enabled")
            def disable_wobbling(self):self.wobbling=False
            def goto_target(self,head,antennas,duration,body_yaw):self.set_target_from_base(head,antennas,body_yaw)
            def set_target_from_base(self,head,antennas,body_yaw):self.calls.append((head,antennas,body_yaw))
            def goto_sleep(self):
                self.goto_target(down)
                raise RuntimeError('Test sleep interruption')
        class Robot(ReadingPose,SDK):pass
        r=Robot()
        down=np.eye(4)
        down[:3,3]=[.03,0,-.04]
        down[:3,:3]=[[.8,0,.6],[0,1,0],[-.6,0,.8]]
        r.lock_level_motion()
        r.start_head_tracking()
        r.hold_page_pose()
        for i in range(300):
            r.start_head_tracking(weight=i%2)
            r.set_target([i],[i,-i],.8)
        self.assertEqual(len(r.calls),1)
        np.testing.assert_array_equal(r.calls[0][0],np.eye(4))
        self.assertEqual(r.calls[0][1:],([.1,.2],0.))
        self.assertIsNone(r.tracking)
        self.assertFalse(r.wobbling)
        r.release_page_pose()
        r.enable_wobbling()
        self.assertFalse(r.wobbling)
        self.assertIsNone(r.tracking)
        for i in range(300):
            r.set_target(down,[.1,.2],.1)
        r.set_target_head_pose(down)
        r.goto_target(down)
        for head,ears,base in r.calls:
            if head is not None:
                np.testing.assert_array_equal(head,np.eye(4))
            self.assertIn(base,(0.,None))
        with self.assertRaises(RuntimeError):
            r.goto_sleep()
        np.testing.assert_array_equal(r.calls[-1][0],down)
        r.goto_target(down)
        np.testing.assert_array_equal(r.calls[-1][0],np.eye(4))
        r.hold_page_pose()
        scan_start=len(r.calls)
        with patch('client.time.sleep'):
            self.assertTrue(r.follow.reference_level(lambda:np.eye(4)))
        with patch('client.time.sleep'),patch.object(r,'wait_for_stillness',return_value=True),patch.object(
                r,'get_current_head_pose',side_effect=lambda:r.calls[-1][0]):
            for side in ('left','right','front'):
                self.assertTrue(r.scan_to(side,lambda:False))
                self.assertAlmostEqual(np.degrees(np.arctan2(r.calls[-1][0][1,0],r.calls[-1][0][0,0])),
                                       {'left':40,'right':-40,'front':0}[side])
        for head,ears,base in r.calls[scan_start:]:
            np.testing.assert_array_equal(head[2],np.eye(4)[2])
            np.testing.assert_array_equal(head[:,3],np.eye(4)[:,3])
            self.assertLessEqual(abs(np.arctan2(head[1,0],head[0,0])),np.deg2rad(40)+1e-8)
            self.assertEqual(base,0.)


if __name__=='__main__':unittest.main()
