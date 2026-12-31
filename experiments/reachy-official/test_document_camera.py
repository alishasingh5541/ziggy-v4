"""Offline camera, privacy, playback and motion tests. No access to room media."""
import base64
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from dashboard import Dashboard
from document_camera import best_page
from home_actions import wait_until_spoken
from page_reader import decode_photo, photograph
from test_follow import Robot, angles
from follow import head_pose


def sheet(width=1280,height=720,angle=2):
    page=Image.new('RGB',(int(height*.65),int(height*.85)),'white')
    draw=ImageDraw.Draw(page)
    font=ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf',height//28)
    draw.multiline_text((height//18,height//9),
                        'Community Library\nPlease return the blue book\non Friday, May 16.\nThank you.',
                        font=font,fill='black',spacing=height//30)
    page=page.rotate(angle,expand=True,fillcolor='#535456')
    room=Image.new('RGB',(width,height),'#535456')
    room.paste(page,((width-page.width)//2,(height-page.height)//2))
    return cv2.cvtColor(np.asarray(room),cv2.COLOR_RGB2BGR)


class CameraTrial(unittest.TestCase):
    def test_long_text_is_complete_and_short_turns_are_unchanged(self):
        from local_voice import speech_segments
        greeting="Hello, I'm Ziggy. I'm here to help you."
        self.assertEqual(list(speech_segments(greeting)),[greeting])
        phrase='Por favor responda el viernes. '
        page=('Please use reference 00018-060. '+phrase*14+'Bring $43.50 on March 26.').strip()
        parts=list(speech_segments(page))
        self.assertTrue(all(0<len(part)<=145 for part in parts))
        self.assertEqual(' '.join(parts),page)
        self.assertIn('00018-060',parts[0])
        self.assertIn('$43.50',parts[-1])

    def test_sharpest_sheet_and_local_preview_match(self):
        for width,height in [(1280,720),(1920,1080),(3840,2592)]:
            with self.subTest(width=width):
                sharp=sheet(width,height)
                blurred=cv2.GaussianBlur(sharp,(11,11),2.3)
                meta,buf=best_page([blurred,sharp,blurred])
                self.assertEqual(meta['index'],1)
                encoded=base64.b64encode(buf).decode()
                actual=decode_photo(encoded)
                self.assertEqual(actual.size,meta['size'])
                self.assertEqual(actual.size,(width,height))
                self.assertEqual(meta['format'],'png')
                np.testing.assert_array_equal(np.asarray(actual),sharp[:,:,::-1])
                if width==3840:
                    self.assertGreater(actual.height,1920)
                dash=Dashboard()
                dash.show_photo(encoded,dict(source_size=[width,height],page_size=actual.size,burst=3))
                self.assertEqual(dash.photo()[1],buf)
                old=dash.photo()[0]['id']
                dash.show_photo(encoded,dict(source_size=[width,height],page_size=actual.size,burst=3))
                dash.clear_photo(old)
                self.assertIsNotNone(dash.photo())
                dash.receive(dict(monitor=False,key='paused'))
                self.assertIsNone(dash.photo())
                self.assertIsNone(dash._photo)

    def test_borderless_note_reaches_gemma_immediately_but_blank_does_not(self):
        note=np.full((720,1280,3),248,np.uint8)
        self.assertEqual(best_page([note]),({},b''))
        cv2.putText(note,'Meet at noon',(330,360),cv2.FONT_HERSHEY_SCRIPT_SIMPLEX,2,(0,0,0),3)
        with patch('document_reading.page_view',side_effect=AssertionError('no page location')):
            details,jpeg=best_page([note])
        self.assertTrue(jpeg)
        self.assertEqual(details['size'],(1280,720))

    def test_uniform_view_and_oversized_or_invalid_files(self):
        self.assertEqual(best_page([np.full((720,1280,3),150,np.uint8)]),({},b''))
        for image in (Image.new('RGB',(3841,100)),Image.new('RGB',(3600,3000))):
            with self.assertRaises(ValueError):
                decode_photo(photograph(image))
        with self.assertRaises(ValueError):
            decode_photo('file:///tmp/unsafe')

    def test_local_prompt_cannot_pass_as_reading(self):
        a,b=socket.socketpair()
        with a,b:
            done=threading.Event()
            done.set()
            started=threading.Event()
            handler=SimpleNamespace(playback_pending_frames=1,playback_until=0,_response_done_event=done)
            def wait():
                return wait_until_spoken(handler,threading.Event(),lambda:False,a,startup=.5,
                                         maximum=10,response_audio=started)
            self.assertEqual(wait(),'MISSING')
            started.set()
            handler.playback_pending_frames=0
            handler.playback_until=time.monotonic()+.5
            self.assertEqual(wait(),'COMPLETE')
            b.sendall(b'x')
            self.assertEqual(wait(),'INTERRUPTED')


class SearchTrial(unittest.TestCase):
    def robot(self):
        robot=Robot()
        with patch('client.time.sleep'):
            self.assertTrue(robot.follow.reference_level(lambda:np.eye(4)))
        robot.hold_page_pose()
        return robot

    def test_single_brief_gesture_then_rest_and_still_page(self):
        r=Robot()
        rest=[-.17,.17]
        with patch('client.time.monotonic',return_value=10.) as clock:
            r.acknowledge_speech()
            for offset in (0.,.425,.86,15.,180.):
                clock.return_value=10+offset
                r.set_target(np.eye(4),rest,0.)
                self.assertEqual(r.sent[-1][1]==rest,offset!=.425)
            r.hold_page_pose()
            n=len(r.sent)
            r.acknowledge_speech()
            r.set_target(np.eye(4),rest,0.)
            r.set_target_antenna_joint_positions([.15,-.15])
            self.assertEqual(len(r.sent),n)

    @patch('client.time.sleep')
    def test_turn_in_both_directions_slow_measurement_and_recenter(self, sleep):
        r=self.robot()
        def lagged():
            return r.sent[max(0,len(r.sent)-5)][0]
        with patch.object(r,'get_current_head_pose',side_effect=lagged):
            for side in ('left','right','front'):
                self.assertTrue(r.scan_to(side,lambda:False))
        yaw,pitch=np.array([angles(h) for h,ears,base in r.sent]).T
        np.testing.assert_allclose([yaw.max(),yaw.min(),yaw[-1]],[40.,-40.,0.],atol=1e-6)
        self.assertLessEqual(abs(np.diff(yaw)).max(),.541)
        self.assertFalse(pitch.any())
        self.assertTrue(all(ears==[.1,-.1] and base==0 for _,ears,base in r.sent))

    @patch('client.time.sleep')
    def test_stall_bad_feedback_and_physical_limit_latch(self,sleep):
        bad=head_pose(0,4.)
        bad[2,0]=-.09
        for feedback in (np.eye(4),bad,None,np.full((4,4),np.nan)):
            r=self.robot()
            with patch.object(r,'get_current_head_pose',return_value=feedback):
                self.assertFalse(r.scan_to('left',lambda:False))
            self.assertTrue(r.follow.status()['fault'])
            self.assertLessEqual(max(angles(row[0])[0] for row in r.sent),4.21)
            n=len(r.sent)
            self.assertFalse(r.scan_to('right',lambda:False))
            r.release_page_pose()
            r.set_target(np.eye(4),[.07,-.07],0)
            self.assertEqual(len(r.sent),n)

    @patch('client.time.sleep')
    def test_settle_timeout_with_good_feedback_returns_and_can_follow(self,sleep):
        r=self.robot()
        with patch.object(r,'wait_for_stillness',return_value=False):
            self.assertFalse(r.scan_to('left',lambda:False))
        self.assertFalse(r.follow.status()['fault'])
        r.release_page_pose()
        self.assertAlmostEqual(angles(r.measured)[0],0)
        self.assertTrue(r.follow.enable(True))
        r.hold_page_pose()
        self.assertTrue(r.wait_for_stillness(lambda:False))
        r.release_page_pose()
        self.assertFalse(r.follow.status()['fault'])

    @patch('client.time.sleep')
    def test_stalled_scan_allows_only_a_passive_still_camera(self,sleep):
        r=self.robot()
        with patch.object(r,'get_current_head_pose',return_value=np.eye(4)):
            self.assertFalse(r.scan_to('left',lambda:False))
        r.release_page_pose()
        self.assertTrue(r.follow.status()['fault'])
        before=len(r.sent)
        r.hold_page_pose()
        self.assertTrue(r.wait_for_stillness(lambda:False))
        r.acknowledge_speech()
        r.release_page_pose()
        r.set_target(head_pose(18.,0.),[.2,-.2],0.)
        self.assertEqual(len(r.sent),before)
        self.assertFalse(r.follow.enable(True))

    @patch('client.time.sleep')
    def test_cancel_during_turn(self,sleep):
        r=self.robot()
        self.assertFalse(r.scan_to('left',lambda:len(r.sent)>6))
        self.assertLess(angles(r.sent[-1][0])[0],4.)
        self.assertFalse(r.follow.status()['fault'])

    @patch('client.time.sleep')
    def test_interrupted_wide_search_returns_slowly_on_both_sides(self,sleep):
        for side in ('left','right'):
            r=self.robot()
            self.assertFalse(r.scan_to(side,lambda:len(r.sent)>50))
            self.assertGreater(abs(angles(r.measured)[0]),24.)
            r.release_page_pose()
            r.set_target(np.eye(4),[0.,0.],0.)
            yaw,pitch=np.array([angles(h) for h,_,_ in r.sent if h is not None]).T
            self.assertLessEqual(abs(np.diff(yaw)).max(),.541)
            self.assertAlmostEqual(yaw[-1],0.)
            self.assertFalse(pitch.any())
            self.assertFalse(r.follow.status()['fault'])

    @patch('client.time.sleep')
    def test_shutdown_during_return_never_sends_a_jump(self,sleep):
        r=self.robot()
        self.assertTrue(r.scan_to('right',lambda:False))
        n=len(r.sent)
        r.release_page_pose(stopping=lambda:len(r.sent)>n+2)
        r.set_target(np.eye(4),[0.,0.],0.)
        self.assertEqual(len(r.sent),n+3)
        self.assertGreater(abs(angles(r.measured)[0]),27.)
        self.assertTrue(r.follow.status()['fault'])


if __name__=='__main__':
    unittest.main()
