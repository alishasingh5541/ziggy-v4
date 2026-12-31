"""Synthetic sleep, disconnect, session and window events. No actual Mac sleep."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import run
import wake_recovery as recovery
import session_controls as controls

# These tests start the launcher in login mode. It must not use this Mac's real speaker.
os.environ['ZIGGY_STATUS_VOICE']='0'


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(controls,'LOCAL',self.folder))
        self.enterContext(patch.dict(os.environ,{recovery.RUN:'this-session'}))
        self.desktop = recovery.Desktop(True,MagicMock())
        self.wake = recovery.WakeCheck()
        self.wake.begin()
        # Place wake one second before the synthetic packets, even when the
        # host's wall clock reports the same microsecond on consecutive reads.
        self.wake.wall -= 1
        self.wake.started -= 1
        self.fresh = dict(mic=time.monotonic(),frame=time.monotonic(),review=time.time(),scheduler=time.monotonic(),
                          conversation=True,observer=True,speaker=True,muted=False,paused=False)

    def test_healthy_wake_leaves_live_session_intact(self):
        with patch.object(recovery,'get_local',return_value=json.dumps(self.fresh)):
            self.assertEqual(self.wake.inspect(),'ready')
            self.assertIsNone(self.wake.inspect())

    def test_supervisor_recycles_stuck_session_even_while_controller_still_tracks(self):
        # Both processes and the wired daemon appear alive. Only the speech
        # and media probe reveals the dead session.
        from contextlib import contextmanager
        children=[]
        @contextmanager
        def process(command, title, device):
            children.append(title)
            try:
                yield SimpleNamespace(pid=10,poll=lambda:None)
            finally:
                children.remove(title)
        signals={'models ready':1,'connected':1,'assistant replied':1,
                 'Talk page on http://127.0.0.1:8770/':1}
        self.desktop.event('wake')
        clock=MagicMock(return_value=100)
        def advance(interval):
            clock.return_value+=interval
            return clock.return_value>125
        with (patch.dict(run.last_event,signals,clear=True),patch.object(run,'mark'),
              patch.object(run,'occupied',return_value=False),patch.object(run,'process',process),
              patch.object(run,'robot_available',return_value=True),
              patch.object(run,'commands',return_value=([],[])),
              patch.object(run.stop,'wait',side_effect=advance),
              patch.object(recovery,'get_local',return_value=None),
              patch.object(recovery.time,'monotonic',clock)):
            with self.assertRaises(run.Reconnect):
                run.run(desktop=self.desktop)
        self.assertFalse(children)
        self.assertTrue(self.desktop.our_session.is_set())

    def test_stale_paths_get_repair_window_then_restart_once(self):
        for key in ('mic','frame','review','speaker','conversation','observer','scheduler'):
            with self.subTest(key=key),patch.object(recovery,'get_local',
                    return_value=json.dumps(dict(self.fresh,**{key:0}))):
                self.wake.begin()
                self.wake.wall -= 1
                self.wake.started -= 1
                self.assertFalse(self.wake.healthy(dict(self.fresh,**{key:0})))
                self.assertEqual(self.wake.inspect(),'waiting')
                self.wake.started-=20
                self.assertEqual(self.wake.inspect(),'reconnect')
                self.assertIsNone(self.wake.inspect())

    def test_transient_loss_and_slow_camera_recover_without_restart(self):
        stale=dict(self.fresh,review=self.wake.wall-1)
        with patch.object(recovery,'get_local',side_effect=[None,b'broken',
                json.dumps(stale),json.dumps(self.fresh)]):
            self.assertEqual([self.wake.inspect() for _ in range(4)],
                             ['waiting','waiting','waiting','ready'])

    def test_muted_and_paused_are_not_treated_as_failures(self):
        idle=dict(self.fresh, muted=True, paused=True, mic=0,frame=0,review=0)
        self.assertTrue(self.wake.healthy(idle))
        self.assertFalse(self.wake.healthy(dict(idle,speaker=False)))
        self.assertFalse(self.wake.healthy(dict(idle,observer=False)))

    def test_choices_scoped_to_one_supervisor_no_media_or_transcript(self):
        stop=MagicMock()
        stop.is_set.side_effect=[False,True]
        recovery.remember_choices(SimpleNamespace(_mic_muted=True),
            SimpleNamespace(paused=True,follow=SimpleNamespace(wanted=False)),stop)
        recovery.restore_choices()
        env=run.options()
        self.assertEqual('1',env['NATIVE_ZIGGY_START_MUTED'])
        self.assertEqual('1',env['NATIVE_ZIGGY_PAUSED'])
        self.assertEqual('0',env['NATIVE_ZIGGY_FOLLOW'])
        self.assertEqual(set(recovery.state('session-choices')),{'run','muted','paused','follow'})
        os.environ[recovery.RUN]='subsequent-login'
        self.assertEqual(recovery.state('session-choices'),{})

    def test_preserve_unresolved_incident_but_never_reopen_all_clear(self):
        recovery.save_state('session-check',identity='abc',status='checking',level='direct',
                            attempt=1,simulated=True)
        controller=SimpleNamespace(incident=None,events=[],clock=time.time)
        recovery.restore_incident(controller)
        self.assertEqual('abc',controller.incident['id'])
        self.assertEqual('checking',controller.incident['state'])
        controller.incident=None
        controller.events=[dict(id='abc',event='response',outcome='okay')]
        recovery.restore_incident(controller)
        self.assertIsNone(controller.incident)
        controller.events=[dict(id='abc',event='response',outcome='help')]
        recovery.restore_incident(controller)
        self.assertEqual('alert',controller.incident['state'])

    def test_session_activation_only_shows_dashboard(self):
        self.assertTrue(self.desktop.show.is_set())
        self.desktop.show.clear()
        self.desktop.event('active')
        self.assertTrue(self.desktop.show.is_set())
        self.assertFalse(self.desktop.wake.is_set())
        self.desktop.event('wake')
        self.assertTrue(self.desktop.wake.is_set())

    def test_standby_not_armed_by_mac_wake(self):
        stop=threading.Event()
        def standby(*args):
            self.desktop.event('wake')
            self.assertFalse(stop.is_set())
            stop.set()
        with (patch.object(run,'LOCAL',self.folder),patch.object(run,'stop',stop),
              patch.object(run,'mark'),patch.object(run.signal,'signal'),
              patch.object(recovery,'Desktop',return_value=self.desktop),
              patch.object(self.desktop,'start'),patch.object(controls,'standby',standby),
              patch.object(run,'run',return_value=dict(kind='sleep',rested=True,
                          muted=True,paused=False)) as sessions,
              patch('sys.argv',['run.py','--login'])):
            run.main()
            self.assertEqual(sessions.call_count,1)
            self.assertFalse(self.desktop.wake.is_set())

    def test_recovery_keeps_models_privacy_and_single_session(self):
        recovery.save_state('session-choices',muted=True,paused=True,follow=False)
        stop=MagicMock()
        stop.is_set.return_value=False
        stop.wait.return_value=False
        observed=[]
        def retry(*args):
            observed.append(run.options())
            if len(observed)==1:
                raise run.Reconnect('stalled')
        with (patch.object(run,'LOCAL',self.folder),patch.object(run,'stop',stop),
              patch.object(run,'mark'),patch.object(run.signal,'signal'),
              patch.object(recovery,'Desktop',return_value=self.desktop),
              patch.object(self.desktop,'start'),patch.object(run,'run',side_effect=retry),
              patch.object(run.uuid,'uuid4',return_value=SimpleNamespace(hex='this-session')),
              patch('sys.argv',['run.py','--login'])):
            run.main()
        self.assertEqual(len(observed),2)
        for name in ('ZIGGY_VISION','ZIGGY_CONVERSATION'):
            self.assertEqual(observed[0][name],observed[1][name])
        self.assertEqual(observed[1]['NATIVE_ZIGGY_START_MUTED'],'1')
        self.assertEqual(observed[1]['NATIVE_ZIGGY_PAUSED'],'1')

    def test_existing_window_reused_and_personal_profile_is_never_targeted(self):
        (self.folder/'SingletonLock').symlink_to('mac-1042')
        with patch.object(recovery,'helper',return_value='/helper'),patch.object(
                recovery.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as call:
            self.assertEqual(recovery.show_dashboard(self.folder),'raised')
            call.assert_called_once_with(['/helper','raise','1042'],timeout=5)
        (self.folder/'SingletonLock').unlink()
        with patch.object(recovery.subprocess,'run') as call:
            self.assertEqual(recovery.show_dashboard(self.folder),'opened')
            args=call.call_args.args[0]
            self.assertIn('--app='+recovery.URL,args)
            self.assertIn('--user-data-dir='+str(self.folder),args)
            self.assertNotIn('--headless',args)

    def test_login_waits_for_page_and_does_not_reopen_when_closed(self):
        self.desktop.our_session.set()
        with (patch.object(recovery,'get_local',side_effect=[None,b'page']),
              patch.object(recovery,'show_dashboard') as show,
              patch.object(self.desktop.stop,'wait',side_effect=[False,True])):
            show.side_effect=lambda:self.desktop.stop.set() or 'opened'
            self.desktop.windows()
            show.assert_called_once()
            self.assertFalse(self.desktop.show.is_set())
