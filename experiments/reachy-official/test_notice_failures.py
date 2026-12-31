"""A sentence that cannot be voiced must not end conversation, camera checks and later reminders."""
import asyncio
import json
import subprocess
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import services
from dashboard import Dashboard


class NoticeFailures(unittest.TestCase):
    def session(self, lines, voice):
        """Run the real notice loop against a silent speaker. Return what it sent."""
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
        def no_frame():
            stopping.wait(9)
        robot=SimpleNamespace(media=SimpleNamespace(get_frame_jpeg=no_frame))
        stream=SimpleNamespace(handler=handler,_asyncio_loop=loop)
        link=MagicMock()
        def sent(kind):
            rows=[json.loads(call.args[0]) for call in link.sendall.call_args_list]
            return [row for row in rows if row['kind']==kind]
        try:
            with patch.object(services,'notice_samples',side_effect=voice) as synth, \
                    patch.object(services,'report') as report:
                services.monitor(robot,stream,link,incoming(),stopping,Dashboard(),None)
                deadline=time.monotonic()+6
                while time.monotonic()<deadline and synth.call_count<len(voice):
                    time.sleep(.05)
                time.sleep(.4)
                return stopping.is_set(),sent('delivered'),[call.args[0] for call in report.call_args_list]
        finally:
            stopping.set()
            loop.call_soon_threadsafe(loop.stop)
            task.join(2)
            loop.close()

    def test_reminder_is_retried_after_the_voice_fails_once(self):
        failure=subprocess.CalledProcessError(1,'say')
        stopped,delivered,reports=self.session(
            [dict(kind='prompt',id='pills',text='This is your reminder: evening pills.',locale='en_US',reminder=True)],
            [failure,bytes(3200)])
        self.assertFalse(stopped)
        self.assertIn('NOTICE_FAILED',reports)
        self.assertNotIn('OBSERVER_OFFLINE',reports)
        self.assertEqual([(row['id'],row['reminder']) for row in delivered],[('pills',True)])

    def test_safety_prompt_failure_keeps_the_session_and_claims_no_delivery(self):
        for failure in (subprocess.TimeoutExpired('say',7),OSError('no voice'),RuntimeError('Unexpected voice format')):
            stopped,delivered,reports=self.session(
                [dict(kind='incident',id='check',state='checking',waiting=True),
                 dict(kind='prompt',id='first',incident='check',text='Are you okay?',locale='en_US'),
                 dict(kind='prompt',id='second',incident='check',text='Are you okay?',locale='en_US')],
                [failure,bytes(3200)])
            self.assertFalse(stopped)
            self.assertIn('NOTICE_FAILED',reports)
            self.assertNotIn('OBSERVER_OFFLINE',reports)
            # The failed question is not reported as asked, so the controller's
            # own delivery timer still applies. The next one is spoken.
            self.assertEqual([row['id'] for row in delivered],['second'])


if __name__=='__main__':unittest.main()
