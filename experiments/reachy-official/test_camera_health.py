"""Camera interruption timing is independent of the model or the robot."""
import unittest
from camera_health import CameraHealth


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.t=10.
        self.camera=CameraHealth(clock=lambda:self.t)
        self.epoch=self.camera.generation

    def frame(self, t, backup=False):
        self.t=t
        self.assertTrue(self.camera.frame(t,self.epoch,backup))

    def test_detect_and_warn_once(self):
        self.frame(10)
        self.t=11.99
        self.assertEqual(self.camera.snapshot()['state'],'live')
        self.t=12
        self.assertEqual(self.camera.snapshot()['state'],'interrupted')
        self.assertFalse(self.camera.warning_due())
        self.t=15
        self.assertTrue(self.camera.warning_due())
        self.camera.warned_once(self.epoch)
        self.t=70
        self.assertFalse(self.camera.warning_due())
        self.assertEqual(self.camera.snapshot()['losses'],1)

    def test_review_must_be_new_and_whole(self):
        self.frame(10)
        self.frame(27,True)
        self.camera.reviewed(10)
        self.assertEqual(self.camera.snapshot()['state'],'checking')
        self.camera.reviewed(27)
        self.assertEqual(self.camera.snapshot()['state'],'live')
        self.t=32
        self.assertTrue(self.camera.warning_due())

    def test_pause_invalidates_in_flight_samples_and_warnings(self):
        self.t=20
        self.assertTrue(self.camera.warning_due())
        self.camera.reset(True)
        self.t=120
        self.assertFalse(self.camera.warning_due())
        self.assertEqual(self.camera.snapshot()['state'],'paused')
        self.camera.reset(False)
        self.assertFalse(self.camera.frame(119,self.epoch))
        self.assertFalse(self.camera.frame(119,self.camera.generation))
        self.assertFalse(self.camera.warning_due())
        self.assertEqual(self.camera.snapshot()['state'],'starting')

    def test_backup_switch_does_not_claim_an_unfinished_review(self):
        self.frame(10)
        self.frame(11.6,True)
        self.assertEqual(self.camera.snapshot()['state'],'checking')
        self.camera.reviewed(11.6)
        self.assertEqual(self.camera.snapshot()['state'],'live')
        self.frame(12,False)
        self.assertEqual(self.camera.snapshot()['losses'],0)
        self.assertFalse(self.camera.snapshot()['backup'])

    def test_repeated_timestamp_never_counts_as_progress(self):
        self.frame(10)
        for t in (11,12,13):
            self.t=t
            self.assertFalse(self.camera.frame(10,self.epoch))
        self.assertEqual(self.camera.snapshot()['state'],'interrupted')


    def test_persistent_loss_uses_the_real_notification_queue_once(self):
        import asyncio, queue, threading
        from unittest.mock import MagicMock, patch
        from types import SimpleNamespace
        from dashboard import Dashboard
        import services
        from camera_health import SPOKEN_WARNING

        delivered=threading.Event()
        stopping=threading.Event()
        ui=Dashboard()
        handler=MagicMock()
        handler.connection=True
        handler.playback_until=0
        handler.playback_pending_frames=0
        handler.playback_epoch=1
        handler.playback_frame_epochs={}
        handler._response_done_event.is_set.return_value=True
        results=[]
        class Sink:
            async def put(self,item):
                results.append(item[0])
                handler.playback_pending_frames=0
                delivered.set()
        handler.output_queue=Sink()
        loop=asyncio.new_event_loop()
        task=threading.Thread(target=loop.run_forever,daemon=True)
        task.start()
        def incoming():
            stopping.wait(9)
            yield from []
        def blocked_frame():
            stopping.wait(9)
            return None
        robot=SimpleNamespace(media=SimpleNamespace(get_frame_jpeg=blocked_frame))
        stream=SimpleNamespace(handler=handler,_asyncio_loop=loop)
        mock_clock=CameraHealth(clock=lambda:self.t)
        try:
            with patch.object(services,'CameraHealth',return_value=mock_clock), \
                    patch.object(services,'notice_samples',return_value=bytes(3200)) as voice:
                services.monitor(robot,stream,MagicMock(),incoming(),stopping,ui,None)
                self.t=16
                self.assertTrue(delivered.wait(3))
                self.assertFalse(stopping.wait(1.25))
                voice.assert_called_once_with(SPOKEN_WARNING,'en_US')
                self.assertEqual(results,[16000])
                handler.interrupt.assert_not_called()
                self.assertTrue(ui.outbox.empty())
                self.assertFalse(mock_clock.warning_due())
        finally:
            stopping.set()
            loop.call_soon_threadsafe(loop.stop)
            task.join(2)
            loop.close()


class WarningLanguage(unittest.TestCase):
    def test_camera_warning_follows_the_saved_language(self):
        import json
        import tempfile
        from pathlib import Path
        from camera_health import SPOKEN_WARNING, spoken_warning
        from services import spoken_locale
        self.assertEqual(spoken_warning('en_US'),SPOKEN_WARNING)
        self.assertEqual(spoken_warning(None),SPOKEN_WARNING)
        self.assertIn('cámara',spoken_warning('es_ES'))
        self.assertIn('कैमरे',spoken_warning('hi_IN'))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(spoken_locale(folder),'en_US')
            path=Path(folder)/'care-profile.json'
            for saved,expected in (('hi_IN','hi_IN'),('es_ES','es_ES'),('fr_FR','en_US')):
                path.write_text(json.dumps({'profile':{'reminder_locale':saved}}))
                self.assertEqual(spoken_locale(folder),expected)
            path.write_text('{not json')
            self.assertEqual(spoken_locale(folder),'en_US')
